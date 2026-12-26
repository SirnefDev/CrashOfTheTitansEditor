"""Read static 3D models (Wavefront OBJ + MTL, glTF 2.0 .gltf/.glb) into one plain scene description.

Scene:
  {"materials": {name: {"color": (r, g, b, a) 0..1, "image": encoded image bytes or None, "image_name": str}},
   "meshes": [{"name", "object", "material", "pos": [(x, y, z)], "nrm": [...] or None, "uv": [(u, v)] or None,
               "col": [(r, g, b, a)] or None, "tris": [(a, b, c)]}]}

Parts named (object or material name) starting with "nocol" are drawn without collision; "colonly" parts are
collision that isn't drawn (see part_role). Case doesn't matter: "NoCol_trees", "colonly.floor" both count.

Coordinates come out in the game's space: Y up and LEFT-handed (Pure3D; verified in game with a text wall), so the
right-handed files (OBJ, glTF, Blender, Maya) get Z negated and their triangles' winding swapped, which keeps every
face pointing the same way. Units are the file's own times `scale` (the game's unit is about a metre). UVs keep
the game's origin at the bottom-left of the image (as OBJ; glTF's top-left V is flipped). Triangles end up with
(v1 - v0) x (v2 - v0) pointing out of their front face, as the game's collision expects.
"""
import base64
import json
import math
import os
import struct


def load(path, scale=1.0):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".obj":
        scene = load_obj(path)
    elif ext in (".gltf", ".glb"):
        scene = load_gltf(path)
    else:
        raise ValueError(f"unsupported model format {ext} (use .obj, .gltf or .glb)")
    for m in scene["meshes"]:          # right-handed file -> the game's left-handed space
        m["pos"] = [(x * scale, y * scale, -z * scale) for x, y, z in m["pos"]]
        if m.get("nrm"):
            m["nrm"] = [(x, y, -z) for x, y, z in m["nrm"]]
        m["tris"] = [(a, c, b) for a, b, c in m["tris"]]
    scene["meshes"] = [m for m in scene["meshes"] if m["tris"]]
    if not scene["meshes"]:
        raise ValueError("the model has no triangles")
    return scene


NOCOL, COLONLY = "nocol", "colonly"


def part_role(m):
    """"nocol" (drawn, no collision), "colonly" (collision, not drawn) or None (both), from the part's object,
    mesh or material name ("3:colonly_floor" style glTF material keys count by their name). A part from
    merge_scenes keeps the role it had ("role")."""
    if "role" in m:
        return m["role"]
    for n in (m.get("object") or "", m.get("name") or "", (m.get("material") or "").split(":", 1)[-1]):
        low = n.strip().lower()
        for role in (COLONLY, NOCOL):
            if low.startswith(role):
                return role
    return None


def bounds(scene):
    pts = [p for m in scene["meshes"] for p in m["pos"]]
    return [min(p[a] for p in pts) for a in range(3)], [max(p[a] for p in pts) for a in range(3)]


def _read_image(base, ref):
    if not ref:
        return None, ""
    p = ref if os.path.isabs(ref) else os.path.join(base, ref)
    if not os.path.exists(p):
        p2 = os.path.join(base, os.path.basename(ref.replace("\\", "/")))
        if not os.path.exists(p2):
            return None, os.path.basename(ref)
        p = p2
    with open(p, "rb") as f:
        return f.read(), os.path.basename(p)


# --------------------------------------------------------------------------------------------- OBJ
def _load_mtl(path, mats):
    base = os.path.dirname(path)
    cur = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if not parts or parts[0].startswith("#"):
                continue
            key = parts[0].lower()
            if key == "newmtl":
                cur = " ".join(parts[1:]) or "material"
                mats[cur] = {"color": (1.0, 1.0, 1.0, 1.0), "image": None, "image_name": ""}
            elif cur is None:
                continue
            elif key == "kd" and len(parts) >= 4:
                a = mats[cur]["color"][3]
                mats[cur]["color"] = (float(parts[1]), float(parts[2]), float(parts[3]), a)
            elif key in ("d", "tr") and len(parts) >= 2:
                v = float(parts[1])
                r, g, b, _ = mats[cur]["color"]
                mats[cur]["color"] = (r, g, b, v if key == "d" else 1.0 - v)
            elif key == "map_kd" and len(parts) >= 2:
                # options such as "-s 1 1 1" come before the file name, which may contain spaces
                args, i = parts[1:], 0
                while i < len(args) and args[i].startswith("-"):
                    i += {"-blendu": 2, "-blendv": 2, "-bm": 2, "-boost": 2, "-cc": 2, "-clamp": 2, "-imfchan": 2,
                          "-mm": 3, "-o": 4, "-s": 4, "-t": 4, "-texres": 2}.get(args[i].lower(), 1)
                mats[cur]["image"], mats[cur]["image_name"] = _read_image(base, " ".join(args[i:]))


