"""Custom titans: copies of a character template with their own stats and skins.

The game loads character templates from script/SpawnableTemplateActor.blua. Each template is registered in the
main chunk as
    TemplateActorFunctions['Characters:Battler'] = <outer closure>         (upvalue: the template name)
    Managers.Sound:SetTemplateSoundType('Characters:Battler', 'obj:Battler')
The outer closure creates the actor with newActor(Battler, ..., setupFn, templateName); setupFn calls
SetBehaviourDataBattler(actor, v1, v2, ...) with ~120 constant arguments - the species' stats.

A copy = the same 12-instruction registration block under a new name, pointing at a deep copy of the outer
closure whose setup call has its own constants. Everything else (model, animations, fight tree, sound bank,
dialogue name) stays the source's.
"""
import copy
import struct

from . import level as levelmod
from . import luabc as L
from . import luaedit
from .recorder import Stub, Event

OP = L.OP
SCRIPT = "script/SpawnableTemplateActor.blua"
TABLE = "TemplateActorFunctions"


def _decode(ins):
    return L.decode(ins)


def find_block(main, template):
    """pc of 'LOADK r0, template' starting the template's registration block, and the outer proto index."""
    code = main.code
    for pc in range(len(code) - 2):
        op, a, b, c, bx, _ = _decode(code[pc])
        if op == OP["LOADK"] and a == 0 and main.consts[bx] == template:
            o1 = _decode(code[pc + 1])
            o2 = _decode(code[pc + 2])
            if o1[0] == OP["GETGLOBAL"] and main.consts[o1[4]] == TABLE and o2[0] == OP["CLOSURE"]:
                return pc, o2[4]
    raise KeyError(f"{template} is not defined in {SCRIPT}")


def block_end(main, start):
    """Index after the registration block (the CLOSE that ends it)."""
    for pc in range(start, min(len(main.code), start + 40)):
        if _decode(main.code[pc])[0] == OP["CLOSE"]:
            return pc + 1
    raise ValueError("template registration block has no CLOSE")


def templates(main):
    out = []
    for pc in range(len(main.code) - 2):
        op, a, b, c, bx, _ = _decode(main.code[pc])
        if op == OP["LOADK"] and a == 0 and isinstance(main.consts[bx], str):
            o1 = _decode(main.code[pc + 1])
            if o1[0] == OP["GETGLOBAL"] and main.consts[o1[4]] == TABLE:
                out.append(main.consts[bx])
    return out


def setup_proto(outer):
    """The setup function (child of the outer closure) and the pc range of its SetBehaviourData call args."""
    if not outer.protos:
        raise ValueError("template has no setup function")
    child = outer.protos[0]
    return child


def arg_slots(child):
    """[(pc, kind, value)] for every constant argument the setup function passes:
    kind: 'number' | 'string' (LOADK), 'bool' (LOADBOOL), 'enum' (GETGLOBAL of an E*_ value)."""
    out = []
    for pc, ins in enumerate(child.code):
        op, a, b, c, bx, _ = _decode(ins)
        if op == OP["LOADK"]:
            v = child.consts[bx]
            out.append((pc, "number" if isinstance(v, float) else "string", v))
        elif op == OP["LOADBOOL"]:
            out.append((pc, "bool", bool(b)))
        elif op == OP["GETGLOBAL"]:
            name = child.consts[bx]
            if isinstance(name, str) and name[:1] == "E" and "_" in name:
                out.append((pc, "enum", name))
    return out


def set_slot(child, pc, kind, value):
    if kind in ("number", "string"):
        luaedit.retarget_const(child, pc, float(value) if kind == "number" else str(value))
    elif kind == "bool":
        op, a, b, c, bx, _ = _decode(child.code[pc])
        child.code[pc] = L.abc(OP["LOADBOOL"], a, int(bool(value)), c)
    elif kind == "enum":
        op, a, b, c, bx, _ = _decode(child.code[pc])
        child.code[pc] = L.abx(OP["GETGLOBAL"], a, luaedit.const(child, str(value)))


