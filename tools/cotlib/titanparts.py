"""Shared preview and game-space transforms for the rider and jacked mask."""
import base64
import copy
import hashlib
import re
import struct
import numpy as np
from . import bfig, build, fx, geom, modelimport, p3d, rig, roll, roombuild, tiny, titans

TITANS = ("Spike","Grizzly","Battler","Scorporilla","Shellephant","Eelectric","Parafox",
          "Ratcicle","Roller","Shurtle","Sludge","Stinky","Yuktopus","UkaUkaBoss","NinaSpiderBot")
BOSSES = "Yuktopus / UkaUkaBoss / NinaSpiderBot"
MASKS = {n:"cha_fx_"+("ratsicle" if n=="Ratcicle" else n.lower())+"_perma_mask"
         for n in TITANS[:-3]}
MASKS[BOSSES] = "cha_fx_boss_perma_mask"
MASKS["Ratcicle (jacked)"] = "cha_fx_ratsicle_jacked_perma_mask"
# The glow every jacked titan's charged heavy plays on Spine_1 (Strong.bfig nodes 546/584/603/621):
# offset 0.5 units forward (-Z), scale 5, from frame 0 to the node's exit.
HEAVY_GLOW = dict(name="cha_fx_crash_charge_up",joint="Spine_1",center=[0.,0.,-.5],rotation=[0.,0.,0.],scale=5.)

# A character's own jack clip is the mount transition. Several idle loops live
# in shared species packages, including two unnamed block animation packages.
_seats = {}
for _name in ("Spike","Battler","Scorporilla","Shellephant","Shurtle",*TITANS[-3:]):
    _idle = "idle" if _name in ("Spike","Shurtle") else "idle_combat"
    _seats[_name] = ("Characters:"+_name,_name.lower()+"_"+_idle)
for _name in ("Battler","Shellephant","Stinky",*TITANS[-3:]):
    _seats[_name+" (block)"] = ("Characters:"+_name,_name.lower()+"_block_idle")
_seats.update({
    "Grizzly / Roller": ("Bear","bear_idle"),
    "Grizzly / Roller (block)": ("Bear","bear_block_idle"),
    "Ratcicle / Sludge": ("Strong","strong_idle"),
    "Spike / Ratcicle / Shurtle (block)": ("package/770ee6f1.p3d","strong_block_idle"),
    "Eelectric / Parafox / Stinky": ("Projectile","projectile_idle"),
    "Eelectric / Parafox (block)": ("package/1e67946b.p3d","projectile_block_idle"),
})
SEATS = {label:"PTRN_crash_jack_"+clip for label,(_,clip) in _seats.items()}


# Packages with effects of characters that aren't titans, and the name the effect list shows for them.
OTHERS = {"permanentcontent.p3d":"Crash","characters_crash.p3d":"Crash","bratgirl.p3d":"Brat Girl",
          "characters_chiratta.p3d":"Chiratta","characters_cortex.p3d":"Cortex","characters_koala.p3d":"Koala",
          "koala.p3d":"Koala","characters_monkey.p3d":"Monkey","characters_rabbit.p3d":"Rabbit",
          "ninaspiderbot.p3d":"NinaSpiderBot","projectile.p3d":"General"}
# Shared effects outside fx/ whose names don't start with cha_fx_.
LOOSE = ("dust_wall_kick","water_rings_small","icon_waggle")


def _resources(local,name):
    resources = {key:local[key] for key in fx.effect_closure(local,name)}
    # The loader binds these by prefix, without an explicit part
    # reference. They are separate from the skeleton pose track.
    for kind,part in list(resources):
        prefix = {fx.COMPOSITE:"PVIS_",fx.BILLBOARD:"BQG_",fx.MESH:"VRTX_"}.get(kind)
        if prefix and (fx.ANIM,prefix+part) in local:
            key = (fx.ANIM,prefix+part)
            resources[key] = local[key]
    return resources


