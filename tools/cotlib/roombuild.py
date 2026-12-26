"""Build a room package (Pure3D .p3d) from an imported model scene (see modelimport): textures, shaders, meshes, collision.

What a room package needs, as in the game's own rooms (L1_E1, SoundTest):
  0x19000 Texture  pstr name, u32 14000, w, h, bpp, alphaDepth, nMips, 0, 0, 0
     0x19001 Image (one per mip)  pstr name, u32 14000, w, h, bpp, 0, hasAlpha, 1 (PNG)
        0x19002 ImageData  u32 len + PNG
  0x11000 Shader "simple"  (parameters copied from the game's own pure3dSimpleShader rooms; TEX names the texture)
  0x10000 Mesh  pstr name, u32 0, u32 1 prim group; children 0x10021, 0x10020 PrimitiveGroup (positions, UVs,
          ARGB vertex colours, u32 indices, bounds), 0x122000/0x122001/0x10017/0x1001d (constant), bounds
  0x7010025 room collision (collision.build)
Rooms carry no normals: lighting is baked into the vertex colours (cotlib.lighting: sun, shadows, placed lights;
without it the builder uses a soft fixed sun).
"""
import math
import struct

from . import collision, modelimport, p3d

TEXTURE, IMAGE, IMAGEDATA = 0x19000, 0x19001, 0x19002
SHADER, SH_TEX, SH_INT, SH_FLOAT, SH_COL = 0x11000, 0x11002, 0x11003, 0x11004, 0x11005
MESH, PRIM = 0x10000, 0x10020
MAX_PRIM_VERTS = 65535
MAX_TEXTURE = 1024
SUN = (0.4, 0.8, 0.3)
AMBIENT = 0.6

# parameters of the game's own "simple" room shaders (L1_E1 e815180.p3d), in their order
_SHADER_INTS = [("LIT", 0), ("PALA", 0), ("2SID", 0), ("SHMD", 1), ("FIMD", 1), ("BLMD", 0), ("PLMD", 0),
                ("UVMD", 0), ("CBVM", 4), ("MMIN", 0), ("ACMP", 4), ("CBVP", 0), ("ATST", 0), ("MCBV", 0),
                ("MMAX", 7), ("CBVY", 0)]
_SHADER_FLOATS = [("ACTH", 0.5), ("SHIN", 10.0), ("MSHP", 0.5), ("CBVV", 0.0)]
_SHADER_COLS = [("SPEC", 0xFF000000), ("DIFF", 0xFFFFFFFF), ("AMBI", 0xFFFFFFFF), ("EMIS", 0xFF000000)]


def _key(k):
    return k.encode("latin-1").ljust(4, b"\0")[:4]


def shader_chunk(name, texture, cutout=False, two_sided=False):
    ints = dict(_SHADER_INTS)
    ints["ATST"] = 1 if cutout else 0
    ints["2SID"] = 1 if two_sided else 0
    kids = [p3d.Chunk(SH_TEX, b"TEX\0" + p3d.pack_pstr(texture))]
    kids += [p3d.Chunk(SH_INT, _key(k) + struct.pack("<i", ints[k])) for k, _ in _SHADER_INTS]
    kids += [p3d.Chunk(SH_FLOAT, _key(k) + struct.pack("<f", v)) for k, v in _SHADER_FLOATS]
    kids += [p3d.Chunk(SH_COL, _key(k) + struct.pack("<I", v)) for k, v in _SHADER_COLS]
    data = (p3d.pack_pstr(name) + struct.pack("<I", 0) + p3d.pack_pstr("simple")
            + struct.pack("<4I", 0, 0x21, 0xFFFC3FE1, 0x19))
    return p3d.Chunk(SHADER, data, kids)


# --------------------------------------------------------------------------------------------- textures
def _ensure_qt():
    """Qt's image format plugins (JPEG, ...) need an application object; the editor already has one."""
    from PySide6.QtCore import QCoreApplication
    if QCoreApplication.instance() is None:
        _ensure_qt.app = QCoreApplication([])


def _qimage(data):
    from PySide6.QtGui import QImage
    _ensure_qt()
    img = QImage.fromData(data)
    return None if img.isNull() else img


def _pow2(n, limit=None):
    p = 1
    while p * 2 <= n:
        p *= 2
    if p < n and p * 2 - n < n - p:
        p *= 2
    return max(8, min(limit or MAX_TEXTURE, p))