def _record_fields(script_bytes, template):
    """Run the template's function in the recorder: {behaviour: {field: value}}."""
    _proto, rec = levelmod.record(script_bytes)
    t = rec.vm.G.hash.get(TABLE)
    fn = getattr(t, "fields", {}).get(template) if t is not None else None
    if fn is None:
        raise KeyError(template)
    holder = Event("TEMPLATE", [], [], 0, 0)
    actor = Stub(rec, "actor", holder)
    rec.owner_of[id(actor)] = holder
    rec.context = holder
    start = len(rec.events)
    rec.vm.call(fn, [actor])
    beh = {}
    for e in rec.events[start:]:
        if e.path.endswith(":GetBehaviourByName") and e.args:
            beh.setdefault(e.args[0], {}).update({k: levelmod._val_json(v) for _p, k, v, _o in e.writes})
    return beh


def _flat(beh):
    return {(b, f): v for b, fs in beh.items() for f, v in fs.items()}


def field_map(script_bytes, template):
    """[{behaviour, field, kind, value, pc}] - which setup-call argument sets which behaviour field.
    Found by running the game's script with marked values (numbers/strings/enums in one pass, booleans in
    log2(n) passes that each flip a different subset)."""
    main = L.load(script_bytes)
    _pc, idx = find_block(main, template)
    child = setup_proto(main.protos[idx])
    slots = arg_slots(child)
    base = _flat(_record_fields(script_bytes, template))

    # pass 1: unique marker per number / string / enum slot
    probe_main = copy.deepcopy(main)
    pch = setup_proto(probe_main.protos[idx])
    marks = {}
    for i, (pc, kind, v) in enumerate(slots):
        if kind == "number":
            m = float(1000003 + i * 7)
            set_slot(pch, pc, kind, m)
            marks[("n", float(struct.unpack("<f", struct.pack("<f", m))[0]))] = i
        elif kind == "string":
            m = f"__probe_{i}"
            set_slot(pch, pc, kind, m)
            marks[("s", m)] = i
        elif kind == "enum":
            m = f"E__probe_{i}"
            set_slot(pch, pc, kind, m)
            marks[("e", m)] = i
    probed = _flat(_record_fields(L.dump(probe_main), template))
    owner = {}
    for key, v in probed.items():
        if isinstance(v, float) and ("n", v) in marks:
            owner[key] = marks[("n", v)]
        elif isinstance(v, str) and ("s", v) in marks:
            owner[key] = marks[("s", v)]
        elif isinstance(v, dict) and ("e", v.get("enum") or v.get("global") or "") in marks:
            owner[key] = marks[("e", v.get("enum") or v.get("global"))]
        elif isinstance(v, dict):
            for mk in (str(x) for x in v.values()):
                if ("e", mk) in marks:
                    owner[key] = marks[("e", mk)]
    # boolean passes
    bools = [i for i, s in enumerate(slots) if s[1] == "bool"]
    bit_hits = {}
    nbits = max(1, (len(bools) - 1).bit_length()) if bools else 0
    for bit in range(nbits):
        pm = copy.deepcopy(main)
        pc2 = setup_proto(pm.protos[idx])
        for j, i in enumerate(bools):
            if (j + 1) >> bit & 1:
                pc_, kind, v = slots[i]
                set_slot(pc2, pc_, kind, not v)
        got = _flat(_record_fields(L.dump(pm), template))
        for key, v in got.items():
            if isinstance(v, bool) and isinstance(base.get(key), bool) and v != base[key]:
                bit_hits[key] = bit_hits.get(key, 0) | (1 << bit)
    for key, code in bit_hits.items():
        j = code - 1
        if 0 <= j < len(bools):
            owner[key] = bools[j]
    out = []
    for (b, f), i in sorted(owner.items(), key=lambda t: t[1]):
        pc, kind, v = slots[i]
        out.append({"behaviour": b, "field": f, "kind": kind, "value": base.get((b, f), v), "pc": pc})
    return out