def load_obj(path):
    base = os.path.dirname(path)
    vs, vts, vns = [], [], []
    mats = {}
    groups = {}          # (object, material) -> mesh being built
    order = []
    obj_name, mat = os.path.splitext(os.path.basename(path))[0], "default"

    def mesh_for():
        key = (obj_name, mat)
        if key not in groups:
            groups[key] = {"name": f"{obj_name}_{mat}" if mat != "default" else obj_name, "object": obj_name,
                           "material": mat,
                           "pos": [], "nrm": [], "uv": [], "col": [], "tris": [], "_map": {}}
            order.append(key)
        return groups[key]

    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if not parts or parts[0].startswith("#"):
                continue
            key = parts[0]
            if key == "v" and len(parts) >= 4:
                vs.append(tuple(float(x) for x in parts[1:4]))
                if len(parts) >= 7:       # common "v x y z r g b" extension
                    vs[-1] = vs[-1] + tuple(float(x) for x in parts[4:7])
            elif key == "vt" and len(parts) >= 3:
                vts.append((float(parts[1]), float(parts[2])))
            elif key == "vn" and len(parts) >= 4:
                vns.append(tuple(float(x) for x in parts[1:4]))
            elif key in ("o", "g") and len(parts) >= 2:
                obj_name = " ".join(parts[1:])
            elif key == "usemtl":
                mat = " ".join(parts[1:]) or "default"
            elif key == "mtllib":
                mp = os.path.join(base, " ".join(parts[1:]))
                if os.path.exists(mp):
                    _load_mtl(mp, mats)
            elif key == "f" and len(parts) >= 4:
                m = mesh_for()
                idx = []
                for ref in parts[1:]:
                    bits = (ref.split("/") + ["", ""])[:3]
                    vi = int(bits[0])
                    vi = vi - 1 if vi > 0 else len(vs) + vi
                    ti = int(bits[1]) if bits[1] else 0
                    ti = (ti - 1 if ti > 0 else len(vts) + ti) if ti else None
                    ni = int(bits[2]) if bits[2] else 0
                    ni = (ni - 1 if ni > 0 else len(vns) + ni) if ni else None
                    k = (vi, ti, ni)
                    if k not in m["_map"]:
                        m["_map"][k] = len(m["pos"])
                        v = vs[vi]
                        m["pos"].append(v[:3])
                        m["col"].append((v[3], v[4], v[5], 1.0) if len(v) >= 6 else None)
                        m["uv"].append(vts[ti] if ti is not None else None)
                        m["nrm"].append(vns[ni] if ni is not None else None)
                    idx.append(m["_map"][k])
                for i in range(1, len(idx) - 1):      # fan, counter-clockwise like the face
                    m["tris"].append((idx[0], idx[i], idx[i + 1]))
    meshes = []
    for key in order:
        m = groups.pop(key)
        del m["_map"]
        for k in ("uv", "nrm", "col"):
            if any(x is None for x in m[k]):
                m[k] = None
        meshes.append(m)
    for m in meshes:
        mats.setdefault(m["material"], {"color": (1.0, 1.0, 1.0, 1.0), "image": None, "image_name": ""})
    return {"materials": mats, "meshes": meshes}


# --------------------------------------------------------------------------------------------- glTF
_COMP = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
_NORM = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}


def _mat_mul(a, b):
    return [sum(a[r + 4 * k] * b[k + 4 * c] for k in range(4)) for c in range(4) for r in range(4)]


def _node_matrix(node):
    """Column-major 4x4 like glTF."""
    if "matrix" in node:
        return list(node["matrix"])
    tx, ty, tz = node.get("translation", (0, 0, 0))
    qx, qy, qz, qw = node.get("rotation", (0, 0, 0, 1))
    sx, sy, sz = node.get("scale", (1, 1, 1))
    r = [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy + qz * qw), 2 * (qx * qz - qy * qw),
         2 * (qx * qy - qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz + qx * qw),
         2 * (qx * qz + qy * qw), 2 * (qy * qz - qx * qw), 1 - 2 * (qx * qx + qy * qy)]
    return [r[0] * sx, r[1] * sx, r[2] * sx, 0, r[3] * sy, r[4] * sy, r[5] * sy, 0,
            r[6] * sz, r[7] * sz, r[8] * sz, 0, tx, ty, tz, 1]