def _has_transparency(img):
    """True only when some pixel is actually see-through. Many exported PNGs carry an alpha channel that is fully
    opaque; made into cut-out shaders those draw as see-through, unsorted surfaces in the game (floors vanish)."""
    from PySide6.QtGui import QImage
    if not img.hasAlphaChannel():
        return False
    a = img.convertToFormat(QImage.Format_Alpha8)
    data = bytes(a.constBits())[:a.sizeInBytes()]
    bpl, w = a.bytesPerLine(), a.width()
    return any(min(data[y * bpl:y * bpl + w]) < 255 for y in range(a.height()))


def texture_chunk(name, image_bytes=None, color=None, max_size=None):
    """A texture with mips from encoded image bytes (any format Qt reads), or a small solid colour.
    Sides are rounded to powers of two, at most max_size (default MAX_TEXTURE)."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QColor, QImage
    img = _qimage(image_bytes) if image_bytes else None
    if img is None:
        img = QImage(8, 8, QImage.Format_RGB888)
        r, g, b = [max(0, min(255, int(round(c * 255)))) for c in (color or (1, 1, 1))[:3]]
        img.fill(QColor(r, g, b))
    alpha = _has_transparency(img)
    img = img.convertToFormat(QImage.Format_ARGB32 if alpha else QImage.Format_RGB888)
    w, h = _pow2(img.width(), max_size), _pow2(img.height(), max_size)
    if (w, h) != (img.width(), img.height()):
        img = img.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    bpp = 32 if alpha else 24
    mips = []
    while True:
        buf = QByteArray()
        dev = QBuffer(buf)
        dev.open(QIODevice.WriteOnly)
        img.save(dev, "PNG")
        mips.append((img.width(), img.height(), bytes(buf.data())))
        if min(img.width(), img.height()) <= 8:
            break
        img = img.scaled(img.width() // 2, img.height() // 2, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    kids = []
    for i, (mw, mh, png) in enumerate(mips):
        iname = name if i == 0 else f"{name.rsplit('.', 1)[0]}_{i}.png"
        kids.append(p3d.Chunk(IMAGE, p3d.pack_pstr(iname) + struct.pack("<7I", 14000, mw, mh, bpp, 0, int(alpha), 1),
                              [p3d.Chunk(IMAGEDATA, struct.pack("<I", len(png)) + png)]))
    data = p3d.pack_pstr(name) + struct.pack("<9I", 14000, w, h, bpp, 8 if alpha else 0, len(mips), 0, 0, 0)
    return p3d.Chunk(TEXTURE, data, kids), alpha


# --------------------------------------------------------------------------------------------- meshes
def _norm(v):
    ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / ln, v[1] / ln, v[2] / ln) if ln > 0 else (0.0, 1.0, 0.0)


def vertex_normals(pos, tris):
    acc = [[0.0, 0.0, 0.0] for _ in pos]
    for a, b, c in tris:
        pa, pb, pc = pos[a], pos[b], pos[c]
        u = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
        v = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        for k in (a, b, c):
            acc[k][0] += n[0]
            acc[k][1] += n[1]
            acc[k][2] += n[2]
    return [_norm(n) for n in acc]


def _argb(c):
    r, g, b, a = [max(0, min(255, int(round(x * 255)))) for x in c]
    return (a << 24) | (r << 16) | (g << 8) | b


def _bounds_chunks(pos):
    lo = [min(p[a] for p in pos) for a in range(3)]
    hi = [max(p[a] for p in pos) for a in range(3)]
    c = [(lo[a] + hi[a]) / 2 for a in range(3)]
    r = max(math.dist(c, p) for p in pos)
    return [p3d.Chunk(0x10003, struct.pack("<6f", *lo, *hi)), p3d.Chunk(0x10004, struct.pack("<4f", *c, r))]


def mesh_chunk(name, shader, pos, uv, col, tris):
    """One mesh with one triangle-list primitive group (pos/uv/colour per vertex, u32 indices)."""
    idx = [i for t in tris for i in t]
    n = len(pos)
    uv = uv or [(0.0, 0.0)] * n
    prim_data = (struct.pack("<I", 0) + p3d.pack_pstr(shader)
                 + struct.pack("<4I", 0, 0x2021, n, len(idx)) + struct.pack("<5I", 0, 0, 1, 0, 0))
    bounds = _bounds_chunks(pos)
    prim = p3d.Chunk(PRIM, prim_data, [
        p3d.Chunk(0x10026, bytes(4)), p3d.Chunk(0x10027, bytes(4)), p3d.Chunk(0x10011, bytes(1)),
        p3d.Chunk(0x10005, struct.pack(f"<I{3 * n}f", n, *[x for p in pos for x in p])),
        p3d.Chunk(0x10007, struct.pack(f"<II{2 * n}f", n, 0, *[x for p in uv for x in p])),
        p3d.Chunk(0x10008, struct.pack(f"<I{n}I", n, *col)),
        p3d.Chunk(0x1000A, struct.pack(f"<I{len(idx)}I", len(idx), *idx)),
    ] + bounds)
    kids = [p3d.Chunk(0x10021, struct.pack("<8I", 0, *[0x20] * 7)), prim,
            p3d.Chunk(0x122000, struct.pack("<If", 0, 0.5)), p3d.Chunk(0x122001, struct.pack("<If", 0, -1.0)),
            p3d.Chunk(0x10017, struct.pack("<I", 1)),
            p3d.Chunk(0x1001D, struct.pack("<I", 1) + b"\0" + struct.pack("<II", 1, 0), [p3d.Chunk(0x1001D, bytes(4))])]
    return p3d.Chunk(MESH, p3d.pack_pstr(name) + struct.pack("<II", 0, 1), kids + _bounds_chunks(pos))


def _split(m, limit=MAX_PRIM_VERTS):
    """Pieces of a mesh with at most `limit` vertices each (vertices re-indexed per piece)."""
    if len(m["pos"]) <= limit:
        yield m["pos"], m.get("uv"), m.get("_col"), m["tris"]
        return
    remap, tris = {}, []
    for t in m["tris"]:
        new = [v for v in t if v not in remap]
        if len(remap) + len(new) > limit:
            yield _piece(m, remap, tris)
            remap, tris = {}, []
        for v in t:
            remap.setdefault(v, len(remap))
        tris.append(tuple(remap[v] for v in t))
    if tris:
        yield _piece(m, remap, tris)


def _piece(m, remap, tris):
    order = sorted(remap, key=remap.get)
    uv = [m["uv"][v] for v in order] if m.get("uv") else None
    return [m["pos"][v] for v in order], uv, [m["_col"][v] for v in order], tris


# --------------------------------------------------------------------------------------------- package
def build_room(scene, prefix, collide=None, sun=SUN, ambient=AMBIENT):
    """-> (p3d root chunk, info). `prefix` keeps texture/shader/mesh names unique in the game's inventory.
    `collide(material_name, mesh) -> bool` picks what gets collision (default: everything except parts named
    nocol...); parts named colonly... are collision only and aren't drawn (modelimport.part_role)."""
    root = p3d.Chunk(p3d.ROOT_ID)
    sun = _norm(sun)
    textures, shaders, meshes = [], [], []
    mat_shader = {}
    drawn = {m["material"] for m in scene["meshes"] if modelimport.part_role(m) != modelimport.COLONLY}
    for i, (mname, mat) in enumerate(scene["materials"].items()):
        if mname not in drawn:
            continue                                   # used only by collision-only parts
        tname = f"{prefix}_t{i}.png"
        tex, alpha = texture_chunk(tname, mat.get("image"), None if mat.get("image") else mat["color"])
        textures.append(tex)
        sname = f"{prefix}_m{i}"
        shaders.append(shader_chunk(sname, tname, cutout=alpha))
        mat_shader[mname] = (sname, mat)
    col_v, col_t = [], []
    merged = {}
    for m in scene["meshes"]:
        role = modelimport.part_role(m)
        if collide is None and role != modelimport.NOCOL or collide is not None and collide(m["material"], m):
            base = len(col_v)
            col_v += m["pos"]
            col_t += [(a + base, b + base, c + base) for a, b, c in m["tris"]]
        if role == modelimport.COLONLY:
            continue
        sname, mat = mat_shader[m["material"]]
        tint = mat["color"] if mat.get("image") else (1.0, 1.0, 1.0, mat["color"][3])
        cols = []
        if m.get("_light"):                            # baked by cotlib.lighting (sun, shadows, lights)
            for k, lt in enumerate(m["_light"]):
                vc = m["col"][k] if m.get("col") else (1.0, 1.0, 1.0, 1.0)
                cols.append(_argb((min(1.0, tint[0] * vc[0] * lt[0]), min(1.0, tint[1] * vc[1] * lt[1]),
                                   min(1.0, tint[2] * vc[2] * lt[2]), tint[3] * vc[3])))
        else:
            nrm = m.get("nrm") or vertex_normals(m["pos"], m["tris"])
            for k, n in enumerate(nrm):
                light = ambient + (1 - ambient) * max(0.0, n[0] * sun[0] + n[1] * sun[1] + n[2] * sun[2])
                vc = m["col"][k] if m.get("col") else (1.0, 1.0, 1.0, 1.0)
                cols.append(_argb((tint[0] * vc[0] * light, tint[1] * vc[1] * light, tint[2] * vc[2] * light,
                                   tint[3] * vc[3])))
        # one mesh per material: ripped levels come in thousands of small pieces, and the game stops drawing a
        # room's meshes past a few hundred (its own rooms have at most 535; a 1836-mesh room lost its floors)
        g = merged.setdefault(m["material"], {"pos": [], "uv": [], "_col": [], "tris": [], "has_uv": False})
        base = len(g["pos"])
        g["pos"] += m["pos"]
        g["uv"] += m["uv"] if m.get("uv") else [(0.0, 0.0)] * len(m["pos"])
        g["has_uv"] = g["has_uv"] or bool(m.get("uv"))
        g["_col"] += cols
        g["tris"] += [(a + base, b + base, c + base) for a, b, c in m["tris"]]
    for mi, (mname, g) in enumerate(merged.items()):
        if not g["has_uv"]:
            g["uv"] = None
        for pi, (pos, uv, col, tris) in enumerate(_split(g)):
            meshes.append(mesh_chunk(f"{prefix}_{mi}_{pi}Shape", mat_shader[mname][0], pos, uv, col, tris))
    root.children = textures + shaders + meshes
    if col_t:
        root.children.append(collision.build(col_v, col_t))
    info = {"textures": len(textures), "meshes": len(meshes), "collision_tris": len(col_t),
            "triangles": sum(len(g["tris"]) for g in merged.values())}
    return root, info


