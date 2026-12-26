"""Effects (VFX) and state-prop visuals: copy an effect under new names so its textures can be changed without
touching the game's own effect.

A projectile's drawable_entity names a state-prop definition (chunk 0x802000a, same name) whose state entry
"Effect" (0x802000b) names an effect composite, e.g. cha_fx_battler_special_tornado2. The composite (0x123000) lists
parts (0x123001: skin/mesh 0x10000/0x10001, particle systems 0x1580c, billboards 0x17006) and has a skeleton
(0x23000) and animation (0x121000 "PTRN_<name>") of the same name. Parts use shaders (0x11000) - through prim
groups (0x10020) or emitters (0x15900) - whose TEX parameter names a texture (0x19000).

clone_effect() copies that whole closure with every name suffixed, so the copy can get its own textures.
"""
import copy
import re

from . import p3d

STATEPROP, SP_STATE, SP_EFFECT, SOUND_ENTRY = 0x802000A, 0x8020009, 0x802000B, 0x8020030
COMPOSITE, PART, SKELETON, ANIM = 0x123000, 0x123001, 0x23000, 0x121000
MESH, SKIN, PSYS, BILLBOARD, SHADER, SHADER_TEX, TEXTURE = 0x10000, 0x10001, 0x1580C, 0x17006, 0x11000, 0x11002, 0x19000
PALETTE = 0x19006


def chunk_name(c):
    """Name of a top-level chunk (most start with a pstr; some after a u32 version)."""
    for off in (0, 4):
        try:
            n, _ = p3d.read_pstr(c.data, off)
        except Exception:  # noqa: BLE001
            continue
        if n and re.fullmatch(r"[\x20-\x7e]+", n):
            return n
    return ""


def _strings(c, out):
    """Every printable pstr inside a chunk tree (u8 length + text + NUL padding), for reference discovery."""
    d = c.data
    for m in re.finditer(rb"[\x20-\x7e]{3,}", d):
        # the length byte sits right before the text - or is the run's first char when it is printable (32..126)
        for st in (m.start() - 1, m.start()):
            if st < 0:
                continue
            n = d[st]
            raw = d[st + 1:st + 1 + n]
            txt = raw.split(b"\x00", 1)[0]
            if len(raw) == n and len(txt) >= 3 and raw[len(txt):].strip(b"\x00") == b"" and \
                    re.fullmatch(rb"[\x20-\x7e]+", txt):
                out.add(txt.decode("latin-1"))
    for ch in c.children:
        _strings(ch, out)
    return out


def index(packages):
    """{(chunk id, name): (package key, chunk)} over several packages (first wins)."""
    out = {}
    for key, data in packages.items():
        for c in p3d.load(data).children:
            n = chunk_name(c)
            if n:
                out.setdefault((c.id, n), (key, c))
    return out


def effect_closure(idx, effect):
    """[(chunk id, name)] of everything an effect composite needs, in dependency order (textures first)."""
    need = []

    def add(cid, name):
        if (cid, name) in idx and (cid, name) not in need:
            need.append((cid, name))
            return idx[(cid, name)][1]
        return None
    comp = add(COMPOSITE, effect)
    if comp is None:
        raise KeyError(f"effect {effect} not found")
    add(SKELETON, effect)
    add(ANIM, "PTRN_" + effect)
    names = _strings(comp, set())
    names.update(p3d.read_pstr(p.data,8)[0] for p in comp.find_all(PART))
    for cid in (MESH, SKIN, PSYS, BILLBOARD):
        for n in names:
            c = add(cid, n)
            if c is not None:
                # Length bytes can themselves be printable. Read the actual
                # fields so adjacent strings never hide long shader names.
                shaders = _strings(c, set())
                for e in c.find_all(0x15900)+c.find_all(BILLBOARD):
                    _,offset = p3d.read_pstr(e.data,4)
                    shaders.add(p3d.read_pstr(e.data,offset)[0])
                shaders.update(p3d.read_pstr(p.data,4)[0] for p in c.find_all(0x10020))
                for s in shaders:
                    sh = add(SHADER, s)
                    if sh is not None:
                        for t in sh.children:
                            if t.id == SHADER_TEX and t.data[:4] == b"TEX\0":
                                add(TEXTURE, p3d.read_pstr(t.data, 4)[0])
    order = {TEXTURE: 0, SHADER: 1, MESH: 2, SKIN: 2, PSYS: 2, BILLBOARD: 2, SKELETON: 3, ANIM: 4, COMPOSITE: 5}
    return sorted(need, key=lambda k: order.get(k[0], 9))