def tag_actor(outer, fields):
    """After the outer template function's newActor(...) call, register what it returned in a global Lua table:
    CottTag(result1, result2, maxHP, numProjectiles) (fighttree.HELPERS). Fight-tree helpers look up self and
    self.m_Actor there. (Fields written onto the returned object weren't visible on the fight tree's self, and
    reading a behaviour's template field crashes the game - both verified 2026-10-08.)"""
    if not fields:
        return
    for pc, ins in enumerate(outer.code):
        op, a, b, c, bx, _ = _decode(ins)
        if op == OP["GETGLOBAL"] and outer.consts[bx] == "newActor":
            call = next(i for i in range(pc + 1, len(outer.code)) if _decode(outer.code[i])[0] == OP["CALL"])
            _op, ra, _b, nres, _bx, _ = _decode(outer.code[call])
            nret = max(1, nres - 1)
            base = ra + nret
            code = [L.abx(OP["GETGLOBAL"], base, luaedit.const(outer, "CottTag"))]
            for i in range(2):
                code.append(L.abc(OP["MOVE"], base + 1 + i, ra + min(i, nret - 1), 0))
            for i, k in enumerate(("m_CottMaxHP", "m_CottNumProj")):
                v = fields.get(k)
                if v is None:
                    code.append(L.abc(OP["LOADNIL"], base + 3 + i, base + 3 + i, 0))
                else:
                    code.append(L.abx(OP["LOADK"], base + 3 + i, luaedit.const(outer, float(v))))
            code.append(L.abc(OP["CALL"], base, 5, 1))
            outer.maxstacksize = max(outer.maxstacksize, base + 6)
            luaedit.insert(outer, call + 1, code)
            return
    raise ValueError("newActor call not found in template function")


def spawn_class(outer, name):
    """Spawn another actor class: newActor(<class>, ...) in the outer template function."""
    for pc, ins in enumerate(outer.code):
        op, a, _b, _c, bx, _ = _decode(ins)
        if op == OP["GETGLOBAL"] and outer.consts[bx] == "newActor":
            op, a, _b, _c, bx, _ = _decode(outer.code[pc + 1])
            if op != OP["GETGLOBAL"]:
                break
            old = outer.consts[bx]
            outer.code[pc + 1] = L.abx(OP["GETGLOBAL"], a, luaedit.const(outer, name))
            return old
    raise ValueError("newActor call not found in template function")


def clone(script_bytes, source, new_name, changes, actor_fields=None, sound=None, classes=None):
    """Add template new_name = copy of source with changes {setup pc: (kind, value)} and plain fields stored on
    every actor it creates (actor_fields). classes: {actor class: the class to spawn instead}. Returns new bytes."""
    main = L.load(script_bytes)
    if new_name in templates(main):
        raise ValueError(f"{new_name} already exists")
    start, idx = find_block(main, source)
    end = block_end(main, start)
    outer = copy.deepcopy(main.protos[idx])
    child = setup_proto(outer)
    for pc, (kind, value) in changes.items():
        set_slot(child, int(pc), kind, value)
    if classes:
        old = spawn_class(outer, "Strong")
        spawn_class(outer, classes[old])
    tag_actor(outer, actor_fields)
    main.protos.append(outer)
    new_idx = len(main.protos) - 1
    block = []
    for ins in main.code[start:end]:
        op, a, b, c, bx, _ = _decode(ins)
        if op == OP["LOADK"] and main.consts[bx] == source:
            ins = L.abx(OP["LOADK"], a, luaedit.const(main, new_name))
        elif op == OP["LOADK"] and sound and str(main.consts[bx]).startswith("obj:"):
            ins = L.abx(OP["LOADK"], a, luaedit.const(main, sound))
        elif op == OP["CLOSURE"] and bx == idx:
            ins = L.abx(OP["CLOSURE"], a, new_idx)
        block.append(ins)
    luaedit.insert(main, luaedit.end_of_main(main), block)
    return L.dump(main)


# -- skins ----------------------------------------------------------------------------------------
TEXTURE, IMAGE, IMAGEDATA = 0x19000, 0x19001, 0x19002
P3D_VERSION = 14000


