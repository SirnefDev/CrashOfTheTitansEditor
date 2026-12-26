"""Extract Tiny from the local game and prepare Blender-compatible clips."""
import struct
import numpy as np
from . import p3d, geom, rig, tinyposes
from .tinyposes import ATTACK_TIMING


def extract(gd):
    root = p3d.load(gd.read(gd.template_package("Characters:Tiny")))
    return read_character(root,root.find_all(0x121000))


def read_character(root,animations):
    model = rig.Rig()
    model.image = geom.decode_texture(root.find_all(geom.TEXTURE)[0])[1]
    for j in root.find_all(geom.SKELETON)[0].find_all(geom.SKEL_JOINT):
        model.names.append(p3d.read_pstr(j.data,0)[0])
        model.parents.append(struct.unpack_from("<I", j.data, len(j.data)-68)[0] if model.rest else -1)
        model.rest.append(np.frombuffer(j.data[-64:],"<f4").reshape(4,4).T.astype(float))
    model.inverse = np.linalg.inv(model.pose())
    prim = root.find_all(geom.SKIN)[0].find_all(geom.PRIM)[0]
    def array(key, fmt, width, offset=4):
        return np.frombuffer(prim.find_all(key)[0].data[offset:],fmt).reshape(-1,width).copy()
    model.positions = array(geom.POS,"<f4",3)
    model.normals = array(geom.NORM,"<f4",3)
    model.indices = np.array(geom.decode_prim(prim)["idx"]).reshape(-1,3)
    model.uv = array(geom.UV,"<f4",2,8)
    model.uv[:,1] = 1-model.uv[:,1]
    model.joints = array(0x1000d,"<u4",1).flatten()[array(0x1000b,"u1",4)[:,::-1]]
    w = array(0x1000c,"<f4",3)
    model.weights = np.maximum(0,np.column_stack([w,1-w.sum(1)]))
    model.weights /= model.weights.sum(1,keepdims=True)
    read_tracks(model,animations)
    return model


def read_tracks(model,animations):
    for a in animations:
        name, off = p3d.read_pstr(a.data,4)
        fps = struct.unpack_from("<f",a.data,off+8)[0]
        tracks = {}
        for g in a.find_all(0x121001):
            bone = p3d.read_pstr(g.data,4)[0]
            if bone not in model.names:
                continue
            i = model.names.index(bone)
            for c in g.children:
                d = c.data
                start = 22 if c.id in (0x121102,0x121103) else 8
                n = struct.unpack_from("<I",d,start)[0]
                times = np.frombuffer(d,"<u2",n,start+4)/fps
                raw = d[start+4+n*2:]
                if c.id == 0x121112:
                    xyz = np.frombuffer(raw,"<i2").reshape(-1,3)/32767.
                    values = rig.unit(np.column_stack([xyz,np.sqrt(np.maximum(0,1-(xyz*xyz).sum(1)))]))
                    for j in range(1,len(values)):
                        if values[j-1]@values[j] < 0:
                            values[j] *= -1
                    tracks[i,"rotation"] = times,values
                elif c.id == 0x121105:
                    tracks[i,"rotation"] = times,np.frombuffer(raw,"<f4").reshape(-1,4)
                elif c.id == 0x121104:
                    tracks[i,"translation"] = times,np.frombuffer(raw,"<f4").reshape(-1,3)
                elif c.id in (0x121102,0x121103):
                    values = np.tile(np.frombuffer(d,"<f4",3,10),(n,1))
                    # The axis is animated in a 1D channel and fixed in a 2D channel.
                    axes = [d[8]] if c.id==0x121102 else [i for i in range(3) if i!=d[8]]
                    values[:,axes] = np.frombuffer(raw,"<f4").reshape(n,len(axes))
                    tracks[i,"translation"] = times,values
                else:
                    raise ValueError(f"Unknown Tiny channel {c.id:#x}")
        model.clips[name] = tracks