def _other_effects(gd,index,users):
    """The rest of the game's effects: impacts, smoke, debris, Crash, Aku Aku and the minions."""
    paths = gd.hashdict[0]
    keys = sorted(k for k in paths if k.startswith("fx/"))+["package/"+k for k in OTHERS if "package/"+k in paths]
    for key in keys:
        owner = OTHERS.get(key.split("/",1)[1],"General")
        local = fx.index({build.package_ref(paths[key]):gd.read(paths[key])})
        for kind,name in local:
            if kind!=fx.COMPOSITE or name in index or name=="cha_fx_crash_on_fire":
                continue
            if not (key.startswith("fx/") or name.startswith("cha_fx_") or name in LOOSE):
                continue
            resources = _resources(local,name)
            # Skinned parts belong to a character's own skeleton (Crash's backpack and spin).
            kinds = {k for k,_ in resources}
            if fx.SKIN in kinds or not kinds&{fx.MESH,fx.PSYS,fx.BILLBOARD}:
                continue
            index[name] = resources
            users[name] = {"Aku Aku" if name.startswith("cha_fx_aku_") else "Crash" if name.startswith("cha_fx_crash_")
                           else owner if owner!="Crash" or name.startswith("cha_fx_") else "General"}


def catalogue(gd):
    """Index playable effects once, preserving the original package of each resource."""
    if hasattr(gd,"_titan_catalogue"):
        return gd._titan_catalogue
    groups = build.read_groups(gd.read("levels/GlobalPackages.p3d"))
    owners = {}
    paths = {}
    for titan in TITANS:
        template = "Characters:"+titan
        path = gd.template_package(template)
        paths[build.package_ref(path)] = path
        for ref in groups[template]:
            owners.setdefault(ref,[]).append(titan)
    for template in ("Boss","Projectile"):
        path = gd.template_package(template)
        paths[build.package_ref(path)] = path
    # Include standalone attacks/status effects as well as projectile impacts.
    prefixes = {n.lower():n for n in TITANS}
    prefixes.update(ratsicle="Ratcicle",eelec="Eelectric",uka_uka="UkaUkaBoss")
    for key,path in gd.hashdict[0].items():
        if not key.startswith(("fx/","package/weapons_projectile_")):
            continue
        ref = build.package_ref(path)
        if ref in owners or (key.startswith("fx/") and (any("cha_fx_"+p+"_" in key for p in prefixes)
                                                         or key=="fx/"+HEAVY_GLOW["name"]+".p3d")):
            paths[ref] = path
    index,users = {},{}
    # Prefer the game's normal load group over loose copies of the same effect.
    for ref in sorted(paths,key=lambda r:r not in owners):
        local = fx.index({ref:gd.read(paths[ref])})
        for kind,name in local:
            if kind!=fx.COMPOSITE or not (name.startswith("cha_fx_") or paths[ref].lower().startswith("fx")):
                continue
            if name=="cha_fx_crash_on_fire":
                continue
            # Shader names are package-local. For example, Nina and Roller
            # both define motionTrail04_m, but bind different textures.
            if name not in index:
                index[name] = _resources(local,name)
            names = owners.get(ref) or [n for p,n in prefixes.items() if name.lower().startswith("cha_fx_"+p+"_")]
            if name==HEAVY_GLOW["name"]:
                names = ["heavy glow"]
            users.setdefault(name,set()).update(names)
    _other_effects(gd,index,users)
    gd._titan_catalogue = index,{k:", ".join(sorted(v)) for k,v in users.items()}
    return gd._titan_catalogue


def is_slash(gd,name):
    """Whether an effect draws a swipe's trail (a streak whose texture the game scrolls along the swing)."""
    parts = catalogue(gd)[0].get(name,())
    return (any(k==fx.ANIM and n.startswith("VRTX_") for k,n in parts)
            and bool(re.search(r"blur|trail|attack|light(_?[ABC])?$",name,re.I)))