def _rename(c, mapping):
    """Replace pstr-encoded names (padded like p3d.pack_pstr, or unpadded) in a chunk tree. Exact matches only."""
    data = c.data
    for old, new in mapping.items():
        for enc_old in {p3d.pack_pstr(old), bytes([len(old)]) + old.encode("latin-1")}:
            data = data.replace(enc_old, p3d.pack_pstr(new))
    c.data = data
    for ch in c.children:
        _rename(ch, mapping)


def _pad_rename(c, old, new):
    """Rename the chunk's own leading name with p3d's padded pstr (keeps the following fields aligned)."""
    for off in (0, 4):
        try:
            n, end = p3d.read_pstr(c.data, off)
        except Exception:  # noqa: BLE001
            continue
        if n == old:
            c.data = c.data[:off] + p3d.pack_pstr(new) + c.data[end:]
            return True
    return False


def clone_effect(idx, effect, suffix, new_textures=None, share=()):
    """Copies of an effect's chunks with every name + suffix. new_textures: {old texture name: texture chunk named
    old+suffix} to use instead of copies of the originals. Returns (new effect name, [chunks], {old: new names})."""
    need = [(cid, name) for cid, name in effect_closure(idx, effect) if cid not in share]
    mapping = {}
    for cid, name in need:
        if cid == ANIM:
            mapping[name] = "PTRN_" + effect + suffix
        elif cid == TEXTURE:
            stem, dot, ext = name.rpartition(".")
            mapping[name] = f"{stem}{suffix}.{ext}" if dot else name + suffix
        else:
            mapping[name] = name + suffix
    # part names inside the composite that don't exist as chunks (rare) keep their names
    out = []
    for cid, name in need:
        if cid == TEXTURE and new_textures and name in new_textures:
            out.append(new_textures[name])
            continue
        c = copy.deepcopy(idx[(cid, name)][1])
        _pad_rename(c, name, mapping[name])
        _rename(c, {k: v for k, v in mapping.items() if k != name})
        out.append(c)
    return mapping[effect], out, mapping


def textures_of_effect(idx, effect):
    """[texture names] an effect uses."""
    return [n for cid, n in effect_closure(idx, effect) if cid == TEXTURE]


def stateprop_effects(idx, drawable):
    """Effect names a state-prop definition attaches (its "Effect" entries)."""
    hit = idx.get((STATEPROP, drawable))
    if hit is None:
        return []
    out = []

    def walk(c):
        for ch in c.children:
            if ch.id == SP_EFFECT:
                for s in sorted(_strings(ch, set())):
                    if (COMPOSITE, s) in idx:
                        out.append(s)
            walk(ch)
    walk(hit[1])
    return list(dict.fromkeys(out))


def clone_stateprop(idx, drawable, new_drawable, effect_map):
    """Copy a state-prop definition under a new name, its Effect entries renamed per effect_map {old: new}."""
    c = copy.deepcopy(idx[(STATEPROP, drawable)][1])
    # only the definition's own names (its header holds the name twice) and its Effect entries change. Sound entries
    # (0x8020030: zscripts/props.p3d + sound object named after the drawable) must keep the original name: a renamed
    # sound object doesn't exist and the game crashes loading the level (verified 2026-10-08).
    c.data = c.data.replace(p3d.pack_pstr(drawable), p3d.pack_pstr(new_drawable))

    def walk(ch):
        for x in ch.children:
            if x.id == SP_EFFECT:
                _rename(x, effect_map)
            elif x.id != SOUND_ENTRY:
                walk(x)
    walk(c)
    return c