def _aim(a, b):
    a, b = rig.unit(a), rig.unit(b)
    return rig.matrix([0]*3, np.r_[np.cross(a,b), 1+a@b])[:3,:3]


def _curve(keys,times,loop=False):
    """Cubic Hermite interpolation with a shared tangent through each pose.
    Limit each component at its extrema so claws and feet never overshoot.
    """
    data = np.asarray(keys,dtype=float)
    if loop:
        # Wrap a neighbour on either side of the seam for matching velocity.
        cycle = np.zeros(data.shape[1])
        cycle[0] = 100
        data = np.vstack((data-cycle,data,data+cycle))
    t,v = data[:,0],data[:,1:]
    dt = np.diff(t)[:,None]
    slopes = np.diff(v,axis=0)/dt
    tangent = np.zeros_like(v)
    a,b = slopes[:-1],slopes[1:]
    same = a*b>0
    tangent[1:-1] = np.divide(2*a*b,a+b,out=np.zeros_like(a),where=same)
    i = np.clip(np.searchsorted(t,times)-1,0,len(t)-2)
    u = (times[:,None]-t[i,None])/dt[i]
    return (v[i]+(v[i+1]-v[i])*u*u*(3-2*u)
            +dt[i]*u*(1-u)*((1-u)*tangent[i]-u*tangent[i+1]))


def _walk(times,side):
    # Constant speed while planted. Continue at the same velocity into the
    # swing and back into contact so the foot doesn't stop at either end.
    support,length,height = .58,.76,.29
    t = (times/100+(0 if side==1 else .5))%1
    u = np.maximum(0,(t-support)/(1-support))
    lift = np.sin(np.pi*u)**2
    travel = .5-t/support+u*u*(3-2*u)/support
    toe = lift*(7-24*np.cos(np.pi*u))
    return np.column_stack((side*.095*lift,height*lift,length*travel-side*.16,toe))


def _sprint(times,side,points):
    # Each foot travels in a narrow lane. The heel folds up BEHIND the
    # body before the thigh drives through; it doesn't swing out sideways.
    phase = (times+(0 if side==1 else 50))%100
    forward,lift,pitch = _curve(tinyposes.SPRINT_FOOT,phase,loop=True).T
    ankle = 10 if side==1 else 6
    x,_,z = points[ankle]
    return np.column_stack((np.full_like(times,.31*side-x),lift,forward+z,pitch))


def travel_samples():
    # One sample per exported frame, retaining the fractional timing of
    # the hip drive when the editor stretches the action.
    return {name:_curve(keys,np.linspace(0,100,tinyposes.FRAMES[name]+1))[:,0].tolist()
            for name,keys in tinyposes.TRAVEL.items()}


def _attack_steps(name,times,points,model):
    travel = _curve(tinyposes.TRAVEL[name],times)[:,0]
    feet = {"foot_l":np.zeros((len(times),4)), "foot_r":np.zeros((len(times),4))}

    def step(key,start,finish,distance,height):
        u = np.clip((times-start)/(finish-start),0,1)
        arc = np.sin(np.pi*u)**2
        foot = feet[key]
        foot[:,0] += (.065 if key=="foot_l" else -.065)*arc
        foot[:,1] += height*arc
        foot[:,2] += distance*u*u*(3-2*u)
        foot[:,3] -= 14*arc*np.cos(np.pi*u)

    if name=="Heavy":
        step("foot_r",32,49,.88,.34)
        step("foot_l",66,79,1.4,.36)
        step("foot_r",80,95,.52,.21)
        # Roll the ankle about the planted tips, then release the leading
        # heel as the other paw reaches out to arrest the fall.
        vertices,_ = model.skin("PTRN_tiny_idle",0)
        main_joint = model.joints[np.arange(len(vertices)),model.weights.argmax(axis=1)]
        for key,bone,depth,angle,release in (("foot_l",10,.84,27,73),("foot_r",6,.62,39,80)):
            tilt = _curve([(0,0),(48,0),(55,angle),(66,angle*.93),(release,0),(100,0)],times)[:,0]
            s,c = np.sin(np.radians(tilt)),np.cos(np.radians(tilt))
            y = points[bone,1]
            # Use the actual sole silhouette: the two feet have different
            # splay, so a fixed heel lift pushes some toes below the ground.
            sole = vertices[(main_joint==bone)|(main_joint==bone+1)]-points[bone]
            if len(sole):
                floor = c[:,None]*sole[:,1]+s[:,None]*sole[:,2]
                feet[key][:,1] += sole[:,1].min()-floor.min(axis=1)
            else:
                feet[key][:,1] += depth*s+y*(c-1)
            feet[key][:,2] += depth*(1-c)-y*s
            feet[key][:,3] -= tilt
    else:
        lead,trail = ("foot_l","foot_r") if name=="Swipe_L" else ("foot_r","foot_l")
        step(lead,7,39,travel[-1],.32)
        step(trail,41,82,travel[-1],.24)
    # The game moves Motion_Root. Keep foot targets in its moving space
    # so the planted foot holds its world position until it lifts.
    for foot in feet.values():
        foot[:,2] -= travel
    return feet