def effect_label(gd,name):
    return (name.removeprefix("cha_fx_")+"  ·  "+catalogue(gd)[1].get(name,"")
            +("  ·  slash / swipe trail" if is_slash(gd,name) else ""))


def effect_length(gd,name):
    """Frames until an effect's own animations end (0 without any)."""
    length = 0.
    for (kind,part),(_,c) in catalogue(gd)[0][name].items():
        if kind==fx.ANIM:
            _,at = p3d.read_pstr(c.data,4)
            frames,rate = struct.unpack_from("<2f",c.data,at+4)
            length = max(length,frames*30/rate if rate>0 else frames)
    return round(length)


def placements(gd):
    """{effect: (offset, scale)} where the game's own attacks play it relative to the character itself, not a bone.
    The slashes need it: they are drawn as a whole swing, several units ahead of their origin."""
    if hasattr(gd,"_effect_placements"):
        return gd._effect_placements
    found = {}
    def after(s,p):
        n = struct.unpack_from(">I",s,p)[0]
        return p+4+n+(-n)%4
    for tree in ("strong","bear","projectile","boss","captain","crash"):
        data = gd.read(f"fighttrees/{tree}.bfig")
        if not data:
            continue
        for record in bfig.parse(data).walk():
            for section,a,b in record.sections:
                if section!=bfig.ANIM:
                    continue
                s = data[a:b]
                for hit in re.finditer(re.escape(struct.pack(">I",0x2b4155fa)),s):
                    at = hit.end()+8
                    size = struct.unpack_from(">I",s,at)[0]
                    if not 3<size<64:
                        continue
                    name = s[at+4:at+4+size].decode("latin-1")
                    at = after(s,at)
                    mode = struct.unpack_from(">I",s,at)[0]
                    at = after(s,at+4)
                    x,y,z,rx,ry,rz,_,scale = struct.unpack_from(">8f",s,at)
                    # 1 = the character, 2 = a bone. Turned ones (Uka Uka's twin blasts) have no single place.
                    if mode==1 and not (rx or ry or rz):
                        place = (round(x,2),round(y,2),round(z,2)),round(scale,2)
                        uses = found.setdefault(name,{})
                        uses[place] = uses.get(place,0)+1
    gd._effect_placements = {name:max(uses,key=uses.get) for name,uses in found.items()}
    return gd._effect_placements


def insert_visuals(root,chunks):
    """Keep character package dependency order and its scene/footer intact."""
    order = (fx.TEXTURE,fx.SHADER,fx.ANIM,fx.SKELETON,fx.PSYS,fx.BILLBOARD,
             fx.MESH,fx.SKIN,fx.COMPOSITE,0x120100,0x5000000)
    have = {(c.id,fx.chunk_name(c)) for c in root.children}
    for kind in order[:-2]:
        pending = []
        for c in chunks:
            if c.id!=kind:
                continue
            key = (kind,fx.chunk_name(c))
            if key not in have:
                have.add(key)
                pending.append(c)
        if pending:
            later = order[order.index(kind)+1:]
            at = next((i for i,c in enumerate(root.children) if c.id in later),len(root.children))
            root.children[at:at] = pending
P,S = p3d.pack_pstr,struct.pack


def defaults(cfg):
    cfg.setdefault("rider",dict(preset="Spike",joint="Motion_Root",center=[0.,2.12+cfg.get("seat_height",.48),
                   -.25+cfg.get("seat_depth",.45)],rotation=[0.,0.,0.]))
    cfg.setdefault("mask",dict(preset="Spike",joint="Head",center=[0.,0.,-.22],rotation=[0.,0.,0.],scale=1.))


def matrix(part):
    rx,ry,rz = part["rotation"]
    m = rig.axis(2,rz) @ rig.axis(1,ry) @ rig.axis(0,rx)
    m[:3,3] = part["center"]
    m[:3,:3] *= part.get("scale",1)
    return m