def load_gltf(path):
    base = os.path.dirname(path)
    with open(path, "rb") as f:
        raw = f.read()
    bin_chunk = None
    if raw[:4] == b"glTF":
        _magic, _ver, total = struct.unpack_from("<3I", raw, 0)
        off, doc = 12, None
        while off < total:
            ln, kind = struct.unpack_from("<2I", raw, off)
            body = raw[off + 8: off + 8 + ln]
            if kind == 0x4E4F534A:
                doc = json.loads(body.decode("utf-8"))
            elif kind == 0x004E4942:
                bin_chunk = body
            off += 8 + ln
    else:
        doc = json.loads(raw.decode("utf-8"))

    buffers = []
    for b in doc.get("buffers", []):
        uri = b.get("uri")
        if uri is None:
            buffers.append(bin_chunk or b"")
        elif uri.startswith("data:"):
            buffers.append(base64.b64decode(uri.split(",", 1)[1]))
        else:
            with open(os.path.join(base, uri.replace("%20", " ")), "rb") as f:
                buffers.append(f.read())

    def view_bytes(vi):
        v = doc["bufferViews"][vi]
        o = v.get("byteOffset", 0)
        return buffers[v["buffer"]][o:o + v["byteLength"]], v.get("byteStride")

    def accessor(ai):
        a = doc["accessors"][ai]
        fmt, size = _COMP[a["componentType"]]
        nc, count = _NCOMP[a["type"]], a["count"]
        if "bufferView" not in a:
            return [tuple([0] * nc)] * count
        data, stride = view_bytes(a["bufferView"])
        o = a.get("byteOffset", 0)
        stride = stride or size * nc
        out = [struct.unpack_from(f"<{nc}{fmt}", data, o + i * stride) for i in range(count)]
        if a.get("normalized") and fmt != "f":
            d = _NORM[a["componentType"]]
            out = [tuple(max(-1.0, x / d) for x in t) for t in out]
        return out

    mats = {}
    images = doc.get("images", [])
    for i, m in enumerate(doc.get("materials", [])):
        name = m.get("name") or f"material{i}"
        pbr = m.get("pbrMetallicRoughness", {})
        col = tuple(pbr.get("baseColorFactor", (1, 1, 1, 1)))
        img, img_name = None, ""
        tex = pbr.get("baseColorTexture")
        if tex is not None:
            src = doc["textures"][tex["index"]].get("source")
            if src is not None:
                im = images[src]
                if "bufferView" in im:
                    img = view_bytes(im["bufferView"])[0]
                    img_name = im.get("name") or f"image{src}"
                elif im.get("uri", "").startswith("data:"):
                    img = base64.b64decode(im["uri"].split(",", 1)[1])
                    img_name = im.get("name") or f"image{src}"
                else:
                    img, img_name = _read_image(base, im.get("uri", "").replace("%20", " "))
        mats[f"{i}:{name}"] = {"color": col, "image": img, "image_name": img_name}

    meshes = []

    def visit(ni, parent):
        node = doc["nodes"][ni]
        mtx = _mat_mul(parent, _node_matrix(node))
        if "mesh" in node:
            mesh = doc["meshes"][node["mesh"]]
            nrm_m = mtx  # fine for rotations and uniform scale; normals are renormalized
            flip = _det3(mtx) < 0
            for pi, prim in enumerate(mesh.get("primitives", [])):
                if prim.get("mode", 4) != 4 or "POSITION" not in prim["attributes"]:
                    continue
                at = prim["attributes"]
                pos = [_xform(mtx, p, 1.0) for p in accessor(at["POSITION"])]
                nrm = [_unit(_xform(nrm_m, n, 0.0)) for n in accessor(at["NORMAL"])] if "NORMAL" in at else None
                uv = [(u, 1.0 - v) for u, v in accessor(at["TEXCOORD_0"])] if "TEXCOORD_0" in at else None
                col = None
                if "COLOR_0" in at:
                    col = [tuple(c) + (1.0,) if len(c) == 3 else tuple(c) for c in accessor(at["COLOR_0"])]
                idx = [i[0] for i in accessor(prim["indices"])] if "indices" in prim else list(range(len(pos)))
                tris = [(idx[i], idx[i + 1], idx[i + 2]) for i in range(0, len(idx) - 2, 3)]
                if flip:
                    tris = [(a, c, b) for a, b, c in tris]
                mi = prim.get("material")
                if mi is None:
                    mat = "default"
                    mats.setdefault(mat, {"color": (1, 1, 1, 1), "image": None, "image_name": ""})
                else:
                    mat = f"{mi}:{doc['materials'][mi].get('name') or f'material{mi}'}"
                meshes.append({"name": f"{mesh.get('name') or node.get('name') or 'mesh'}_{pi}", "material": mat,
                               "object": node.get("name") or mesh.get("name") or "",
                               "pos": pos, "nrm": nrm, "uv": uv, "col": col, "tris": tris})
        for c in node.get("children", []):
            visit(c, mtx)

    ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    scenes = doc.get("scenes") or [{"nodes": list(range(len(doc.get("nodes", []))))}]
    for ni in scenes[doc.get("scene", 0)].get("nodes", []):
        visit(ni, ident)
    return {"materials": mats, "meshes": meshes}