def _arm_angles(points,shoulder,side):
    upper,lower = np.diff(points[shoulder:shoulder+3],axis=0)
    return np.degrees([np.arctan2(-upper[2],side*upper[0]),
                       np.arcsin(rig.unit(upper)[1]),
                       np.arctan2(-side*lower[0],-lower[2]),
                       np.arcsin(rig.unit(lower)[1])])


def _channels(name,neutral,times):
    controls = tinyposes.controls(name)
    loop = name in tinyposes.LOOPS
    start = end = neutral
    if name in ("StunRecover","Jack"):
        start = {k:v[0] for k,v in _channels("Dazed",neutral,np.array([0.])).items()}
    if name=="Knockback":
        end = tinyposes.DOWN
    elif name=="GetUp":
        start = tinyposes.DOWN
    result = {}
    for key,default in neutral.items():
        if key.startswith("foot") and name=="Walk":
            result[key] = _walk(times,1 if key=="foot_l" else -1)
            continue
        keys = controls.get(key,[])
        if not loop:
            keys = [(0,*start[key]),*keys,(100,*end[key])]
        result[key] = _curve(keys,times,loop) if keys else np.tile(default,(len(times),1))
    return result


def _rot(axis,degrees):
    angle = np.radians(degrees)
    c,s = np.cos(angle),np.sin(angle)
    if axis==0:
        return np.array([[1,0,0],[0,c,-s],[0,s,c]])
    if axis==1:
        return np.array([[c,0,s],[0,1,0],[-s,0,c]])
    return np.array([[c,-s,0],[s,c,0],[0,0,1]])


def _orient(yaw,pitch,bank):
    return _rot(2,bank)@_rot(1,yaw)@_rot(0,pitch)


def _leg(points,hip,origin,foot,sprint=False):
    a,b,c = points[hip:hip+3]
    x,y,z,pitch = foot
    target = c+[x,y,-z]
    direction = rig.unit(target-origin)
    foot_rotation = _rot(0,pitch)
    if sprint:
        # Bend in the forward/vertical plane, even as the pelvis turns.
        # Untwist each paw by its own toe angle in the captured stance.
        pole = rig.unit(np.array([0.,-direction[2],direction[1]]))
        toe = points[hip+3]-c
        yaw = np.degrees(np.arctan2(toe[0],-toe[2]))
        foot_rotation = foot_rotation@_rot(1,yaw)
    else:
        axis = rig.unit(c-a)
        pole = rig.unit(b-a-axis*((b-a)@axis))
        pole = _aim(axis,direction)@pole
    thigh,shin = np.linalg.norm(b-a),np.linalg.norm(c-b)
    distance = np.clip(np.linalg.norm(target-origin),abs(thigh-shin)+.001,thigh+shin-.001)
    along = (thigh**2-shin**2+distance**2)/(2*distance)
    knee = along*direction+np.sqrt(max(0,thigh**2-along**2))*pole
    return (_aim(b-a,knee),_aim(c-b,distance*direction-knee),foot_rotation)