# Mount offsets use the titan's axes ("space": "titan"): Position moves from the bone's
# origin along the titan's X/Y/Z and Rotation turns about them, whatever the bone's own
# orientation. The attachment still follows the bone as it animates (relative to its rest
# pose). Older configs stored bone-local values; upgrade_space() converts them once.
def _rest(model,joint):
    return model.pose()[model.names.index(joint)]


def euler(m):
    """Degrees (x, y, z) for a rotation built as axis(2,z) @ axis(1,y) @ axis(0,x)."""
    m = m[:3,:3]/np.linalg.norm(m[:3,:3],axis=0)
    y = np.degrees(np.arcsin(np.clip(-m[2,0],-1,1)))
    if abs(m[2,0])<.99999:
        x,z = np.degrees(np.arctan2(m[2,1],m[2,2])),np.degrees(np.arctan2(m[1,0],m[0,0]))
    else:
        x,z = np.degrees(np.arctan2(-m[1,2],m[1,1])),0.
    return [round(float(v),3)+0. for v in (x,y,z)]


def local(part,model):
    """The attachment relative to its bone, as the game and the preview apply it."""
    if part.get("space")!="titan" or model is None:
        return matrix(part)
    rest = _rest(model,part["joint"])
    m = matrix(part)
    m[:3,3] += rest[:3,3]
    return np.linalg.inv(rest) @ m


def upgrade_space(part,model):
    if part.get("space")=="titan" or part["joint"] not in model.names:
        return
    m = _rest(model,part["joint"]) @ matrix(dict(part,scale=1))
    part["center"] = [round(float(v),4)+0. for v in m[:3,3]-_rest(model,part["joint"])[:3,3]]
    part["rotation"] = euler(m)
    part["space"] = "titan"



# VFX keys: many effects are drawn away from their own origin or leaning (Spike's slash: 4 units, 27 degrees).
# "pivot" is the middle of what is seen and "tilt" its lean, both in the effect's own space. With "space": "titan",
# Position is where that middle sits (from the bone, along the titan's axes in its rest pose), Rotation turns the
# effect about it and 0 is straight. Keys without these fields use the effect's own origin and the bone's axes.
def _axes(model,joint):
    cache = model.__dict__.setdefault("_rest_axes",{})
    if joint not in cache:
        m = _rest(model,joint)[:3,:3]
        cache[joint] = m/np.linalg.norm(m,axis=0)
    return cache[joint]


def _turn(rotation):
    return matrix(dict(center=[0.,0.,0.],rotation=rotation))[:3,:3]


def placed(item,model):
    """A VFX key as the game places it: the effect's origin relative to its bone."""
    if item.get("space")!="titan":
        return item
    bone = _axes(model,item["joint"]).T
    turn = bone @ _turn(item["rotation"]) @ _turn(item["tilt"]).T
    center = bone @ item["center"]-item.get("scale",1.)*(turn @ item["pivot"])
    # An untouched rotation must stay exactly 0: it needs no anchor bone in the export.
    rotation = [0. if abs(v)<.02 else v for v in euler(turn)]
    out = {k:v for k,v in item.items() if k not in ("space","pivot","tilt")}
    out.update(center=[round(float(v),4)+0. for v in center],rotation=rotation)
    return out


def recentre(key,model,pivot,tilt):
    """Convert a key placed by the effect's own origin; it stays where it is."""
    turn = _turn(key.get("rotation",[0.,0.,0.]))
    bone = _axes(model,key["joint"])
    center = bone @ (np.array(key["center"],float)+key.get("scale",1.)*(turn @ pivot))
    key.update(center=[round(float(v),4)+0. for v in center],rotation=euler(bone @ turn @ _turn(tilt)),
               pivot=list(pivot),tilt=list(tilt),space="titan")


def swap_tilt(rotation,old,new):
    """The rotation that turns another effect as far from its own look as this one is."""
    return euler(_turn(rotation) @ _turn(old).T @ _turn(new))