def projectile_visual(idx, drawable, suffix, new_textures, colour=None, size=1.):
    """Copy of a projectile's visual: state-prop definition + its effects, with textures replaced.
    new_textures: {original texture name: callable(new name) -> texture chunk}. Returns (new drawable, front chunks
    (textures, shaders), back chunks (everything else))."""
    effects = stateprop_effects(idx, drawable)
    effect_map, front, back = {}, [], []
    seen = set()
    for e in effects:
        mapping = {}
        for cid, name in effect_closure(idx, e):
            if cid == TEXTURE:
                stem, dot, ext = name.rpartition(".")
                mapping[name] = f"{stem}{suffix}.{ext}" if dot else name + suffix
        made = {old: fn(mapping[old]) for old, fn in new_textures.items() if old in mapping}
        new_e, chunks, _m = clone_effect(idx, e, suffix, made)
        effect_map[e] = new_e
        for c in chunks:
            key = (c.id, chunk_name(c))
            if key in seen:
                continue
            seen.add(key)
            (front if c.id in (TEXTURE, SHADER) else back).append(c)
    if colour:
        tint_effect(back, colour)
    if size != 1:
        scale_effect(back, size)
    new_drawable = drawable + suffix
    # the game finds the prop's skeleton, composite, collision (0x8020020) and 0x5000000 data by the drawable's
    # name: a renamed state-prop definition without them crashes the level load (verified 2026-10-08)
    meshes = {}
    if size != 1:
        # the prop's own mesh parts (Parafox's feather): scaled copies under new names
        comp = idx.get((COMPOSITE, drawable))
        for part in (comp[1].find_all(PART) if comp else []):
            name = p3d.read_pstr(part.data, 8)[0]
            hit = idx.get((MESH, name))
            if hit is not None:
                m = copy.deepcopy(hit[1])
                meshes[name] = name + suffix
                _pad_rename(m, name, meshes[name])
                scale_chunk(m, size)
                back.append(m)
    for cid in (SKELETON, COMPOSITE, 0x8020020, 0x5000000):
        hit = idx.get((cid, drawable))
        if hit is not None:
            c = copy.deepcopy(hit[1])
            c.data = c.data.replace(p3d.pack_pstr(drawable), p3d.pack_pstr(new_drawable))
            if cid == COMPOSITE and meshes:
                _rename(c, meshes)
            if size != 1 and cid in (SKELETON, 0x5000000):
                scale_chunk(c, size)
            back.append(c)
    back.append(clone_stateprop(idx, drawable, new_drawable, effect_map))
    return new_drawable, front, back


def add_chunks(package_bytes, front, back, before_composites=False):
    """Add chunks: front ones (textures, shaders) first, back ones at the end - or, with before_composites, right
    before the package's first composite (character model packages end with composites, a Scene 0x120100 and a
    0x5000000 chunk; chunks appended after those crash the level load, verified 2026-11-26)."""
    root = p3d.load(package_bytes)
    have = {(c.id, chunk_name(c)) for c in root.children}
    front = [c for c in front if (c.id, chunk_name(c)) not in have]
    back = [c for c in back if (c.id, chunk_name(c)) not in have]
    kids = root.children
    at = len(kids)
    if before_composites:
        at = next((i for i, c in enumerate(kids) if c.id in (COMPOSITE, 0x120100, 0x5000000)), len(kids))
    if before_composites:
        root.children = kids[:at] + front + back + kids[at:]
    else:
        root.children = front + kids + back
    return p3d.dump(root)


# -- effect colours -------------------------------------------------------------------------------
# Effects tint their textures with colours stored in the effect itself (verified 2026-10-08: a yellow texture under
# Eelectric's blue particle colours showed green):
#   particle "colour over life" 0x121109 'COOL': u32 count, count x u16 key times, count x u32 colour (0xAARRGGBB LE)
#   billboard 0x17005: 4-char axis tag (e.g. 'LXAX') followed by its u32 colour
COLOUR_KEYS = 0x121109
BILLBOARD_QUAD = 0x17005


