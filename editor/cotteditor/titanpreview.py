"""Animated studio layers. Particle motion is a deterministic preview for scrubbing."""
import base64
import struct
import moderngl as gl
import numpy as np
from PySide6.QtGui import QImage
from cotlib import actiontracks, beams, customtitan, fx, geom, groundtrail, p3d, passive, rig, roll, tiny, titanparts, titansize
from .gfx import FS, VS, gl as uniform

QUAD = np.array([[0,0],[1,0],[1,1],[0,0],[1,1],[0,1]],float)
# The level shader with an alpha per vertex: smoke and slashes fade with it.
LAYER_VS = VS.replace("vec3 in_col","vec4 in_col").replace("vec3 v_col","vec4 v_col")
LAYER_FS = FS.replace("vec3 v_col","vec4 v_col").replace("vec4(v_col, 1.0)","v_col")


def blending(shader,default=True):
    """How a decoded game shader blends: "alpha" (smoke, cracks), "filter" (coloured glass, passive.painted), True
    (additive glow) or False (opaque)."""
    if not shader:
        return default
    if not shader.get("translucent"):
        return False
    return {1:"alpha",passive.FILTERS:"filter"}.get(shader["params"].get("BLMD"),True)


class Track:
    """The keys an effect's own animation holds for one part: size, colour, visibility or texture scroll.
    Without them many flashes are stuck at size 0 or black, and slashes on the dark end of their texture."""
    def __init__(self,anim,group):
        _,offset = p3d.read_pstr(anim.data,4)
        self.length,_,self.loop = struct.unpack_from("<2fI",anim.data,offset+4)
        self.keys = {}
        for c in group.children:
            d,tag = c.data,c.data[4:8].rstrip(b"\0")
            if c.id==0x121108:
                start,n = struct.unpack_from("<HI",d,8)
                self.keys[tag] = np.frombuffer(d,"<u2",n,14),bool(start)
                continue
            if c.id not in (0x121100,0x121109,0x12110e):
                continue
            n = struct.unpack_from("<I",d,8)[0]
            if not n:
                continue
            at = 12+2*n
            if c.id==0x121109:
                values = np.frombuffer(d,"u1",4*n,at).reshape(n,4)[:,[2,1,0,3]]/255.
            else:
                values = np.frombuffer(d,"<f4" if c.id==0x121100 else "<u4",n,at)
            self.keys[tag] = np.frombuffer(d,"<u2",n,12).astype(float),values

    def frame(self,age):
        return age%self.length if self.loop and self.length else age

    def value(self,tag,age,default=None):
        if tag not in self.keys:
            return default
        times,values = self.keys[tag]
        if values.ndim==1:
            return float(np.interp(self.frame(age),times,values))
        return np.array([np.interp(self.frame(age),times,v) for v in values.T])

    def visible(self,age):
        # A start state that flips at every key.
        times,start = self.keys.get(b"VIS",((),True))
        return start ^ bool(np.count_nonzero(np.asarray(times)<=self.frame(age))%2)


class Mesh:
    def __init__(self,name,joint,prim,shader,targets,track):
        self.name,self.joint,self.shader = name,joint,prim["shader"]
        pos = np.reshape(prim["pos"],(-1,3))
        uv = np.reshape(prim["uv"],(-1,2)) if len(prim.get("uv",[])) else np.zeros((len(pos),2))
        colour = np.ones((len(pos),4))
        if len(prim.get("col",[]))==len(pos) and not (shader or {}).get("params",{}).get("LIT"):
            colour = np.array(prim["col"],"<u4").view("u1").reshape(-1,4)[:,[2,1,0,3]]/255.
        self.order = np.ravel(prim["idx"])
        self.data = np.column_stack((pos,uv,colour))
        self.track = track if targets and track and b"VRTX" in track.keys else None
        self.scroll = np.zeros((max(targets,default=0)+1,len(pos),2))
        for target,(index,offset) in targets.items():
            self.scroll[target][index] = offset

    def plain(self):
        """Position, texture and white: what the mask draws."""
        return np.column_stack((self.data[:,:5],np.ones((len(self.data),3))))[self.order]

    def vertices(self,age):
        data = self.data
        if self.track:
            times,targets = self.track.keys[b"VRTX"]
            at = np.interp(self.track.frame(age),times,np.arange(len(times)))
            i = min(int(at),len(times)-1)
            j = min(i+1,len(times)-1)
            data = data.copy()
            data[:,3:5] += (1-at+i)*self.scroll[targets[i]]+(at-i)*self.scroll[targets[j]]
        return data[self.order]