def middle(item,model):
    """The point a VFX key's Position names, relative to its bone."""
    return list(_axes(model,item["joint"]).T @ item["center"]) if item.get("space")=="titan" else item["center"]


JUMP = "PTRN_crash_jack_spike"


def rider(gd):
    if not hasattr(gd,"_studio_crash"):
        clips = {}
        for src in dict.fromkeys(src for src,_ in _seats.values()):
            path = src if src.endswith(".p3d") else gd.template_package(src)
            for a in p3d.load(gd.read(path)).find_all(fx.ANIM):
                name = fx.chunk_name(a)
                if name in SEATS.values() or name==JUMP:
                    clips[name] = a
        clips[roll.RIDE] = next(a for a in p3d.load(gd.read(gd.template_package("Characters:Roller"))).find_all(fx.ANIM)
                                if fx.chunk_name(a)==roll.RIDE)
        root = p3d.load(gd.read(gd.template_package("Characters:Crash")))
        m = tiny.read_character(root,[clips[c] for c in SEATS.values()])
        m.seats = {name:m.pose(name)[m.names.index("Pelvis"),:3,3] for name in m.clips}
        tiny.read_tracks(m,[clips[JUMP],clips[roll.RIDE]])
        gd._studio_crash = m
    return gd._studio_crash


def seat(part,crash,model,pose):
    # The four source rigs seat Crash at very different heights. Anchor his pelvis,
    # preserving the motion within the clip when changing the sitting style.
    i = model.names.index(part["joint"])
    m = pose[i] @ local(part,model)
    m[:3,3] -= m[:3,:3] @ crash.seats[SEATS[part["preset"]]]
    return m


def crash_clips(gd):
    """Every animation of Crash in the game: {clip: package}."""
    if not hasattr(gd,"_crash_clips"):
        found = {}
        for name,path in sorted(gd.hashdict[0].items()):
            if name.startswith("package/") and name.endswith(".p3d"):
                data = gd.read(path) or b""
                for clip in re.findall(rb"PTRN_crash_[A-Za-z0-9_]+",data):
                    found.setdefault(clip.decode(),path)
        gd._crash_clips = found
    return gd._crash_clips


def clip_label(clip):
    """"PTRN_crash_jack_battler_walk" -> "Riding Battler · walk"."""
    words = clip[len("PTRN_crash_"):].split("_")
    if words[0]=="jack" and len(words)>1:
        return f"Riding {words[1].title()} · "+(" ".join(words[2:]) or "jumping on")
    return "Crash · "+" ".join(words)


def load_clip(gd,crash,name):
    """Read one of crash_clips into the rider."""
    if name in crash.clips:
        return
    path = crash_clips(gd).get(name)
    for a in p3d.load(gd.read(path)).find_all(fx.ANIM) if path else ():
        if fx.chunk_name(a)==name:
            tiny.read_tracks(crash,[a])
            return
    raise ValueError(f"The game has no Crash animation called {name}.")


def _in_place(crash,name,t):
    """One of Crash's clips without its travel: a dodge or an attack would carry him off the titan, and the clips made
    for riding follow a stock titan's body."""
    pose = crash.pose(name,t%max(.001,crash.duration(name)))
    if name==roll.RIDE or name in SEATS.values():
        return pose
    move = pose[1,:3,3].copy()
    if _riding(name):
        move -= crash.pose(name,0)[1,:3,3]
    else:
        move[1] = 0
    pose[:,:3,3] -= move
    return pose


def _riding(name):
    return name.startswith("PTRN_crash_jack_") and name!=roll.RIDE


