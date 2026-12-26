"""Embedded glTF 2.0 character interchange. Local rotations are XYZW, matrices act on columns."""
import json
import struct
import numpy as np


def unit(v):
    v = np.asarray(v)
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-10)


def quaternion(m):
    # Largest eigenvector remains stable near a half turn.
    (a,b,c),(d,e,f),(g,h,i) = m[:3,:3]
    q = np.linalg.eigh([[a-e-i,b+d,c+g,h-f], [b+d,e-a-i,f+h,c-g],
                         [c+g,f+h,i-a-e,d-b], [h-f,c-g,d-b,a+e+i]])[1][:,-1]
    return q if q[3] >= 0 else -q


def matrix(p, q):
    x,y,z,w = unit(q)
    return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w),p[0]],
                     [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w),p[1]],
                     [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y),p[2]],
                     [0,0,0,1]], dtype=float)


def axis(i, degrees):
    v = np.zeros(4)
    v[i], v[3] = np.sin(np.radians(degrees/2)), np.cos(np.radians(degrees/2))
    return matrix([0]*3, v)


def sample(track, t):
    times, values = track
    j = np.searchsorted(times, t)
    if j == 0 or j == len(times):
        return values[0 if j == 0 else -1]
    a, b = values[j-1], values[j]
    u = (t-times[j-1]) / (times[j]-times[j-1])
    if len(a) == 4:
        return unit(a*(1-u) + b*(u if a@b >= 0 else -u))
    return a*(1-u) + b*u


class Rig:
    def __init__(self):
        self.names, self.parents, self.rest, self.clips = [], [], [], {}

    def duration(self, name):
        return max(t[-1] for t, _ in self.clips[name].values())

    def pose(self, name=None, t=0):
        world = []
        tracks = self.clips.get(name, {})
        for i, rest in enumerate(self.rest):
            m = rest.copy()
            if (i, "rotation") in tracks:
                m = matrix(rest[:3,3], sample(tracks[i, "rotation"], t))
            if (i, "translation") in tracks:
                m[:3,3] = sample(tracks[i, "translation"], t)
            parent = self.parents[i]
            world.append(world[parent] @ m if parent >= 0 else m)
        return np.array(world)

    def skin(self, name, t):
        return self.skin_pose(self.pose(name, t))

    def skin_pose(self, pose):
        """(positions, normals) of the mesh with its bones at these world transforms."""
        transforms = pose @ self.inverse
        blended = np.einsum("ni,nijk->njk", self.weights, transforms[self.joints])
        return (np.einsum("nij,nj->ni", blended[:,:3,:3], self.positions) + blended[:,:3,3],
                unit(np.einsum("nij,nj->ni", blended[:,:3,:3], self.normals)))


def glb(rig):
    views, acc, buf = [], [], bytearray()

    def view(data):
        views.append(dict(buffer=0, byteLength=len(data), byteOffset=len(buf)))
        buf.extend(data)
        buf.extend(bytes(-len(buf) % 4))
        return len(views)-1

    def array(a, typ, code=5126):
        a = np.asarray(a, {5126:"<f4",5123:"<u2",5125:"<u4"}[code])
        item = dict(bufferView=view(a.tobytes()), componentType=code, count=len(a), type=typ)
        if typ in ("VEC3", "SCALAR"):
            item.update(min=np.atleast_1d(a.min(axis=0)).tolist(), max=np.atleast_1d(a.max(axis=0)).tolist())
        acc.append(item)
        return len(acc)-1

    nodes, roots = [], []
    for i, m in enumerate(rig.rest):
        nodes.append(dict(name=rig.names[i], translation=m[:3,3].tolist(), rotation=quaternion(m).tolist()))
        if rig.parents[i] < 0:
            roots.append(i)
        else:
            nodes[rig.parents[i]].setdefault("children", []).append(i)
    roots.append(len(nodes))
    skin = dict(joints=list(range(len(nodes))), inverseBindMatrices=array(rig.inverse.transpose(0,2,1),"MAT4"))
    nodes.append(dict(mesh=0, skin=0, name="Body"))
    attrs = dict(POSITION=array(rig.positions,"VEC3"), NORMAL=array(rig.normals,"VEC3"),
                 TEXCOORD_0=array(rig.uv,"VEC2"), JOINTS_0=array(rig.joints,"VEC4",5123),
                 WEIGHTS_0=array(rig.weights,"VEC4"))
    prim = dict(attributes=attrs, indices=array(rig.indices.flatten(),"SCALAR",5125), material=0)
    anims = []
    for name, tracks in rig.clips.items():
        channels, samplers = [], []
        for (i,path), (times,values) in tracks.items():
            channels.append(dict(sampler=len(samplers), target=dict(node=i, path=path)))
            samplers.append(dict(input=array(times,"SCALAR"), output=array(values, "VEC4" if path=="rotation" else "VEC3")))
        anims.append(dict(name=name, channels=channels, samplers=samplers))
    material = dict(doubleSided=True, pbrMetallicRoughness=dict(baseColorTexture=dict(index=0), metallicFactor=0))
    image = dict(mimeType="image/png", bufferView=view(rig.image))
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=roots)], nodes=nodes,
               skins=[skin], animations=anims, meshes=[dict(primitives=[prim])], materials=[material],
               images=[image], textures=[dict(source=0)], buffers=[dict(byteLength=len(buf))],
               bufferViews=views, accessors=acc)
    data = json.dumps(doc, separators=(",",":")).encode()
    data += b" " * (-len(data) % 4)
    return (struct.pack("<4sIII4s",b"glTF",2,28+len(data)+len(buf),len(data),b"JSON") + data +
            struct.pack("<I4s",len(buf),b"BIN\0") + buf)