def _arm_axes(side,angles):
    reach,elevation,sweep,lift = angles
    return (_rot(1,side*reach)@_rot(2,side*elevation),
            _rot(1,side*sweep)@_rot(0,lift))


def _solve(idle,parents,neutral,channels,frame,name):
    """Solve world orientations first. Every link inherits its parent's
    transformed origin and keeps its original length, including the fingers.
    """
    def value(key):
        return channels[key][frame]

    points = idle[:,:3,3]
    x,drop,advance,yaw,pitch,bank = value("body")
    look,nod,roll,gape = value("face")
    chest = _orient(yaw,pitch,bank)
    head = _orient(look,nod,roll)
    # The hips counter the shoulders. As the back hits the ground the lower
    # spine unrolls with the chest rather than folding at the waist.
    lower = pitch*.48+max(0.,pitch-30)*.57
    angles = {
        3:_orient(-yaw*.43,0,-bank*.42),
        12:_orient(yaw*.43,lower,bank*.52),13:chest,
        14:_orient((yaw+look)/2,(pitch+nod)/2,(bank+roll)/2),15:head,
        19:head@_rot(0,-gape),
    }
    for side,arm,paw,shoulder,brow in ((1,"left","paw_l",21,16),(-1,"right","paw_r",27,17)):
        upper,forearm = _arm_axes(side,value(arm))
        base_upper,base_forearm = _arm_axes(side,neutral[arm])
        sweep,lift,twist,grip = value(paw)
        # Raise and protract the clavicle before the wrist reaches extension.
        reach,elev = value(arm)[:2]-neutral[arm][:2]
        angles[shoulder-1] = chest@_rot(1,side*reach*.105)@_rot(2,side*elev*.12)
        angles[shoulder] = upper@base_upper.T
        angles[shoulder+1] = forearm@_rot(2,side*twist*.42)@base_forearm.T
        wrist = forearm@_rot(1,side*sweep)@_rot(0,lift)@_rot(2,side*twist)@base_forearm.T
        angles[shoulder+2] = wrist
        # The outer claws close first; the index hooks over them. Negative
        # grips spread the two groups in different directions.
        index = grip*(.62+.38*abs(grip))
        angles[shoulder+3] = wrist@_rot(1,side*index*(94 if index>0 else 21))@_rot(0,-17*index)
        angles[shoulder+4] = wrist@_rot(1,side*grip*(71 if grip>0 else 29))@_rot(0,12*grip)
        angles[brow] = head@_rot(2,side*(gape*.29+grip*8))@_rot(0,-gape*.16)

    pose = idle.copy()
    pose[2,:3,3] += [x,-drop,-advance]
    if name in ("Walk","Run","Roar","Swipe_Finish") or name in tinyposes.TRAVEL:
        # Let the hips yield to a long step instead of dragging the planted
        # ankle toward an unreachable target when the torso sways.
        for hip,key in ((4,"foot_r"),(8,"foot_l")):
            dx,dy,dz,_ = value(key)
            ankle = points[hip+2]+[dx,dy,-dz]
            hip_offset = points[3]-points[2]+angles[3]@(points[hip]-points[3])
            reach = np.linalg.norm(np.diff(points[hip:hip+3],axis=0),axis=1).sum()-.01
            offset = pose[2,:3,3]+hip_offset-ankle
            limit = np.sqrt(max(0.,reach**2-offset[0]**2-offset[2]**2))
            pose[2,1,3] -= max(0.,offset[1]-limit)
    delta = np.repeat(np.eye(3)[None],len(idle),axis=0)
    for i in range(3,len(pose)):
        parent = parents[i]
        pose[i,:3,3] = pose[parent,:3,3]+delta[parent]@(points[i]-points[parent])
        if i in (4,8):
            leg = _leg(points,i,pose[i,:3,3],value("foot_l" if i==8 else "foot_r"),name=="Run")
            angles[i],angles[i+1],angles[i+2] = leg
        delta[i] = angles.get(i,delta[parent])
        pose[i,:3,:3] = delta[i]@idle[i,:3,:3]
    return pose