def _xform(m, p, w):
    x, y, z = p[:3]
    return (m[0] * x + m[4] * y + m[8] * z + m[12] * w,
            m[1] * x + m[5] * y + m[9] * z + m[13] * w,
            m[2] * x + m[6] * y + m[10] * z + m[14] * w)


def _det3(m):
    return (m[0] * (m[5] * m[10] - m[9] * m[6]) - m[4] * (m[1] * m[10] - m[9] * m[2])
            + m[8] * (m[1] * m[6] - m[5] * m[2]))


def _unit(v):
    ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / ln, v[1] / ln, v[2] / ln) if ln > 0 else (0.0, 1.0, 0.0)


# ---------------------------------------------------------------------------------------------- placing
def rotation_matrix(rot):
    """Game rotation (rx, ry, rz) radians -> 3x3 rows, order Y*X*Z (the editor viewport's euler_matrix)."""
    rx, ry, rz = rot
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    X = ((1, 0, 0), (0, cx, -sx), (0, sx, cx))
    Y = ((cy, 0, sy), (0, 1, 0), (-sy, 0, cy))
    Z = ((cz, -sz, 0), (sz, cz, 0), (0, 0, 1))

    def mul(a, b):
        return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))
    return mul(mul(Y, X), Z)


def pivot(scene):
    """The point a model is placed by: the middle of its footprint, at its lowest point."""
    lo, hi = bounds(scene)
    return [(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2]


def transform_scene(scene, position=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1), origin=(0, 0, 0)):
    """A copy of the scene with every point moved: p -> position + R * (scale * (p - origin)), as the editor
    draws a placed model. A mirroring scale (odd number of negative axes) flips the triangles back."""
    R = rotation_matrix(rotation)
    s = [float(v) for v in scale]
    o = [float(v) for v in origin]
    t = [float(v) for v in position]

    def pt(p):
        q = [(p[i] - o[i]) * s[i] for i in range(3)]
        return tuple(t[i] + R[i][0] * q[0] + R[i][1] * q[1] + R[i][2] * q[2] for i in range(3))

    inv = [1.0 / v if v else 0.0 for v in s]

    def nrm(n):                                         # normals: R * S^-1 * n, renormalised
        q = [n[i] * inv[i] for i in range(3)]
        return _unit(tuple(R[i][0] * q[0] + R[i][1] * q[1] + R[i][2] * q[2] for i in range(3)))
    flip = s[0] * s[1] * s[2] < 0
    meshes = []
    for m in scene["meshes"]:
        m2 = dict(m, pos=[pt(p) for p in m["pos"]],
                  nrm=[nrm(n) for n in m["nrm"]] if m.get("nrm") else None,
                  tris=[(a, c, b) for a, b, c in m["tris"]] if flip else list(m["tris"]))
        meshes.append(m2)
    return {"materials": scene["materials"], "meshes": meshes}


def merge_scenes(scenes):
    """One scene from several [(key, scene)]: material names get the key in front (no clashes); a part keeps its
    collision role (part_role) by carrying it in "role"."""
    mats, meshes = {}, []
    for key, sc in scenes:
        for name, mat in sc["materials"].items():
            mats[f"{key}/{name}"] = mat
        for m in sc["meshes"]:
            meshes.append(dict(m, material=f"{key}/{m['material']}", role=m.get("role", part_role(m))))
    return {"materials": mats, "meshes": meshes}