def ride_world(place,crash,model,pose,t):
    """Crash's world pose while the titan rolls (roll.ride's place). His hips are the pivot, as on his seat."""
    world,hips = _in_place(crash,place["clip"],t),_in_place(crash,place["clip"],0)[crash.names.index("Pelvis"),:3,3]
    if place["joint"]:
        part = dict(place,space="titan",scale=1)
        bone = pose[model.names.index(place["joint"])]
        if place["turn"]:
            m = bone @ local(part,model)
        else:
            m = matrix(part)
            m[:3,3] += bone[:3,3]
    else:
        # Standing clips keep their feet on the body; sitting ones have no floor of their own: the hips go there.
        m = matrix(dict(center=place["spot"]+(0 if _riding(place["clip"]) else hips),rotation=place["rotation"]))
    m[:3,3] -= m[:3,:3] @ hips
    return m @ world


def ride_pose(part,crash,model,pose,src,t,weight,place,time=None):
    """Crash's world pose on a rolling titan: seated (weight 0) .. at his place for the roll (1). `time`: that clip's."""
    base = seat(part,crash,model,pose)
    if weight<=0:
        return base @ crash.pose(src,t)
    ride = ride_world(place,crash,model,pose,t if time is None else time)
    if weight>=1:
        return ride
    sit = base @ crash.pose(src,t)
    local = lambda world:np.array([m if p<0 else np.linalg.inv(world[p]) @ m for m,p in zip(world,crash.parents)])
    out = []
    # The root bones carry no motion of their own: blend from the first moving bone (Character_Root) in the world.
    for i,(a,b) in enumerate(zip(local(sit),local(ride))):
        out.append(roll.blend(sit[i],ride[i],weight) if i<3 else out[crash.parents[i]] @ roll.blend(a,b,weight))
    return np.array(out)


def jump_clip(crash,preset):
    # Native jacking uses a separate approach along Z. Bake the approach and
    # jump relative to the selected seat, then settle into its first pose.
    seated = SEATS[preset]
    name = "@jump/"+seated
    if name in crash.clips:
        return name
    times = np.arange(88)/30
    pelvis = crash.names.index("Pelvis")
    target = crash.pose(seated)
    landing = crash.pose(JUMP,times[-1])[pelvis,:3,3]
    inv = np.linalg.inv(crash.rest[0] @ crash.rest[1])
    tracks = {}
    joints = {2} | {i for clip in (JUMP,seated) for i,path in crash.clips[clip] if i>2}
    start_z = crash.pose(JUMP,0)[0,2,3]
    def local_pose(pose):
        local = np.linalg.inv(pose[crash.parents]) @ pose
        local[2] = inv@pose[2]
        return local
    end = local_pose(target)
    for frame,t in enumerate(times):
        pose = crash.pose(JUMP,t)
        local = local_pose(pose)
        approach = np.clip((frame-11)/38,0,1)
        approach = approach*approach*(3-2*approach)
        offset = pose[pelvis,:3,3]-landing
        offset[2] += start_z*(1-approach)
        if frame>=45:
            offset[1] = max(0,offset[1])
        # He lands at about frame 52. What the clip still moves after that is Spike's own back under him: on another
        # titan he floated up to 0.8 units off his seat until the last frame, for seconds in the slow-motion jack.
        offset *= 1-np.clip((frame-46)/6,0,1)
        pose[2,:3,3] += crash.seats[seated]+offset-pose[pelvis,:3,3]
        local[2] = inv@pose[2]
        blend = np.clip((frame-77)/10,0,1)
        for i in joints:
            for path,x,y in (("translation",local[i,:3,3],end[i,:3,3]),
                             ("rotation",rig.quaternion(local[i]),rig.quaternion(end[i]))):
                tracks.setdefault((i,path),[]).append(rig.sample(([0,1],[x,y]),blend))
    crash.clips[name] = {k:(times,np.array(v)) for k,v in tracks.items()}
    return name


def span_frames(span):
    """Timeline frames a baked clip samples: span = (first, end, timeline frames[, extra copies of end-1])."""
    return np.array([*range(span[0],span[1]),*[span[1]-1]*(span[3] if len(span)>3 else 0)])


