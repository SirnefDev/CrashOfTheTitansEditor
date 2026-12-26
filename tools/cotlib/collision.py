"""Room collision (Pure3D 0x7010025) for Crash of the Titans: read it, and build it from plain triangles.

Layout (all little-endian), as found in every room package:

  0x7010025  pstr name ("room_collision") + u32 1
    0x7010001  12 zero bytes
      0x701000a  u32 5, u32 0, u32 0, f32 min xyz, f32 max xyz       (bounds of the vertices)
        0x7000006  u32 nt, nt x (u16 v0, v1, v2, u16 edge bits)      (bit k: edge k is open or convex)
        0x7000003  u32 nv, nv x f32 xyz
        0x7000008  u32 nwords, nwords x u16                          (the lookup tree, see below)
        0x7016000  optional surface materials (left out here: the game then uses the default surface)
        0x7000748  u32 nt, nt x (i32 neighbour across v0v1, v1v2, v2v0 or -1, f32 1.9 x3, f32 normal xyz)

Lookup tree (walked by the game at 0x823B8278 with a query box quantized by 0x823B36B0 as
trunc((p - min) * 65535 / (max - min)), clamped to 0..65535 and widened by 2 on each side):

  u16 header: bits 14-15 split axis (3 = no split), bits 12-13 count packing:
              0: n = h & 0xfff                     low and high are child offsets
              1: n = h & 0x3f, nlow = h>>6 & 0x3f  low is an inline list,  high a child offset
              2: n = h & 0x3f, nhigh = h>>6 & 0x3f low a child offset,     high an inline list
              3: nlow = h>>8 & 15, nhigh = h>>4 & 15, n = h & 15  both inline lists
  n u16 triangles that are always tested,
  then, if the axis is not 3: u16 split; low side (visited when query min <= split); high side
  (visited when query max >= split). A child offset is in u16 words from the start of this node.

The builder only writes type 0 nodes (children) and leaves (axis 3), which is all the walker needs.
"""
import math
import struct

from . import p3d

ID_COLLISION = 0x7010025
ID_SET = 0x7010001
ID_GEOMETRY = 0x701000A
ID_TRIANGLES = 0x7000006
ID_VERTICES = 0x7000003
ID_TREE = 0x7000008
ID_MATERIALS = 0x7016000
ID_ADJACENCY = 0x7000748

QMAX = 65535
LEAF_SIZE = 8
MAX_DEPTH = 32
CONVEX_EDGE_DEG = 20.0


# ---------------------------------------------------------------------------------------------- read
def geometry_of(col):
    """The 0x701000a chunk of a 0x7010025 collision chunk."""
    return col.children[0].children[0]


def read(col):
    """Vertices, triangles (v0, v1, v2, edge bits) and bounds of a collision chunk."""
    geo = geometry_of(col)
    parts = {c.id: c for c in geo.children}
    nv = struct.unpack_from("<I", parts[ID_VERTICES].data)[0]
    verts = [struct.unpack_from("<3f", parts[ID_VERTICES].data, 4 + 12 * i) for i in range(nv)]
    nt = struct.unpack_from("<I", parts[ID_TRIANGLES].data)[0]
    tris = [struct.unpack_from("<4H", parts[ID_TRIANGLES].data, 4 + 8 * i) for i in range(nt)]
    bmin = struct.unpack_from("<3f", geo.data, 12)
    bmax = struct.unpack_from("<3f", geo.data, 24)
    return {"verts": verts, "tris": tris, "min": bmin, "max": bmax}


def walk_tree(words):
    """Yield (node index, axis, split, always, low, high) for every node; low/high are lists or ints."""
    stack = [0]
    while stack:
        node = walk_tree_at(words, stack.pop())[0]
        for side in node[4:]:
            if isinstance(side, int):
                stack.append(side)
        yield node


def query(col, lo, hi):
    """Triangle indices the game would test for the world-space box lo..hi (for checks and tests)."""
    info = read(col)
    parts = {c.id: c for c in geometry_of(col).children}
    n = struct.unpack_from("<I", parts[ID_TREE].data)[0]
    words = struct.unpack_from(f"<{n}H", parts[ID_TREE].data, 4)
    qlo, qhi = [], []
    for a in range(3):
        s = _scale(info["min"][a], info["max"][a])
        qlo.append(max(0, _q(lo[a], info["min"][a], s) - 2))
        qhi.append(min(QMAX, _q(hi[a], info["min"][a], s) + 2))
    found, stack = set(), [0]
    while stack:
        i = stack.pop()
        for node in walk_tree_at(words, i):
            idx, axis, split, always, low, high = node
            found.update(always)
            if axis == 3:
                continue
            if qlo[axis] <= split:
                if isinstance(low, list):
                    found.update(low)
                else:
                    stack.append(low)
            if qhi[axis] >= split:
                if isinstance(high, list):
                    found.update(high)
                else:
                    stack.append(high)
    return found