def texture_chunk(name, mips):
    """Pure3D texture with PNG images, like the game's own PNG-backed textures.
    mips: [(width, height, png_bytes, has_alpha)] largest first (mip images are named <stem>_<n>.png)."""
    from . import p3d
    w, h, _png, alpha = mips[0]
    bpp = 32 if alpha else 24
    tex = p3d.Chunk(TEXTURE, p3d.pack_pstr(name) + struct.pack("<9I", P3D_VERSION, w, h, bpp, 8 if alpha else 0,
                                                                  len(mips), 0, 0, 0))
    stem = name.rsplit(".", 1)[0]
    for i, (mw, mh, png, _a) in enumerate(mips):
        iname = name if i == 0 else f"{stem}_{i}.png"
        img = p3d.Chunk(IMAGE, p3d.pack_pstr(iname) + struct.pack("<7I", P3D_VERSION, mw, mh, bpp, 0,
                                                                  1 if alpha else 0, 1))
        img.children.append(p3d.Chunk(IMAGEDATA, struct.pack("<I", len(png)) + png))
        tex.children.append(img)
    return tex


def add_textures(package_bytes, chunks):
    """Append texture chunks to a package (replacing ones with the same name)."""
    from . import p3d
    root = p3d.load(package_bytes)
    names = {p3d.read_pstr(c.data, 0)[0] for c in chunks}
    root.children = [c for c in root.children
                     if not (c.id == TEXTURE and p3d.read_pstr(c.data, 0)[0] in names)] + list(chunks)
    return p3d.dump(root)


# -- palette skins ---------------------------------------------------------------------------------
# A titan's skin texture is an 8-bit colour-mapped image. Its "skins" (RenderBehaviour normal_skin_N /
# jacked_skin_N) are *palettes*: chunk 0x19006 {pstr name} with child 0x19007 = 256 BGRA entries. The game
# changes skin by swapping the palette; the jacked palette lights up the tattoo markings.
PALETTE, PALETTE_DATA = 0x19006, 0x19007


def palettes(package_bytes):
    """{name: bytes(1024 BGRA)} of every skin palette in a package."""
    from . import p3d
    out = {}
    for c in p3d.load(package_bytes).children:
        if c.id == PALETTE and c.children:
            out[p3d.read_pstr(c.data, 0)[0]] = bytes(c.children[0].data)
    return out


def indexed_textures(package_bytes):
    """{name: (w, h, indices bytes (top row first), palette BGRA bytes)} for 8-bit colour-mapped textures."""
    from . import p3d
    out = {}
    for c in p3d.load(package_bytes).children:
        if c.id != TEXTURE:
            continue
        name = p3d.read_pstr(c.data, 0)[0]
        for img in c.children:
            if img.id != IMAGE or not img.children:
                continue
            raw = img.children[0].data
            ln = struct.unpack_from("<I", raw, 0)[0]
            t = raw[4:4 + ln]
            if len(t) < 18 or t[1] != 1 or t[2] != 1 or t[16] != 8:
                continue
            idlen = t[0]
            first, count, bits = struct.unpack_from("<HHB", t, 3)
            w, h, _bpp, desc = struct.unpack_from("<HHBB", t, 12)
            pal_off = 18 + idlen
            esz = bits // 8
            pal = bytearray(1024)
            for i in range(min(count, 256)):
                e = t[pal_off + i * esz: pal_off + (i + 1) * esz]
                bgra = bytes(e[:3]) + (bytes(e[3:4]) if esz == 4 else b"\xff")
                pal[(first + i) * 4:(first + i) * 4 + 4] = bgra
            px = t[pal_off + count * esz: pal_off + count * esz + w * h]
            if not desc & 0x20:                       # bottom-up rows -> top row first
                px = b"".join(px[(h - 1 - y) * w:(h - y) * w] for y in range(h))
            if name not in out or w * h > out[name][0] * out[name][1]:
                out[name] = (w, h, bytes(px), bytes(pal))
    return out


def render(indices, palette_bgra):
    """RGBA bytes of an indexed image under a palette."""
    lut = [bytes((palette_bgra[i * 4 + 2], palette_bgra[i * 4 + 1], palette_bgra[i * 4], palette_bgra[i * 4 + 3]))
           for i in range(256)]
    return b"".join(lut[i] for i in indices)