def seated_tracks(part,crash,model,clip,frames,span=None,jacking=False,ride=None):
    """ride: roll.ride's result, while the titan rolls. The returned rider's `frames` = the clip's length: a forced roll's may
    run over several rounds of the timeline."""
    src = jump_clip(crash,part["preset"]) if jacking else SEATS[part["preset"]]
    loop = max(.001,crash.duration(src))
    times = np.arange(frames)/30
    playback = times if jacking else times%loop
    duration = max(.001,model.duration(clip))
    result = copy.copy(crash)
    result.frames = frames
    if ride is not None and ride[0].any():
        weights,place,rounds = ride
        steps = times
        samples = span_frames(span)*duration/(span[2]-1) if span else np.linspace(0,duration,frames)
        at = span_frames(span) if span else np.linspace(0,len(weights)-1,frames).round().astype(int)
        if rounds is not None:
            # A looping roll: whole plays of Crash's clip, so its end meets its start.
            length = crash.duration(place["clip"])
            count,plays = roll.cycle(length,frames,rounds)
            result.frames = count*(frames-1)+1
            times = np.arange(result.frames)/30
            steps = times*plays*length/max(1e-6,times[-1])
            turn = np.arange(result.frames)%(frames-1)
            samples,at = samples[turn],at[turn]
        locals_ = []
        for t,u,f in zip(steps,samples,at):
            world = ride_pose(part,crash,model,model.pose(clip,u),src,t%loop,weights[f],place,t)
            locals_.append([np.linalg.inv(crash.rest[1] if i==2 else world[p] if p>=0 else np.eye(4)) @ m
                            for i,(m,p) in enumerate(zip(world,crash.parents))])
        locals_ = np.array(locals_)
        tracks = {}
        for i in range(2,len(crash.names)):
            tracks[i,"translation"] = times,locals_[:,i,:3,3]
            tracks[i,"rotation"] = times,np.array([rig.quaternion(m) for m in locals_[:,i]])
        for k,(_,v) in list(tracks.items()):
            if np.allclose(v,v[0],atol=1e-5):
                tracks[k] = times[:1],v[:1]
        result.clips = {src:tracks}
        return result,src
    tracks = {}
    for k,track in crash.clips[src].items():
        if k[0]>2:
            # Keep static channels compact. Each Strong branch has its own clip.
            if len(track[0])==1:
                tracks[k] = track
            else:
                tracks[k] = times,np.array([rig.sample(track,t) for t in playback])
    roots = []
    samples = (span_frames(span)*duration/(span[2]-1)
               if span else np.linspace(0,duration,frames))
    for t,u in zip(playback,samples):
        base = seat(part,crash,model,model.pose(clip,u))
        roots.append(np.linalg.inv(crash.rest[1]) @ base @ crash.pose(src,t)[2])
    tracks[2,"translation"] = times,np.array(roots)[:,:3,3]
    tracks[2,"rotation"] = times,np.array([rig.quaternion(m) for m in roots])
    result.clips = {src:tracks}
    return result,src


def import_mask(path):
    scene = modelimport.load(path)
    root,_ = roombuild.build_room(scene,"Mask"+hashlib.sha256(repr(scene).encode()).hexdigest()[:12],
                                  collide=lambda *_:False,ambient=1)
    if not root.find_all(geom.MESH):
        raise ValueError("The mask needs at least one visible mesh.")
    return base64.b64encode(p3d.dump(root)).decode()


def mask_source(gd,part):
    name = part["preset"]
    if name=="Uploaded":
        return p3d.load(base64.b64decode(part["data"]))
    if not hasattr(gd,"_studio_masks"):
        gd._studio_masks = {}
    if name not in gd._studio_masks:
        idx = catalogue(gd)[0][MASKS[name]]
        chunks = [idx[k][1] for k in fx.effect_closure(idx,MASKS[name])
                  if k[0] in (geom.MESH,geom.SHADER,geom.TEXTURE,fx.BILLBOARD,fx.COMPOSITE)]
        gd._studio_masks[name] = p3d.Chunk(p3d.ROOT_ID,b"",chunks)
    return gd._studio_masks[name]