def _tint_u32(raw, rgb):
    b, g, r, a = raw
    lum = max(r, g, b)
    m = max(rgb) or 1
    return bytes((min(255, rgb[2] * lum // m), min(255, rgb[1] * lum // m), min(255, rgb[0] * lum // m), a))


def tint_chunk(c, rgb):
    """Recolour the colour keys / billboard colours inside a chunk tree (hue from rgb, brightness/alpha kept)."""
    import struct as _s
    d = bytearray(c.data)
    if c.id == COLOUR_KEYS:
        i = bytes(d).find(b"COOL")
        if i >= 0:
            n = _s.unpack_from("<I", d, i + 4)[0]
            o = i + 8 + 2 * n
            if 0 < n < 64 and o + 4 * n <= len(d):
                for k in range(n):
                    d[o + 4 * k:o + 4 * k + 4] = _tint_u32(d[o + 4 * k:o + 4 * k + 4], rgb)
    elif c.id == BILLBOARD_QUAD:
        m = re.search(rb"[A-Z]{2}AX", bytes(d))
        if m and m.end() + 4 <= len(d):
            o = m.end()
            d[o:o + 4] = _tint_u32(d[o:o + 4], rgb)
    c.data = bytes(d)
    for ch in c.children:
        tint_chunk(ch, rgb)


def tint_effect(chunks, rgb):
    for c in chunks:
        if c.id in (PSYS, BILLBOARD):
            tint_chunk(c, rgb)


FLOAT_KEYS, VECTOR_KEYS, JOINT = 0x121100, 0x121104, 0x23001
MESH_POSITIONS, BOX, SPHERE = 0x10005, 0x10003, 0x10004
VOLUME_SPHERE = 0x5000003   # collision sphere: centre + radius
# Particle channels scaled with an effect's size (docs/RESEARCH.md §40): particle size and its variance, emission
# speed and its variance, particle gravity. Over-life channels (SZOL ...) are relative and stay.
SIZE_PARAMS = (b"SIZ\0", b"SIZV", b"SPD\0", b"SPDV", b"GRA\0")


def _scale_floats(d, at, count, s, stride=1):
    import struct as _s
    for k in range(count * stride):
        o = at + 4 * k
        if o + 4 <= len(d):
            _s.pack_into("<f", d, o, _s.unpack_from("<f", d, o)[0] * s)


def scale_chunk(c, s):
    """Scale a chunk tree's sizes by s: particle size / speed / gravity keys, emitter translation keys, billboard
    quad width and height, skeleton joint offsets, mesh positions and bounds, collision spheres / ellipsoids."""
    import struct as _s
    d = bytearray(c.data)
    if c.id in (FLOAT_KEYS, VECTOR_KEYS) and len(d) >= 12:
        tag, n = bytes(d[4:8]), _s.unpack_from("<I", d, 8)[0]
        if 0 < n < 4096:
            values = 12 + 2 * n
            if c.id == FLOAT_KEYS and tag in SIZE_PARAMS:
                _scale_floats(d, values, n, s)
            elif c.id == VECTOR_KEYS and tag == b"TRA\0":
                _scale_floats(d, values, n, s, 3)
    elif c.id == BILLBOARD_QUAD:
        m = re.search(rb"[A-Z]{2}AX|[A-Z]AX\0", bytes(d))
        if m and m.end() + 12 <= len(d):
            _scale_floats(d, m.end() + 4, 2, s)
    elif c.id == MESH_POSITIONS and len(d) >= 4:
        _scale_floats(d, 4, _s.unpack_from("<I", d, 0)[0], s, 3)
    elif c.id in (BOX, SPHERE):
        _scale_floats(d, 0, 6 if c.id == BOX else 4, s)
    elif c.id == VOLUME_SPHERE:
        # the hit sphere: centre + radius (verified in game: a x3 shot hits 0.8 farther out). The "attackable" sphere
        # (radius 2) and the physics ellipsoid stay, as a precaution: scaled, they'd reach nearby titans / the ground.
        if not any(b"attackable" in ch.data for ch in c.children):
            _scale_floats(d, 0, 4, s)
    elif c.id == JOINT:
        _n, o = p3d.read_pstr(bytes(d), 0)
        o += 4                                 # parent index
        if o + 64 <= len(d):
            _scale_floats(d, o + 48, 3, s)     # the rest matrix's translation row
    c.data = bytes(d)
    for ch in c.children:
        scale_chunk(ch, s)


def scale_effect(chunks, s):
    for c in chunks:
        if c.id in (PSYS, BILLBOARD, SKELETON):
            scale_chunk(c, s)


def effect_copy(idx, effect, suffix, new_textures=None, colour=None, share=()):
    """A standalone copy of one effect (e.g. a projectile's hit effect) under effect+suffix, with replaced textures
    and/or recoloured particle colours. new_textures: {original texture name: callable(new name) -> chunk}.
    share: chunk ids not copied - the copy uses the original's (BILLBOARD: a copied billboard crashes the game,
    verified 2026-11-26; the original package must then be loaded too).
    Returns (new effect name, front chunks (textures, shaders), back chunks)."""
    mapping = {}
    for cid, name in effect_closure(idx, effect):
        if cid == TEXTURE:
            stem, dot, ext = name.rpartition(".")
            mapping[name] = f"{stem}{suffix}.{ext}" if dot else name + suffix
    made = {old: fn(mapping[old]) for old, fn in (new_textures or {}).items() if old in mapping}
    new_e, chunks, _m = clone_effect(idx, effect, suffix, made, share)
    front = [c for c in chunks if c.id in (TEXTURE, SHADER)]
    back = [c for c in chunks if c.id not in (TEXTURE, SHADER)]
    if colour:
        tint_effect(back, colour)
    return new_e, front, back