def palette_from_image(indices, rgba, base_palette):
    """New palette: for every index, the average colour the edited image has where that index is used.
    Indices the image doesn't use keep their old colour."""
    sums = [[0, 0, 0, 0, 0] for _ in range(256)]
    for n, i in enumerate(indices):
        s = sums[i]
        s[0] += rgba[n * 4]
        s[1] += rgba[n * 4 + 1]
        s[2] += rgba[n * 4 + 2]
        s[3] += rgba[n * 4 + 3]
        s[4] += 1
    out = bytearray(base_palette)
    for i, (r, g, b, a, k) in enumerate(sums):
        if k:
            out[i * 4:i * 4 + 4] = bytes((round(b / k), round(g / k), round(r / k), base_palette[i * 4 + 3]))
    return bytes(out)


def palette_chunk(name, palette_bgra):
    from . import p3d
    return p3d.Chunk(PALETTE, p3d.pack_pstr(name), [p3d.Chunk(PALETTE_DATA, bytes(palette_bgra))])


def add_palettes(package_bytes, chunks):
    from . import p3d
    root = p3d.load(package_bytes)
    names = {p3d.read_pstr(c.data, 0)[0] for c in chunks}
    # palettes come first in the game's packages (before the textures and models that use them)
    root.children = list(chunks) + [c for c in root.children
                                    if not (c.id == PALETTE and p3d.read_pstr(c.data, 0)[0] in names)]
    return p3d.dump(root)


def skin_texture(package_bytes, skins):
    """(name, (w, h, indices, palette)) of the indexed texture the skin palettes apply to: the one named like a
    skin slot if present, else the largest indexed texture."""
    tex = indexed_textures(package_bytes)
    for s in skins:
        for name in tex:
            if s and name.lower() == s.lower():
                return name, tex[name]
    if not tex:
        return None, None
    name = max(tex, key=lambda n: tex[n][0] * tex[n][1])
    return name, tex[name]


# -- model copies (full repaint) ---------------------------------------------------------------------
# drawable_entity names a composite drawable (0x123000 {u32 0, pstr name, pstr skeleton, u32 n}) whose
# 0x123001 children {u32 0, u32 0, pstr part, u32 type, u32 i} name meshes/skins; their primitive groups
# (0x10020 {u32 0, pstr shader, ...}) name shaders (0x11000), whose TEX parameter (0x11002 'TEX\0' pstr) names
# the texture. A copy shares skeleton + animations and renames drawable, mesh and shader so its own texture
# can be used without touching the source titan.
COMPOSITE, COMPOSITE_PART, MESH, SKIN, PRIMGROUP, SHADER, SHADER_TEX = \
    0x123000, 0x123001, 0x10000, 0x10001, 0x10020, 0x11000, 0x11002


def _name(c, off=0):
    from . import p3d
    return p3d.read_pstr(c.data, off)[0]


def _set_name(data, off, new):
    from . import p3d
    _old, end = p3d.read_pstr(data, off)
    return data[:off] + p3d.pack_pstr(new) + data[end:]


def model_textures(package_bytes, drawable):
    """[(shader name, texture name)] used by the meshes/skins of a drawable (what a repaint can replace)."""
    from . import p3d
    root = p3d.load(package_bytes)
    comp = next((c for c in root.children if c.id == COMPOSITE and _name(c, 4) == drawable), None)
    if comp is None:
        return []
    parts = {_name(ch, 8) for ch in comp.children if ch.id == COMPOSITE_PART}
    shaders = {_name(c): c for c in root.children if c.id == SHADER}
    out = []
    for c in root.children:
        if c.id in (MESH, SKIN) and _name(c) in parts:
            for pg in c.children:
                if pg.id == PRIMGROUP:
                    s = _name(pg, 4)
                    sh = shaders.get(s)
                    tex = next((_name(t, 4) for t in sh.children if t.id == SHADER_TEX and t.data[:4] == b"TEX\0"),
                               None) if sh else None
                    if (s, tex) not in out:
                        out.append((s, tex))
    return out