def _paw_vertices(model):
    # Precompute the skinning inputs just for the hands. Checking the wrist
    # alone misses the extra reach of the extended claws on low sweeps.
    for arm,wrist in (("left",23),("right",29)):
        mask = ((model.joints>=wrist)&(model.joints<=wrist+2)&(model.weights>0)).any(axis=1)
        if not mask.any():
            continue
        indices = model.joints[mask]
        vertices = np.column_stack((model.positions[mask],np.ones(mask.sum())))
        local = np.einsum("nkij,nj->nki",model.inverse[indices],vertices)
        yield arm,wrist,indices,local*model.weights[mask,:,None]


def _clear_floor(poses,paws,controls,idle):
    # Gently bend the upper arm upward as the lowest finger approaches the
    # ground. The soft transition avoids a sudden stop at the floor plane.
    changed = np.zeros(len(poses),dtype=bool)
    for arm,wrist,indices,local in paws:
        rows = poses[:,:,1,:][:,indices]
        low = np.einsum("fnki,nki->fn",rows,local).min(axis=1)
        active = low<.15
        if not active.any():
            continue
        changed |= active
        gap = .15-low[active]
        lift = np.where(gap<.20,gap**2/.40,gap-.10)
        length = np.linalg.norm(idle[wrist-1,:3,3]-idle[wrist-2,:3,3])
        elevation = controls[arm][active,1]
        controls[arm][active,1] = np.degrees(np.arcsin(np.clip(
            np.sin(np.radians(elevation))+lift/length,-1.,1.)))
    return np.flatnonzero(changed)


def animate(model):
    """Bake Tiny's authored controls into the local channels used by GLB and the game."""
    idle = model.pose("PTRN_tiny_idle",0)
    neutral = dict(body=np.zeros(6),face=np.zeros(4),paw_l=np.zeros(4),paw_r=np.zeros(4),
                   foot_l=np.zeros(4),foot_r=np.zeros(4),
                   left=_arm_angles(idle[:,:3,3],21,1),right=_arm_angles(idle[:,:3,3],27,-1))
    paws = list(_paw_vertices(model))
    for name,frames in tinyposes.FRAMES.items():
        # Extra samples keep the ankle planted when preview and game resample
        # local rotations between the authored frames.
        intervals = frames*(4 if name=="Run" else 2)
        times = np.linspace(0,frames/30,intervals+1)
        percent = np.linspace(0,100,intervals+1)
        controls = _channels(name,neutral,percent)
        if name in tinyposes.TRAVEL:
            controls.update(_attack_steps(name,percent,idle[:,:3,3],model))
        if name=="Run":
            controls["foot_l"] = _sprint(percent,1,idle[:,:3,3])
            controls["foot_r"] = _sprint(percent,-1,idle[:,:3,3])
        poses = np.stack([_solve(idle,model.parents,neutral,controls,f,name) for f in range(len(times))])
        for f in _clear_floor(poses,paws,controls,idle):
            poses[f] = _solve(idle,model.parents,neutral,controls,f,name)
        local = np.linalg.inv(poses[:,model.parents[2:]])@poses[:,2:]
        tracks = {}
        for i in range(2,len(idle)):
            matrices = local[:,i-2]
            quats = np.array([rig.quaternion(m) for m in matrices])
            for j in range(1,len(quats)):
                if quats[j-1]@quats[j]<0:
                    quats[j] *= -1
            tracks[i,"rotation"] = times,quats
            if i==2 or not np.allclose(matrices[0,:3,3],model.rest[i][:3,3],atol=.0001):
                tracks[i,"translation"] = times,matrices[:,:3,3]
        model.clips[name] = tracks
    return model