def walk_tree_at(words, i):
    """The single node at word i (same tuple as walk_tree, without descending)."""
    h = words[i]
    typ, axis = (h >> 12) & 3, (h >> 14) & 3
    nlo = nhi = 0
    if typ == 0:
        n = h & 0xFFF
    elif typ == 1:
        n, nlo = h & 0x3F, (h >> 6) & 0x3F
    elif typ == 2:
        n, nhi = h & 0x3F, (h >> 6) & 0x3F
    else:
        nlo, nhi, n = (h >> 8) & 15, (h >> 4) & 15, h & 15
    p = i + 1
    always = list(words[p:p + n])
    p += n
    if axis == 3:
        return [(i, axis, None, always, None, None)]
    split = words[p]
    p += 1
    if typ & 1:
        low = list(words[p:p + nlo])
        p += nlo
    else:
        low = i + words[p]
        p += 1
    high = list(words[p:p + nhi]) if typ & 2 else i + words[p]
    return [(i, axis, split, always, low, high)]


# ---------------------------------------------------------------------------------------------- build
def _scale(lo, hi):
    return QMAX / (hi - lo) if hi > lo else 0.0


def _q(v, lo, s):
    return min(QMAX, max(0, int((v - lo) * s)))


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _normal(v0, v1, v2):
    n = _cross(_sub(v1, v0), _sub(v2, v0))
    ln = math.sqrt(_dot(n, n))
    return (n[0] / ln, n[1] / ln, n[2] / ln) if ln > 0 else (0.0, 1.0, 0.0)


def weld(verts, tris, eps=1e-4):
    """Merge vertices closer than eps and drop degenerate triangles. Returns (verts, tris)."""
    out, remap, cell = [], [], {}
    for v in verts:
        key = tuple(round(c / eps) for c in v)
        if key not in cell:
            cell[key] = len(out)
            out.append(tuple(float(c) for c in v))
        remap.append(cell[key])
    tt = []
    for t in tris:
        a, b, c = remap[t[0]], remap[t[1]], remap[t[2]]
        if a != b and b != c and a != c:
            n = _cross(_sub(out[b], out[a]), _sub(out[c], out[a]))
            if _dot(n, n) > 1e-12:
                tt.append((a, b, c))
    return out, tt


def adjacency(verts, tris):
    """Per triangle: neighbours across v0v1, v1v2, v2v0 (-1 = none) and the unit normal."""
    edges = {}
    for i, t in enumerate(tris):
        for k in range(3):
            edges.setdefault((t[k], t[(k + 1) % 3]), []).append(i)
    nbs, normals = [], []
    for i, t in enumerate(tris):
        row = []
        for k in range(3):
            a, b = t[k], t[(k + 1) % 3]
            cand = [j for j in edges.get((b, a), []) if j != i]
            if not cand:  # badly wound neighbour: still share the edge
                cand = [j for j in edges.get((a, b), []) if j != i]
            row.append(cand[0] if cand else -1)
        nbs.append(row)
        normals.append(_normal(verts[t[0]], verts[t[1]], verts[t[2]]))
    return nbs, normals


def edge_bits(verts, tris, nbs, normals):
    """Bit k set when edge k is open or convex by more than CONVEX_EDGE_DEG (as the original exporter)."""
    cos_lim = math.cos(math.radians(CONVEX_EDGE_DEG))
    bits = []
    for i, t in enumerate(tris):
        b = 0
        for k in range(3):
            j = nbs[i][k]
            if j < 0:
                b |= 1 << k
                continue
            far = [v for v in tris[j][:3] if v not in t[:3]]
            if not far:
                continue
            side = _dot(_sub(verts[far[0]], verts[t[0]]), normals[i])
            if side < -1e-4 and _dot(normals[i], normals[j]) < cos_lim:
                b |= 1 << k
        bits.append(b)
    return bits


def bounds(verts, pad_flat=0.5):
    """Vertex bounds; an axis with no extent (a flat floor) is widened so the quantization stays finite."""
    lo = [min(v[a] for v in verts) for a in range(3)]
    hi = [max(v[a] for v in verts) for a in range(3)]
    for a in range(3):
        if hi[a] - lo[a] < 1e-3:
            lo[a] -= pad_flat
            hi[a] += pad_flat
    return lo, hi