def copy_model(package_bytes, drawable, new_drawable, new_textures):
    """Add a renamed copy of a drawable whose shaders use new textures.
    new_textures: {old texture name: texture chunk (named as the new texture)}. Returns new package bytes."""
    from . import p3d
    root = p3d.load(package_bytes)
    comp = next((c for c in root.children if c.id == COMPOSITE and _name(c, 4) == drawable), None)
    if comp is None:
        raise KeyError(f"drawable {drawable} not in package")
    suffix = new_drawable
    shaders = {_name(c): c for c in root.children if c.id == SHADER}
    new_shader = {}                                   # old shader -> new shader name
    for s, c in shaders.items():
        tex = next((t for t in c.children if t.id == SHADER_TEX and t.data[:4] == b"TEX\0"), None)
        if tex is not None and _name(tex, 4) in new_textures:
            new_shader[s] = f"{s}_{suffix}"
    added = []
    for s, ns in new_shader.items():
        c = copy.deepcopy(shaders[s])
        c.data = p3d.pack_pstr(ns) + c.data[len(p3d.pack_pstr(s)):] if c.data.startswith(p3d.pack_pstr(s)) \
            else _set_name(c.data, 0, ns)
        for t in c.children:
            if t.id == SHADER_TEX and t.data[:4] == b"TEX\0":
                old = _name(t, 4)
                newtex = _name(new_textures[old])
                t.data = t.data[:4] + p3d.pack_pstr(newtex) + t.data[p3d.read_pstr(t.data, 4)[1]:]
        added.append(c)
    new_comp = copy.deepcopy(comp)
    nd = new_comp.data
    nd = _set_name(nd, 4, new_drawable)
    new_comp.data = nd
    parts = {}
    for ch in new_comp.children:
        if ch.id == COMPOSITE_PART:
            part = _name(ch, 8)
            parts[part] = f"{part}_{suffix}"
            ch.data = _set_name(ch.data, 8, parts[part])
    for c in root.children:
        if c.id in (MESH, SKIN) and _name(c) in parts:
            m = copy.deepcopy(c)
            m.data = _set_name(m.data, 0, parts[_name(c)])
            for pg in m.children:
                if pg.id == PRIMGROUP and _name(pg, 4) in new_shader:
                    pg.data = _set_name(pg.data, 4, new_shader[_name(pg, 4)])
            added.append(m)
    added.append(new_comp)
    existing_tex = {_name(c) for c in root.children if c.id == TEXTURE}
    tex_chunks = [t for t in new_textures.values() if _name(t) not in existing_tex]
    # textures and shaders first (the loader resolves references by name in file order), then the model
    first_mesh = next(i for i, c in enumerate(root.children) if c.id in (MESH, SKIN, COMPOSITE))
    root.children[first_mesh:first_mesh] = tex_chunks + [c for c in added if c.id == SHADER]
    root.children += [c for c in added if c.id != SHADER]
    return p3d.dump(root)


# -- editable skins with tattoos (verified in game on Spike, 2026-10-07) ------------------------------
# Titans whose model draws its 256-colour skin texture directly (Spike, Grizzly, Scorporilla, ...; not Battler,
# Sludge, Koala, Chiratta) change look by palette: on jack the game applies the jacked palette. Tattoo pixels
# use colour slots whose normal colour matches the body and whose jacked colour glows. A custom skin is rebuilt
# from three images: body (normal look), tattoo mask (shape) and tattoo glow (colours while jacked).
TATTOO_SLOTS = 64
TATTOO_LUMA = 30.0


def _luma(p, i):
    return 0.299 * p[i * 4 + 2] + 0.587 * p[i * 4 + 1] + 0.114 * p[i * 4]


def skin_texture_name(package_bytes, skin_names):
    """The indexed texture the skin palettes are applied to: the one named like a skin palette (in the game's
    data the base texture shares its name with variant 1's normal palette, e.g. spike_normal.bmp,
    battler_normal.tga). None if the titan has no palette skin (Sludge, Koala, Chiratta)."""
    tex = indexed_textures(package_bytes)
    want = {(n or "").lower() for n in skin_names if n}
    return next((n for n in tex if n.lower() in want), None)