def mask_eyes(gd,preset):
    """Original billboard parts and transforms relative to the editable mesh."""
    if preset not in MASKS:
        return []
    name = MASKS[preset]
    idx = catalogue(gd)[0][name]
    world = []
    for joint in idx[fx.SKELETON,name][1].find_all(geom.SKEL_JOINT):
        parent = struct.unpack_from("<I",joint.data,len(joint.data)-68)[0]
        local = np.frombuffer(joint.data[-64:],"<f4").reshape(4,4).T
        world.append(world[parent] @ local if world else local)
    parts = [(p,*struct.unpack("<2I",p.data[-8:]))
             for p in idx[fx.COMPOSITE,name][1].find_all(fx.PART)]
    inverse = np.linalg.inv(next(world[i] for _,kind,i in parts if kind==1))
    return [(p,i,inverse @ world[i]) for p,kind,i in parts if kind==8]


def mask_chunks(gd,part,key,model=None):
    source = mask_source(gd,part)
    name = "cha_fx_"+key.lower()+"_mask"
    chunks,parts = [],[]
    # A persistent system keeps the native effect alive after the jack animation.
    donor = part["preset"] if part["preset"] in MASKS else "Spike"
    idx = catalogue(gd)[0][MASKS[donor]]
    system = next(n for kind,n in idx if kind==fx.PSYS)
    parts.append(p3d.Chunk(fx.PART,bytes(8)+P(system)+S("<2I",4,1)))
    rename = {}
    if donor!="Spike":
        chunks.extend(c for (kind,n),(_,c) in idx.items()
                      if kind in (fx.TEXTURE,fx.SHADER,fx.PSYS,fx.BILLBOARD)
                      or (kind==fx.ANIM and n.startswith("BQG_")))
    if part["preset"]=="Uploaded":
        for i,c in enumerate(source.children):
            if c.id in (geom.TEXTURE,geom.SHADER):
                rename[fx.chunk_name(c)] = name+str(i)+(".png" if c.id==geom.TEXTURE else "_m")
        for c in source.children:
            if c.id in (geom.TEXTURE,geom.SHADER) and fx.chunk_name(c) in rename:
                c = copy.deepcopy(c)
                fx._rename(c,rename)
                chunks.append(c)
    for i,mesh in enumerate(source.find_all(geom.MESH)):
        mesh = copy.deepcopy(mesh)
        meshname = name+str(i)+"Shape"
        mesh.data = titans._set_name(mesh.data,0,meshname)
        for pg in mesh.find_all(geom.PRIM):
            shader = p3d.read_pstr(pg.data,4)[0]
            if shader in rename:
                pg.data = titans._set_name(pg.data,4,rename[shader])
        parts.append(p3d.Chunk(fx.PART,bytes(8)+P(meshname)+S("<2I",1,1)))
        chunks.append(mesh)
    bones = [p3d.Chunk(geom.SKEL_JOINT,P(n)+bytes(4)+m.T.astype("<f4").tobytes())
             for n,m in [(name,np.eye(4)),(name+"_mount",local(part,model))]]
    for eye,_,offset in mask_eyes(gd,part["preset"]):
        # Parent each eye to the adjustable mount, retaining the native
        # billboard name so the game can bind its BQG animation.
        joint = len(bones)
        bones.append(p3d.Chunk(geom.SKEL_JOINT,P(name+"_eye"+str(joint))+S("<I",1)
                               +offset.T.astype("<f4").tobytes()))
        parts.append(p3d.Chunk(fx.PART,eye.data[:-4]+S("<I",joint)))
    chunks.append(p3d.Chunk(geom.SKELETON,P(name)+S("<4I",0,len(bones),0,0),bones))
    chunks.append(p3d.Chunk(fx.COMPOSITE,bytes(4)+P(name)+P(name)+S("<I",len(parts)),parts))
    return chunks