def load(data):
    if data[:8] != b"glTF\x02\0\0\0":
        raise ValueError("Export a binary glTF 2.0 (.glb) with skinning and animations.")
    size = struct.unpack_from("<I",data,12)[0]
    doc = json.loads(data[20:20+size])
    buf = memoryview(data)[28+size:]

    def view(idx):
        v = doc["bufferViews"][idx]
        start = v.get("byteOffset",0)
        return buf[start:start+v["byteLength"]], v.get("byteStride")

    def read(idx):
        a = doc["accessors"][idx]
        raw, stride = view(a["bufferView"])
        dtype = np.dtype({5126:"<f4",5125:"<u4",5123:"<u2",5121:"u1"}[a["componentType"]])
        width = dict(SCALAR=1,VEC2=2,VEC3=3,VEC4=4,MAT4=16)[a["type"]]
        ar = np.ndarray((a["count"],width), dtype, raw, a.get("byteOffset",0),
                        strides=(stride or width*dtype.itemsize,dtype.itemsize)).copy()
        if a.get("normalized"):
            ar = ar.astype(float)/np.iinfo(dtype).max
        if not np.isfinite(ar).all():
            raise ValueError("Non-finite model coordinates")
        return ar

    if len(doc.get("skins", [])) != 1 or len(doc["meshes"]) != 1 or len(doc["meshes"][0]["primitives"]) != 1:
        raise ValueError("Use one armature, one skinned mesh and one material in the GLB.")
    rig = Rig()
    skin = doc["skins"][0]
    nodes = doc["nodes"]
    parents = {j:i for i,n in enumerate(nodes) for j in n.get("children",[])}
    order = []
    def add(i):
        if i not in order:
            order.append(i)
            for child in nodes[i].get("children",[]):
                if child in skin["joints"]:
                    add(child)
    for i in skin["joints"]:
        if parents.get(i) not in skin["joints"]:
            add(i)
    if len(order)!=len(skin["joints"]) or not 1 <= len(order) <= 128:
        raise ValueError("Use an acyclic rig of 1–128 bones.")
    for i in order:
        node = nodes[i]
        rig.names.append(node["name"])
        rig.parents.append(order.index(parents[i]) if parents.get(i) in order else -1)
        m = (np.array(node["matrix"]).reshape(4,4).T if "matrix" in node else
             matrix(node.get("translation",[0]*3), node.get("rotation",[0,0,0,1])))
        if not np.allclose(node.get("scale",[1]*3),1,atol=1e-4):
            raise ValueError("Apply bone scale before export.")
        rig.rest.append(m)
    if len(set(rig.names)) != len(order):
        raise ValueError("Bone names must be unique.")
    perm = [skin["joints"].index(i) for i in order]
    rig.inverse = read(skin["inverseBindMatrices"])[perm].reshape(-1,4,4).transpose(0,2,1)
    prim = doc["meshes"][0]["primitives"][0]
    attrs = prim["attributes"]
    rig.positions, rig.normals, rig.uv = [read(attrs[k]) for k in ("POSITION","NORMAL","TEXCOORD_0")]
    rig.indices = read(prim["indices"]).reshape(-1,3)
    rig.joints = np.argsort(perm)[read(attrs["JOINTS_0"])]
    rig.weights = read(attrs["WEIGHTS_0"])
    if rig.indices.max() >= len(rig.positions) or not np.allclose(rig.weights.sum(1),1,atol=.01):
        raise ValueError("Check triangle indices and normalize the skin weights.")
    tex = doc["materials"][prim["material"]]["pbrMetallicRoughness"]["baseColorTexture"]["index"]
    image = doc["images"][doc["textures"][tex]["source"]]
    rig.image = bytes(view(image["bufferView"])[0])
    for i, anim in enumerate(doc.get("animations",[])):
        tracks = {}
        for ch in anim["channels"]:
            target = ch["target"]
            if target.get("node") not in order:
                continue
            sm = anim["samplers"][ch["sampler"]]
            path = target["path"]
            values = read(sm["output"])
            if path == "scale" and np.allclose(values,1,atol=1e-4):
                continue
            mode = sm.get("interpolation","LINEAR")
            if path not in ("translation","rotation") or mode not in ("LINEAR","STEP"):
                raise ValueError("Bake animation to linear rotation and translation keys before export.")
            times = read(sm["input"]).flatten()
            if len(times)!=len(values) or np.any(np.diff(times)<=0):
                raise ValueError("Invalid animation times")
            if mode == "STEP" and len(times)>1:
                # Blender exports constant channels as stepped keys. Hold through the last
                # representable instant before the following key when sampling linearly.
                times = np.repeat(times.astype(float),2)[1:]
                times[1::2] = np.nextafter(times[1::2],-np.inf)
                values = np.repeat(values,2,axis=0)[:-1]
            tracks[order.index(target["node"]),path] = times,values
        if tracks:
            rig.clips[anim.get("name",f"Clip {i+1}")] = tracks
    if not rig.clips:
        raise ValueError("The GLB needs at least one skeletal animation.")
    return rig