def skin_variants(package_bytes, fields):
    """[{n, normal, jacked, tattoos}] for the skin variants a template defines (normal_skin_N / jacked_skin_N),
    keeping only variants whose normal palette exists. tattoos = number of colour slots the jacked palette changes
    (Battler: variant 1 has no jacked palette, B is the purple one with glowing tattoos, C darkens instead)."""
    pals = palettes(package_bytes)
    key = {n.lower(): n for n in pals}
    out = []
    for n in range(1, 5):
        nn = fields.get(f"normal_skin_{n}_texture") or ""
        jn = fields.get(f"jacked_skin_{n}_texture") or ""
        pn, pj = pals.get(key.get(nn.lower())), pals.get(key.get(jn.lower()))
        if pn is None:
            continue
        t = sum(1 for i in range(256) if pj is not None and abs(_luma(pj, i) - _luma(pn, i)) >= TATTOO_LUMA)
        out.append({"n": n, "normal": key[nn.lower()], "jacked": key.get(jn.lower()), "tattoos": t})
    return out


def original_skin(package_bytes, normal_name, jacked_name, texture_name=None):
    """{w, h, body, glow (RGBA bytes), mask (one byte per pixel 0/255), texture} of one skin variant, or None if
    the titan has no palette skin. texture_name: the base indexed texture (default: named like normal_name)."""
    pals = palettes(package_bytes)
    tex = indexed_textures(package_bytes)
    key = {n.lower(): n for n in pals}
    pn, pj = pals.get(key.get((normal_name or "").lower())), pals.get(key.get((jacked_name or "").lower()))
    want = (texture_name or normal_name or "").lower()
    tname = next((n for n in tex if n.lower() == want), None)
    if pn is None or tname is None:
        return None
    w, h, idx, _p = tex[tname]
    if pj is None:
        pj = pn
    tattoo = {i for i in range(256) if abs(_luma(pj, i) - _luma(pn, i)) >= TATTOO_LUMA}
    return {"w": w, "h": h, "body": render(idx, pn), "glow": render(idx, pj),
            "mask": bytes(255 if i in tattoo else 0 for i in idx), "texture": tname}


def titan_skin(package_bytes, fields, variant=None):
    """original_skin of a template's chosen variant (default: the first one with tattoos, else variant 1).
    fields = the template's m_RenderBehaviour values. Returns (skin dict or None, variants list)."""
    variants = skin_variants(package_bytes, fields)
    base = skin_texture_name(package_bytes, [v["normal"] for v in variants])
    if not variants or base is None:
        return None, variants
    v = next((x for x in variants if x["n"] == variant), None) or         next((x for x in variants if x["tattoos"]), variants[0])
    sk = original_skin(package_bytes, v["normal"], v["jacked"], base)
    if sk is not None:
        sk["variant"] = v["n"]
    return sk, variants