# --------------------------------------------------------------------------------------------- rooms
# One room's collision must fit the format (65535 triangles; the game's own rooms use under 8000) and its
# drawn geometry stays near the story rooms' size; a bigger level is split into rooms (RESEARCH 22).
ROOM_COLLISION = 40000
ROOM_DRAWN = 80000


def _part(scene, picks):
    """The scene's triangles in `picks` {mesh index: [triangle index]} as a scene of their own."""
    meshes = []
    for mi, tri_ids in sorted(picks.items()):
        m = scene["meshes"][mi]
        remap, tris = {}, []
        for ti in tri_ids:
            t = m["tris"][ti]
            for v in t:
                remap.setdefault(v, len(remap))
            tris.append(tuple(remap[v] for v in t))
        order = sorted(remap, key=remap.get)
        part = dict(m, pos=[m["pos"][v] for v in order], tris=tris)
        for k in ("nrm", "uv", "col", "_light"):
            if m.get(k):
                part[k] = [m[k][v] for v in order]
        meshes.append(part)
    return {"materials": scene["materials"], "meshes": meshes}


def split_scene(scene, max_collision=ROOM_COLLISION, max_drawn=ROOM_DRAWN, max_rooms=32):
    """[(part scene, (xmin, zmin, xmax, zmax))]: the scene cut on the ground plane (by triangle centres, along
    the longer side, at the median) until every part's collision and drawn triangles fit one room. The boxes
    tile the scene's footprint; a triangle belongs to the box holding its centre."""
    items = []
    for mi, m in enumerate(scene["meshes"]):
        role = modelimport.part_role(m)
        for ti, (a, b, c) in enumerate(m["tris"]):
            p = m["pos"]
            items.append((mi, ti, (p[a][0] + p[b][0] + p[c][0]) / 3, (p[a][2] + p[b][2] + p[c][2]) / 3,
                          role != modelimport.NOCOL, role != modelimport.COLONLY))
    if not items:
        return [(scene, (0.0, 0.0, 0.0, 0.0))]
    lo, hi = modelimport.bounds(scene)
    cells = [((lo[0], lo[2], hi[0], hi[2]), items)]
    done = []
    while cells:
        box, its = cells.pop()
        n_col = sum(1 for i in its if i[4])
        n_drawn = sum(1 for i in its if i[5])
        if (n_col <= max_collision and n_drawn <= max_drawn) or len(its) < 2 \
                or len(done) + len(cells) + 1 >= max_rooms:
            done.append((box, its))
            continue
        x0, z0, x1, z1 = box
        k = 2 if (x1 - x0) >= (z1 - z0) else 3              # item field: centre x or z
        cs = sorted(i[k] for i in its)
        cut = cs[len(cs) // 2]
        low = [i for i in its if i[k] < cut]
        high = [i for i in its if i[k] >= cut]
        if not low or not high:
            done.append((box, its))
            continue
        if k == 2:
            cells += [((x0, z0, cut, z1), low), ((cut, z0, x1, z1), high)]
        else:
            cells += [((x0, z0, x1, cut), low), ((x0, cut, x1, z1), high)]
    out = []
    for box, its in sorted(done, key=lambda d: (d[0][1], d[0][0])):
        picks = {}
        for mi, ti, *_ in its:
            picks.setdefault(mi, []).append(ti)
        out.append((_part(scene, picks), box))
    return out