def scroll_targets(mesh):
    """{target: (vertex indices, texture offsets)} of a mesh the game animates by moving its texture."""
    targets = {}
    for t in mesh.find_all(0x121306):
        for c in t.children:
            if c.id==0x10f01 and c.data[4:8]==b"UV0\0":
                n = struct.unpack_from("<I",c.data,8)[0]
                rows = np.frombuffer(c.data,[("i","<u4"),("uv","<f4",2)],n,12)
                targets[struct.unpack_from("<2I",t.data)[1]] = rows["i"],rows["uv"]
    return targets


class Emitter:
    def __init__(self,node,seed):
        _,offset = p3d.read_pstr(node.data,4)
        self.shader = p3d.read_pstr(node.data,offset)[0]
        self.curves = {}
        for c in node.find_all(0x121100)+node.find_all(0x121109):
            n = struct.unpack_from("<I",c.data,8)[0]
            if not n:
                continue
            t = np.frombuffer(c.data,"<u2",n,12)
            tag = c.data[4:8].rstrip(b"\0")
            if c.id==0x121109:
                # COOL is the colour over a particle's life. CLR next to it is a leftover constant.
                if tag==b"CLR" and ord("R") in self.curves:
                    continue
                rgb = np.frombuffer(c.data,"u1",4*n,12+2*n).reshape(n,4)
                for k,v in zip(b"RGBA",rgb[:,[2,1,0,3]].T):
                    self.curves[k] = t,v/255.
            else:
                self.curves[tag] = t,np.frombuffer(c.data,"<f4",n,12+2*n)
        # The game sprays along the emitter's turned Y axis (beams; exported VFX keys are aligned to -Z).
        turns = [c for c in node.find_all(0x121105) if c.data[4:8]==b"ROT\0"]
        n = struct.unpack_from("<I",turns[0].data,8)[0] if turns else 0
        turn = rig.matrix([0]*3,np.frombuffer(turns[0].data,"<f4",4,12+2*n)) if n else np.eye(4)
        self.spray = turn@rig.axis(0,90)
        self.seed = seed
        self.length = None
        self.generate(None)

    def generate(self,length,period=None):
        self.length = period and -period or length
        rng = np.random.default_rng(self.seed)
        frames = np.arange(period or length or 123)
        rate = np.clip(self.sample(b"RAT",frames,1),0,100)
        if length and b"RAT" in self.curves:
            t,r = actiontracks.emission(*self.curves[b"RAT"],length)
            rate = np.clip(np.interp(frames,t,r),0,100)
        self.birth = np.repeat(frames,np.floor(rate+rng.random(len(frames))).astype(int))
        self.scatter = rng.uniform(-1,1,(len(self.birth),5))
        # Where in the emitter's area each one starts: a ball, or a rectangle across the direction it sprays.
        spot = rng.uniform(-1,1,(len(self.birth),3))
        ball = rig.unit(spot)*np.abs(rng.uniform(-1,1,(len(spot),1)))**(1/3)*self.sample(b"RAD",self.birth)[:,None]
        self.spot = ball+spot*np.column_stack((self.sample(b"WDT",self.birth)/2,self.sample(b"HGT",self.birth)/2,
                                               np.zeros(len(spot))))

    def sample(self,key,t,default=0):
        return np.interp(t,*self.curves[key]) if key in self.curves else np.full_like(t,default,dtype=float)

    def vertices(self,age,m,view,scale,tint,length=None,period=None):
        """period: it has been spraying for ever, the same again every so many frames."""
        if self.length!=(period and -period or length):
            self.generate(length,period)
        elapsed,of = age-self.birth,np.arange(len(self.birth))
        life = self.sample(b"LIF",self.birth,12)+self.scatter[:,0]*self.sample(b"LIFV",self.birth)
        if period and len(of):
            rounds = np.arange(min(40,int(max(0,life.max())//period)+1))
            elapsed = (elapsed%period+period*rounds[:,None]).ravel()
            of,life = np.tile(of,len(rounds)),np.tile(life,len(rounds))
        active = (elapsed>=0)&(elapsed<life)
        if not active.any():
            return
        of = of[active]
        dt,r,t = elapsed[active],self.scatter[of],self.birth[of]
        progress = 100*dt/life[active]
        speed = self.sample(b"SPD",t)+r[:,1]*self.sample(b"SPDV",t)
        size = self.sample(b"SIZ",t,.25)+r[:,2]*self.sample(b"SIZV",t)
        width = scale*size*self.sample(b"SZOL",progress,1)
        direction = np.column_stack((r[:,3]*self.sample(b"HOSP",t,1),r[:,4]*self.sample(b"VESP",t,1),-np.ones(len(t))))
        local = rig.unit(direction)*(speed*dt*self.sample(b"SPOL",progress,1))[:,None]
        world = (local+self.spot[of])@m[:3,:3].T+m[:3,3]
        world[:,1] += scale*.5*self.sample(b"GRA",t)*self.sample(b"WGT",t)*self.sample(b"WEOL",progress,1)*dt**2
        pos = world[:,None,:]+width[:,None,None]*((QUAD-.5)@view[:2,:3])
        rgb = np.column_stack([self.sample(k,progress,1) for k in b"RGB"])
        if tint:
            rgb = rgb.max(1,keepdims=True)*np.array(tint)/255.
        rgba = np.column_stack((rgb,self.sample(ord("A"),progress,1)))
        return np.column_stack((pos.reshape(-1,3),np.tile(QUAD,(len(t),1)),rgba.repeat(6,0)))


class Asset:
    def __init__(self,root):
        self.package = geom.decode_package(p3d.dump(root))
        self.parts = {p3d.read_pstr(c.data,8)[0]:struct.unpack("<I",c.data[-4:])[0]
                      for c in root.find_all(fx.PART)}
        self.rig = m = rig.Rig()
        for j in root.find_all(geom.SKEL_JOINT):
            m.names.append(p3d.read_pstr(j.data,0)[0])
            m.parents.append(struct.unpack_from("<I",j.data,len(j.data)-68)[0] if m.rest else -1)
            m.rest.append(np.frombuffer(j.data[-64:],"<f4").reshape(4,4).T.astype(float))
        anims = {fx.chunk_name(a):a for a in root.children if a.id==fx.ANIM}
        tiny.read_tracks(m,[a for name,a in anims.items() if name.startswith("PTRN_")])
        self.clip = next(iter(m.clips),None)
        self.hidden = {}
        for name,a in anims.items():
            if name.startswith("PVIS_"):
                self.hidden.update({p3d.read_pstr(g.data,4)[0]:Track(a,g) for g in a.find_all(0x121001)})
        def track(name):
            anim = anims.get(name)
            return next((Track(anim,g) for g in anim.find_all(0x121001)),None) if anim else None
        self.billboards,self.flashes = [],[]
        for group in root.find_all(fx.BILLBOARD):
            name,offset = p3d.read_pstr(group.data,4)
            shader = p3d.read_pstr(group.data,offset)[0]
            for quad in group.find_all(fx.BILLBOARD_QUAD):
                w,h,_ = struct.unpack_from("<3f",quad.data,len(quad.data)-12)
                rgb = np.frombuffer(quad.data,"u1",3,len(quad.data)-16)[::-1]/255.
                self.billboards.append((self.parts.get(name,0),shader,(w,h),rgb))
                self.flashes.append((name,track("BQG_"+name)))
        self.emitters,self.systems,self.periods = [],[],[]
        for system in root.find_all(fx.PSYS):
            for e in system.find_all(0x15900):
                self.emitters.append((self.parts.get(fx.chunk_name(system),0),Emitter(e,len(self.emitters))))
                self.systems.append(fx.chunk_name(system))
                self.periods.append(max(1,passive.frames(system)))
        targets = {fx.chunk_name(c):scroll_targets(c) for c in root.find_all(geom.MESH)}
        self.meshes = [Mesh(mesh["name"],self.parts.get(mesh["name"],0),p,self.package["shaders"].get(p["shader"]),
                            targets.get(mesh["name"],{}),track("VRTX_"+mesh["name"]))
                       for mesh in self.package["meshes"] for p in mesh["prims"]]

    def shows(self,name,age):
        return name not in self.hidden or self.hidden[name].visible(age)

    def blend(self,shader):
        return blending(self.package["shaders"].get(shader)) or True

    def flash(self,n,age,fade):
        """(size, RGBA) of a billboard at an age. One without its own colour keys fades by the given factor."""
        _,_,(w,h),rgb = self.billboards[n]
        track = self.flashes[n][1]
        if track is None:
            return (w,h),np.r_[rgb*fade,1.]
        colour = track.value(b"CLR",age)
        size = track.value(b"WDT",age,w),track.value(b"HGT",age,h)
        return size,colour if colour is not None else np.r_[rgb*fade,1.]

    def image(self,shader):
        name = self.package["shaders"].get(shader,{}).get("texture")
        return self.package["textures"].get(name)


def _straight(v):
    """Degrees that lean the nearest axis (either way) onto direction v, or None when it is straight already."""
    v = v/np.linalg.norm(v)
    i = int(np.argmax(np.abs(v)))
    a = np.eye(3)[i]*np.sign(v[i])
    angle = np.degrees(np.arccos(np.clip(a@v,-1,1)))
    if angle<3:
        return None
    x,y,z = rig.unit(np.cross(a,v)[None])[0]
    k = np.array([[0,-z,y],[z,0,-x],[-y,x,0]])
    s,c = np.sin(np.radians(angle)),np.cos(np.radians(angle))
    return titanparts.euler(np.eye(3)+s*k+(1-c)*k@k)


def _lean(points):
    """The direction that shows how a mesh leans: a long one's length, a flat one's normal, or None."""
    _,s,axes = np.linalg.svd(points-points.mean(0),full_matrices=False)
    if len(points)<3 or s[0]<1e-6:
        return None
    return axes[0] if s[1]<.3*s[0] else axes[2] if s[2]<.35*s[0] else None


def pivot(gd,name):
    """(middle, lean) of what an effect shows, in its own space (titanparts.placed)."""
    cache = gd.__dict__.setdefault("_effect_pivots",{})
    if name in cache:
        return cache[name]
    a = Asset(p3d.Chunk(p3d.ROOT_ID,b"",[c for _,c in customtitan.effect_index(gd,name).values()]))
    beam = "beam" in name       # turns about its source, not halfway along
    middles,weights,leans,sources = [],[],[],[]
    for age in np.arange(0,min(90,max(1,titanparts.effect_length(gd,name))),3):
        joints = a.rig.pose(a.clip,age/30) if a.rig.names else np.eye(4)[None]
        boxes,widest = [],None
        for m in a.meshes:
            if a.shows(m.name,age):
                points = m.data[:,:3]@joints[m.joint][:3,:3].T+joints[m.joint][:3,3]
                boxes.append((points.min(0),points.max(0)))
                size = np.linalg.norm(np.ptp(points,axis=0))
                if widest is None or size>widest[0]:
                    widest = size,points
        for n,(i,*_) in enumerate(a.billboards):
            track = a.flashes[n][1]
            if a.shows(a.flashes[n][0],age) and (track is None or track.visible(age)):
                size,colour = a.flash(n,age,1.)
                half = .5*max(size)*max(colour[:3])
                if half>.02 and not beam:
                    boxes.append((joints[i][:3,3]-half,joints[i][:3,3]+half))
        for i,_ in a.emitters:
            sources.append(joints[i])
        if boxes:
            low,high = np.min([b[0] for b in boxes],0),np.max([b[1] for b in boxes],0)
            middles.append((low+high)/2)
            weights.append(np.linalg.norm(high-low)+1e-6)
        if widest:
            lean = _lean(widest[1])
            leans.append(np.zeros(3) if lean is None else lean)
    if middles:
        centre = np.average(middles,axis=0,weights=weights)
    else:
        centre = np.mean([m[:3,3] for m in sources],0) if sources else np.zeros(3)
    if not leans and sources and all(max(e.sample(k,np.zeros(1),1)[0] for k in (b"HOSP",b"VESP"))<=.6
                                     for _,e in a.emitters):
        leans = [-m[:3,2]/np.linalg.norm(m[:3,2]) for m in sources]     # a spray: where it blows
    tilt = None
    if leans:
        leans = [v if v@leans[0]>=0 else -v for v in leans]
        mean = np.mean(leans,0)
        if np.linalg.norm(mean)>.98:        # spinning or mixed parts have no lean
            tilt = _straight(mean)
    if np.linalg.norm(centre)<.1:
        centre = np.zeros(3)
    cache[name] = [round(float(v),3)+0. for v in centre],tilt or [0.,0.,0.]
    return cache[name]


def recentre(gd,cfg,model):
    """Give older VFX keys a pivot in the middle of their effect; they keep their look."""
    for items in cfg["effects"].values():
        for k in items:
            if k.get("space")!="titan" and k["joint"] in model.names and k["name"] in titanparts.catalogue(gd)[1]:
                titanparts.recentre(k,model,*pivot(gd,k["name"]))


STAR_LOOP = 160         # frames before the stars go out one by one


class Layers:
    def __init__(self,gd,cfg,model):
        self.gd,self.cfg,self.model = gd,cfg,model
        self.visible = dict(rider=True,mask=True)
        self.action,self.time,self.frame = None,0.,0.
        self.special_boxes = []
        self.passive = True     # draw the effects that play all the time
        self.stars = None       # Main Settings: () -> ("ring", height, size) or ("row", height, high, wide)
        self.assets = {}
        self.overrides = {}
        self.effect_frames = {}
        self.ctx = None

    def render(self,mvp,vertices,image,blend=False,opacity=1.):
        if vertices is None or not len(vertices):
            return
        ctx,p = self.ctx,self.program
        if image is not None:
            if id(image) not in self.images:
                if isinstance(image,tuple):
                    _,w,h,data = image
                else:
                    img = QImage.fromData(image).convertToFormat(QImage.Format.Format_RGBA8888)
                    w,h,data = img.width(),img.height(),bytes(img.constBits())
                self.images[id(image)] = ctx.texture((w,h),4,data)
            self.images[id(image)].use(0)
        p["u_hasTex"].value = image is not None
        p["u_mvp"].write(uniform(mvp))
        # The game's glow adds the colour as it is: some slashes have alpha 0 throughout.
        glow = blend not in (False,"alpha","filter")
        p["u_color"].value = (opacity,opacity,opacity,1) if glow else (1,1,1,opacity)
        if blend or opacity<1:
            ctx.enable(gl.BLEND)
            ctx.blend_func = (gl.ONE,gl.ONE) if glow else (gl.DST_COLOR,gl.ZERO) if blend=="filter" else (
                gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA)      # the window stays opaque
            ctx.fbo.depth_mask = False
        if vertices.shape[1]==8:
            vertices = np.column_stack((vertices,np.ones(len(vertices))))
        raw = vertices.astype("f4").tobytes()
        if len(raw)>self.buf.size:
            self.buf.orphan(len(raw))
        self.buf.write(raw)
        self.vao.render(vertices=len(vertices))
        if blend or opacity<1:
            ctx.fbo.depth_mask = True
            ctx.disable(gl.BLEND)

    def draw(self,preview,pv,view):
        if self.ctx is not preview.ctx:
            self.ctx = preview.ctx
            self.program = self.ctx.program(vertex_shader=LAYER_VS,fragment_shader=LAYER_FS)
            self.images = {}
            self.buf = self.ctx.buffer(reserve=32768,dynamic=True)
            self.vao = self.ctx.vertex_array(self.program,[(self.buf,"3f 2f 4f","in_pos","in_uv","in_col")])
        model = self.model
        pose = model.pose(preview.clip,preview.t)
        ridden = not self.stars     # the stars are over a titan that Crash still fights
        if self.visible["rider"] and ridden:
            part = self.cfg["rider"]
            crash = titanparts.rider(self.gd)
            clip = titanparts.SEATS[part["preset"]]
            t = self.time%max(.001,crash.duration(clip))
            if self.action=="Jack":
                clip = titanparts.jump_clip(crash,part["preset"])
                t = crash.duration(clip)*self.frame/88
            weights,place,_ = (roll.ride(self.cfg,model,self.action,customtitan.duration(self.cfg,self.action))
                           if self.action in ("Special",roll.ACTION) and roll.rolls(self.cfg) else ([],None,None))
            weight = weights[min(len(weights)-1,max(0,int(self.frame)))] if len(weights) else 0.
            if weight:
                titanparts.load_clip(self.gd,crash,place["clip"])
                pos,n = crash.skin_pose(titanparts.ride_pose(part,crash,model,pose,clip,t,weight,place,self.time))
                at = pv
            else:
                pos,n = crash.skin(clip,t)
                at = pv@titanparts.seat(part,crash,model,pose)
            light = .75+.25*np.maximum(0,n@np.array([.3,.7,-.65]))
            v = np.column_stack((pos,crash.uv[:,0],1-crash.uv[:,1],light,light,light))
            self.render(at,v[crash.indices.ravel()],crash.image)
        part = self.cfg["mask"]
        if self.visible["mask"] and ridden and part["preset"]!="None":
            key = (part["preset"],part.get("data"))
            if key not in self.assets:
                mask = Asset(titanparts.mask_source(self.gd,part))
                mask.eyes = {i:offset for _,i,offset in titanparts.mask_eyes(self.gd,part["preset"])}
                self.assets[key] = mask
            asset = self.assets[key]
            m = pose[model.names.index(part["joint"])]@titanparts.local(part,model)
            for mesh in asset.meshes:
                self.render(pv@m,mesh.plain(),asset.image(mesh.shader))
            for i,shader,size,rgb in asset.billboards:
                eye = m @ asset.eyes[i]
                extent = np.asarray(size)*np.linalg.norm(eye[:3,:2],axis=0)
                pos = eye[:3,3]+((QUAD-.5)*extent)@view[:2,:3]
                v = np.column_stack((pos,QUAD,np.tile(rgb,(6,1))))
                self.render(pv,v,asset.image(shader),True)
        self.special_boxes = []
        if self.passive:
            for item in passive.effects(self.cfg):
                if item["joint"] in model.names:
                    self.draw_effect(pv,view,titanparts.placed(item,model),self.time*30,length=1e6,
                                     at=pose[model.names.index(item["joint"])],constant=True)
        if self.stars:
            kind,height,*size = self.stars()
            if kind=="ring":
                self.draw_effect(pv,view,dict(name=customtitan.STAR_EFFECT,center=[0.,height,0.],scale=size[0]),
                                 self.time*30%STAR_LOOP,length=1e6)
            else:
                self.draw_row(pv,view,height,*size)
        if self.action not in self.cfg["effects"] and self.action!="Special":
            return
        frames = customtitan.duration(self.cfg,self.action)
        frame = self.frame
        items = self.cfg["effects"].get(self.action,[])
        attacks = actiontracks.attacks(self.cfg,self.action)
        if attacks:
            try:
                # Animation lengths of the trails' effects, so the preview follows the game's timing.
                for e in attacks:
                    if e["mode"] in customtitan.FLOOR_MODES:
                        for name in customtitan.floor_module(e).effect_names(e):
                            if name not in self.effect_frames:
                                try:
                                    self.effect_frames[name] = customtitan.effect_frames(self.gd,name)
                                except (KeyError,ValueError):
                                    self.effect_frames[name] = None
                extra,boxes,contacts = customtitan.special_plan(dict(self.cfg,
                    special_events=attacks,timeline_frames={"Special":frames},_effect_frames=self.effect_frames))
            except ValueError:
                extra,boxes,contacts = [],[],[]
            items = items+extra
            for start,end,index,n,_ in contacts:
                if start<=frame<end:
                    self.special_boxes.extend(boxes[index:index+n])
        for item in items:
            age = frame-item["frame"]
            if age<0 or frame>=item.get("end",float("inf")):
                continue
            length = item.get("active")
            alpha = actiontracks.opacity(age,length) if length else 1.
            if not alpha:
                continue
            item = titanparts.placed(item,model)
            self.draw_effect(pv,view,item,age,alpha,length,pose[model.names.index(item["joint"])])

    def draw_row(self,pv,view,height,high,wide):
        """The row of stars that fills up while the titan is hit: a unit nearer to the camera, as the game draws it."""
        if "row" not in self.assets:
            self.assets["row"] = titansize.row_image(self.gd)
        at = np.array([0.,height,0.])
        near = -view[:3,:3].T@view[:3,3]-at
        at = at+near/max(1e-6,np.linalg.norm(near))
        axes = view[:2,:3].copy()
        axes[0] *= np.sign(pv[0,:3]@axes[0])        # to the right on screen: the camera mirrors the world
        pos = at+((QUAD-[.5,0])*[wide,high])@axes
        self.render(pv,np.column_stack((pos,QUAD,np.ones((6,3)))),self.assets["row"],"alpha")

    def draw_effect(self,pv,view,item,age,alpha=1.,length=None,at=None,constant=False):
        """One effect at an age in frames, on the bone matrix `at` (or the titan's origin). constant: a passive effect,
        which starts over whenever it ends."""
        name = item["name"]
        beam = item.get("beam")
        if constant:
            name = name,"constant"
            if name not in self.assets:
                # The copy the export makes.
                idx = customtitan.effect_index(self.gd,item["name"])
                chunks = [c for (kind,_),(_,c) in idx.items() if kind in (fx.TEXTURE,fx.SHADER)]
                self.assets[name] = Asset(p3d.Chunk(p3d.ROOT_ID,b"",chunks+passive.copies(idx,item["name"],"")))
        elif beam:
            # The beam as the export builds it.
            colour = item.get("color")
            name = name,tuple(colour or ())
            if name not in self.assets:
                idx = customtitan.effect_index(self.gd,item["name"])
                chunks = [c for _,c in idx.values()]
                if beams.private(item["name"],colour):
                    _,front,back = beams.build(idx,item["name"],"_preview",colour)
                    chunks = front+back
                self.assets[name] = Asset(p3d.Chunk(p3d.ROOT_ID,b"",chunks))
            item = {k:v for k,v in item.items() if k!="color"}
        elif item.get("painted"):
            # A coloured blast: the copy the export makes.
            name = name,item["painted"],tuple(item["color"])
            if name not in self.assets:
                idx = customtitan.effect_index(self.gd,item["name"])
                chunks = [c for (kind,_),(_,c) in idx.items() if kind in (fx.TEXTURE,fx.SHADER)]
                self.assets[name] = Asset(p3d.Chunk(p3d.ROOT_ID,b"",chunks+passive.painted(
                    idx,item["name"],"_preview",item["color"],item["painted"]=="filters")))
            item = {k:v for k,v in item.items() if k!="color"}
        elif name not in self.assets:
            idx = customtitan.effect_index(self.gd,name)
            # Everything the export takes along: the parts and the animations bound to them by name.
            self.assets[name] = Asset(p3d.Chunk(p3d.ROOT_ID,b"",[c for _,c in idx.values()]))
        asset = self.assets[name]
        own = item.get("textures") or {}
        def image(shader,asset=asset,own=own):
            # A ground trail's replaced texture (its first mip, decoded once per image).
            tex = asset.package["shaders"].get(shader,{}).get("texture")
            if tex in own:
                png = own[tex]["mips"][0]["png"]
                if png not in self.overrides:
                    self.overrides[png] = base64.b64decode(png)
                return self.overrides[png]
            return asset.image(shader)
        base = (np.eye(4) if at is None else at)@titanparts.matrix(dict(item,rotation=item.get("rotation",[0]*3)))
        joints = base@asset.rig.pose(asset.clip,age/30) if asset.rig.names else [base]
        for n,(i,shader,size,rgb) in enumerate(asset.billboards):
            if beam:
                # A beam's strips lie flat on their joints instead of facing the camera.
                extent,colour = asset.flash(n,age,1.)
                pos = joints[i][:3,3]+((QUAD-.5)*extent)@joints[i][:3,:2].T
                self.render(pv,np.column_stack((pos,QUAD,np.tile(colour,(6,1)))),image(shader),True,alpha)
                continue
            if not (asset.shows(asset.flashes[n][0],age) and
                    (asset.flashes[n][1] is None or asset.flashes[n][1].visible(age))):
                continue
            extent,colour = asset.flash(n,age,1. if length else max(0,1-age/20))
            # Scorch marks lie on the ground instead of facing the camera.
            axes = joints[i][:3,[0,2]].T if "scorch" in name else view[:2,:3]*item["scale"]
            pos = joints[i][:3,3]+((QUAD-.5)*extent)@axes
            if item.get("color"):
                colour = np.r_[np.array(item["color"])/255.*max(colour[:3]),colour[3]]
            v = np.column_stack((pos,QUAD,np.tile(colour,(6,1))))
            self.render(pv,v,image(shader),asset.blend(shader),alpha)
        for mesh in asset.meshes:
            if not asset.shows(mesh.name,age):
                continue
            v = mesh.vertices(age)
            blend = blending(asset.package["shaders"].get(mesh.shader),False)
            if blend and blend!="filter" and not asset.clip and not length and not mesh.track and not beam:
                v[:,5:8] *= max(0,1-age/16)
            self.render(pv@joints[mesh.joint],v,image(mesh.shader),blend,alpha)
        for n,(i,em) in enumerate(asset.emitters):
            if asset.shows(asset.systems[n],age):
                v = em.vertices(age,joints[i]@em.spray if beam or constant else joints[i],view,item["scale"],
                                item.get("color"),None if constant else length,asset.periods[n] if constant else None)
                self.render(pv,v,image(em.shader),asset.blend(em.shader),alpha)