def _kmeans(x, k, iters=12, seed=1):
    import numpy as np
    x = np.asarray(x, "f4")
    uniq, inv, cnt = np.unique(x.round(0), axis=0, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    if len(uniq) <= k:
        return uniq, inv
    rng = np.random.default_rng(seed)
    # k-means++-ish init weighted by frequency
    c = uniq[rng.choice(len(uniq), size=k, replace=False, p=cnt / cnt.sum())].copy()
    for _ in range(iters):
        d = ((uniq[:, None, :] - c[None, :, :]) ** 2).sum(-1)
        lab = d.argmin(1)
        w = cnt.astype("f4")
        for j in range(k):
            m = lab == j
            if m.any():
                c[j] = (uniq[m] * w[m, None]).sum(0) / w[m].sum()
    d = ((uniq[:, None, :] - c[None, :, :]) ** 2).sum(-1)
    return c, d.argmin(1)[inv]


def build_skin(w, h, body, mask, glow, tattoo_slots=TATTOO_SLOTS):
    """Indexed skin from RGBA body / glow images and a 0..255 mask. Returns (indices, normal BGRA, jacked BGRA).
    Body pixels: (256 - tattoo_slots) colours, same in both palettes. Tattoo pixels: tattoo_slots (body, glow)
    colour pairs - normal palette = body colour, jacked = glow colour."""
    import numpy as np
    b = np.frombuffer(body, "u1").reshape(-1, 4)[:, :3].astype("f4")
    g = np.frombuffer(glow, "u1").reshape(-1, 4)[:, :3].astype("f4")
    m = np.frombuffer(mask, "u1") >= 128
    n = w * h
    idx = np.zeros(n, "u1")
    normal = np.zeros((256, 4), "u1")
    normal[:, 3] = 255
    jacked = normal.copy()
    tslots = tattoo_slots if m.any() else 0
    bslots = 256 - tslots
    if (~m).any():
        cent, lab = _kmeans(b[~m], bslots)
        idx[~m] = lab
        normal[:len(cent), :3] = np.clip(cent[:, ::-1], 0, 255)      # RGB -> BGR
    if tslots:
        cent, lab = _kmeans(np.hstack([b[m], g[m]]), tslots)
        idx[m] = bslots + lab
        normal[bslots:bslots + len(cent), :3] = np.clip(cent[:, 2::-1], 0, 255)
        jacked[bslots:bslots + len(cent), :3] = np.clip(cent[:, 5:2:-1], 0, 255)
    jacked[:bslots] = normal[:bslots]
    return idx.tobytes(), normal.tobytes(), jacked.tobytes()


def indexed_texture_chunk(template_chunk, name, w, h, indices, palette_bgra):
    """Copy of a game indexed texture chunk (0x19000 with one colour-mapped TGA image) with new name and pixels."""
    from . import p3d
    c = copy.deepcopy(template_chunk)
    _old, end = p3d.read_pstr(c.data, 0)
    hdr = bytearray(c.data[end:])
    struct.pack_into("<II", hdr, 4, w, h)
    c.data = p3d.pack_pstr(name) + bytes(hdr)
    img = c.children[0]
    _n, o = p3d.read_pstr(img.data, 0)
    ih = bytearray(img.data)
    struct.pack_into("<II", ih, o + 4, w, h)
    img.data = bytes(ih)
    tga = struct.pack("<BBBHHBHHHHBB", 0, 1, 1, 0, 256, 32, 0, 0, w, h, 8, 0x20) + bytes(palette_bgra) + bytes(indices)
    img.children[0].data = struct.pack("<I", len(tga)) + tga
    return c


def find_texture_chunk(package_bytes, name):
    from . import p3d
    for c in p3d.load(package_bytes).children:
        if c.id == TEXTURE and p3d.read_pstr(c.data, 0)[0].lower() == name.lower():
            return c
    return None


# CottNotes(): a table of notes about titans, keyed by the titan's script object. Never use a weak table for that: the
# game keeps no Lua reference to the object between two events, so the collector takes the key, and the note with it,
# while the titan lives on (it gets a new object at its next event). Titans that left the game are dropped when a new
# one is noted.
NOTES = """
function CottNotes()
  return setmetatable({}, { __newindex = function(t, k, v)
    local gone = {}
    for o in pairs(t) do
      if not ScriptObject.exists(o) then table.insert(gone, o) end
    end
    for _, o in ipairs(gone) do rawset(t, o, nil) end
    rawset(t, k, v)
  end })
end
"""


def add_lua_helpers(script_bytes, source):
    """Append  loadstring(source)()  to the template script's main chunk (defines global helper functions that the
    patched fight-tree snippets call; the template script runs before any titan exists)."""
    main = L.load(script_bytes)
    e = luaedit.Emitter(main, 0)
    r = e.reg()
    e.getglobal(r, "loadstring")
    e.loadk(r + 1, source)
    e.max = max(e.max, r + 2)
    e.call(r, 1, 1)          # r = compiled chunk
    e.call(r, 0, 0)          # run it
    luaedit._emit(main, e, luaedit.end_of_main(main))
    return L.dump(main)