def build_tree(verts, tris, lo, hi):
    """Words of the 0x7000008 lookup tree for the triangles (conservative: never misses a triangle).

    First try: a triangle crossing a split goes to both sides (selective, like the original exporter). With
    many large, overlapping triangles that copying can grow the tree past its 16-bit offsets even for a few
    hundred triangles, so then the tree is rebuilt with crossing triangles kept in the node's own
    "always tested" list instead (no copies: the size stays proportional to the triangle count)."""
    try:
        return _build_tree(verts, tris, lo, hi, copy_crossing=True)
    except _TreeTooLarge:
        return _build_tree(verts, tris, lo, hi, copy_crossing=False)


class _TreeTooLarge(ValueError):
    pass


def _build_tree(verts, tris, lo, hi, copy_crossing):
    scales = [_scale(lo[a], hi[a]) for a in range(3)]
    qlo, qhi, mid = [], [], []
    for t in tris:
        ps = [verts[v] for v in t[:3]]
        mn = [min(p[a] for p in ps) for a in range(3)]
        mx = [max(p[a] for p in ps) for a in range(3)]
        qlo.append([max(0, math.floor((mn[a] - lo[a]) * scales[a])) for a in range(3)])
        qhi.append([min(QMAX, math.ceil((mx[a] - lo[a]) * scales[a])) for a in range(3)])
        mid.append([(qlo[-1][a] + qhi[-1][a]) // 2 for a in range(3)])

    def node(ids, depth):
        if len(ids) <= LEAF_SIZE or depth >= MAX_DEPTH:
            return ("leaf", ids)
        # A triangle crossing the split goes to both sides (as the original exporter does): a query
        # on one side then still finds it, and the tree stays selective for large triangles.
        best = None
        for a in range(3):
            ms = sorted(mid[i][a] for i in ids)
            split = ms[len(ms) // 2]
            low = [i for i in ids if qlo[i][a] <= split]
            high = [i for i in ids if qhi[i][a] >= split]
            score = max(len(low), len(high))
            if best is None or score < best[0]:
                best = (score, a, split, low, high)
        if best[0] > len(ids) * 0.85:
            return ("leaf", ids)
        _, a, split, low, high = best
        if copy_crossing:
            return ("split", a, split, [], node(low, depth + 1), node(high, depth + 1))
        lows, highs = set(low), set(high)
        always = [i for i in ids if i in lows and i in highs]
        if len(always) > 0xFFF or len(always) == len(ids):
            return ("leaf", ids)
        return ("split", a, split, always, node([i for i in low if i not in highs], depth + 1),
                node([i for i in high if i not in lows], depth + 1))

    words = []

    def emit(nd):
        start = len(words)
        if nd[0] == "leaf":
            ids = nd[1]
            if len(ids) > 0xFFF:
                raise _TreeTooLarge(f"collision: {len(ids)} triangles can't be told apart (over 4095 in one spot)")
            words.append(0xC000 | len(ids))
            words.extend(ids)
            return start
        _, a, split, always, low, high = nd
        if len(always) > 0xFFF:
            raise ValueError("too many triangles cross one split")
        words.append((a << 14) | len(always))
        words.extend(always)
        words.append(split)
        slot = len(words)
        words.extend((0, 0))
        lo_at = emit(low)
        hi_at = emit(high)
        for k, at in enumerate((lo_at, hi_at)):
            off = at - start
            if off > 0xFFFF:
                raise _TreeTooLarge("collision lookup tree too large for its 16-bit offsets")
            words[slot + k] = off
        return start

    emit(node(list(range(len(tris))), 0))
    return words


def build(verts, tris, name="room_collision"):
    """A complete 0x7010025 chunk from world-space vertices and triangles (index triples).

    Triangles should be wound counter-clockwise seen from the walkable side (the game's normal is
    (v1 - v0) x (v2 - v0)). Vertices are welded and degenerate triangles dropped first.
    """
    verts, tris = weld(verts, tris)
    if not tris:
        raise ValueError("no usable triangles")
    if len(verts) > 0xFFFF or len(tris) > 0xFFFF:
        raise ValueError(f"collision has {len(tris)} triangles and {len(verts)} points after joining shared "
                         "corners; the game's collision format allows at most 65535 of each. Give the detailed "
                         "parts names starting with nocol (drawn, no collision) and add a simple colonly part "
                         "(collision, not drawn) for Crash to walk on")
    nbs, normals = adjacency(verts, tris)
    bits = edge_bits(verts, tris, nbs, normals)
    lo, hi = bounds(verts)
    words = build_tree(verts, tris, lo, hi)

    tri_data = struct.pack("<I", len(tris)) + b"".join(
        struct.pack("<4H", t[0], t[1], t[2], b) for t, b in zip(tris, bits))
    vert_data = struct.pack("<I", len(verts)) + b"".join(struct.pack("<3f", *v) for v in verts)
    tree_data = struct.pack(f"<I{len(words)}H", len(words), *words)
    adj_data = struct.pack("<I", len(tris)) + b"".join(
        struct.pack("<3i3f3f", *nb, 1.9, 1.9, 1.9, *n) for nb, n in zip(nbs, normals))
    geo = p3d.Chunk(ID_GEOMETRY, struct.pack("<3I3f3f", 5, 0, 0, *lo, *hi), [
        p3d.Chunk(ID_TRIANGLES, tri_data),
        p3d.Chunk(ID_VERTICES, vert_data),
        p3d.Chunk(ID_TREE, tree_data),
        p3d.Chunk(ID_ADJACENCY, adj_data),
    ])
    return p3d.Chunk(ID_COLLISION, p3d.pack_pstr(name) + struct.pack("<I", 1), [
        p3d.Chunk(ID_SET, bytes(12), [geo])])


def rebuild(col):
    """Regenerate a collision chunk from its own triangles (a self-check of the builder)."""
    info = read(col)
    return build(info["verts"], [t[:3] for t in info["tris"]], p3d.read_pstr(col.data, 0)[0])


def merge(col, new_verts, new_tris):
    """A copy of a room's collision chunk with more triangles after its own (placed models in a story level).

    The original triangles keep their order, vertices, edge bits and neighbour data, so the optional surface
    materials (0x7016000) still point at the right triangles: its blocks list (triangle index, value) pairs and
    may leave triangles out, which then use the default surface - as the new ones do. Only the bounds and the
    lookup tree are rebuilt."""
    info = read(col)
    geo = geometry_of(col)
    parts = {c.id: c for c in geo.children}
    verts = [tuple(v) for v in info["verts"]]
    tris = [tuple(t[:3]) for t in info["tris"]]
    bits = [t[3] for t in info["tris"]]
    nv, nt = weld(new_verts, new_tris)
    if not nt:
        return col
    base = len(verts)
    add_tris = [(a + base, b + base, c + base) for a, b, c in nt]
    if len(verts) + len(nv) > 0xFFFF or len(tris) + len(add_tris) > 0xFFFF:
        raise ValueError(f"the room's collision would have {len(tris) + len(add_tris)} triangles and "
                         f"{len(verts) + len(nv)} points; the game allows at most 65535 of each (name detailed "
                         "parts nocol... to leave them out of the collision)")
    nbs, normals = adjacency(nv, nt)
    add_bits = edge_bits(nv, nt, nbs, normals)
    verts += nv
    tris += add_tris
    bits += add_bits
    lo, hi = bounds(verts)
    words = build_tree(verts, tris, lo, hi)
    n_old = len(info["tris"])
    old_adj = parts[ID_ADJACENCY].data[4:4 + 36 * n_old]
    add_adj = b"".join(struct.pack("<3i3f3f", *[x + n_old if x >= 0 else -1 for x in nb], 1.9, 1.9, 1.9, *n)
                       for nb, n in zip(nbs, normals))
    new_kids = []
    for c in geo.children:
        if c.id == ID_TRIANGLES:
            c = p3d.Chunk(c.id, struct.pack("<I", len(tris)) + b"".join(
                struct.pack("<4H", t[0], t[1], t[2], b) for t, b in zip(tris, bits)))
        elif c.id == ID_VERTICES:
            c = p3d.Chunk(c.id, struct.pack("<I", len(verts)) + b"".join(struct.pack("<3f", *v) for v in verts))
        elif c.id == ID_TREE:
            c = p3d.Chunk(c.id, struct.pack(f"<I{len(words)}H", len(words), *words))
        elif c.id == ID_ADJACENCY:
            c = p3d.Chunk(c.id, struct.pack("<I", len(tris)) + old_adj + add_adj)
        new_kids.append(c)
    new_geo = p3d.Chunk(ID_GEOMETRY, geo.data[:12] + struct.pack("<3f3f", *lo, *hi) + geo.data[36:], new_kids)
    new_set = p3d.Chunk(ID_SET, col.children[0].data, [new_geo] + col.children[0].children[1:])
    return p3d.Chunk(ID_COLLISION, col.data, [new_set] + col.children[1:])
