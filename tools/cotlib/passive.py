"""Passive visual effects of a custom titan: they hang on its bones and play all the time, like the frost on Ratcicle's
claws. The game starts them from HLConstantEffects, a node next to the fight moves (docs/RESEARCH.md §64), so no attack,
timing or sound changes. cfg["passive_effects"]: [VFX key without a time: name, joint, center, rotation, scale, color,
and space / pivot / tilt (titanparts.placed)]."""
import copy
import struct

import numpy as np

from . import beams, fx, geom, p3d, roombuild

NODE, STOCK = 1085, 1086        # Strong.bfig: HLConstantEffects and Ratcicle's own block in it
SLOT = "@passive"               # their list next to the actions' effects while a titan is compiled
DEFAULT = "cha_fx_ratsicle_frosty_claws"
LIMIT = 33                      # the game runs only the first 33 events of an animation section
EMITTER_SIZE = (b"RAD\0", b"WDT\0", b"HGT\0")
COLOUR = b"CLR\0"
MESH_COLOURS = 0x10008          # u32 count, then BGRA per corner
ADDS, FILTERS = 2, 4            # a shader's blending (BLMD): adds to the scene, multiplies it


def effects(cfg):
    return cfg.get("passive_effects") or []


def copies(idx, name, suffix, colour=None, scale=1., endless=True):
    """The parts of an effect that repeats for ever, called name + suffix; they use the original's textures and shaders.
    Every piece is resized (an event's own scale reaches only particles), and what ends by itself starts over
    (endless=False: it plays once, like the original)."""
    keep = (fx.TEXTURE, fx.SHADER)
    names = {(kind, part): part + suffix for kind, part in idx if kind not in keep}
    mapping = {part: new for (_kind, part), new in names.items()}
    out = []
    for (kind, part), new in names.items():
        c = copy.deepcopy(idx[kind, part][1])
        if suffix:
            fx._pad_rename(c, part, new)
            fx._rename(c, mapping)
        out.append(c)
    if endless:
        repeat(out)
    if abs(scale - 1) > 1e-3:
        for c in out:
            resize(c, scale)
    if colour:
        fx.tint_effect(out, colour)
        for c in out:
            if c.id == fx.ANIM:
                for keys in c.find_all(fx.COLOUR_KEYS):
                    tint_keys(keys, colour)
    return out


def opposite(colour):
    """What a colour lacks: red -> cyan (black for white)."""
    top = max(colour) or 1
    return [255 - round(255 * v / top) for v in colour]


def _levels(mesh):
    """(offset in the data, brightness) of every corner of a mesh with colours."""
    return [(c, o, max(c.data[o:o + 3])) for c in mesh.find_all(MESH_COLOURS)
            for o in range(4, 4 + 4 * struct.unpack_from("<I", c.data, 0)[0], 4)]


def _keys(c):
    """(times, offset of the values) of a key list: tag at 4, u32 count, u16 times, values of 4 bytes."""
    n = struct.unpack_from("<I", c.data, 8)[0]
    return np.frombuffer(c.data, "<u2", n, 12), 12 + 2 * n


def _glass_flash(quads, track):
    """Turn a flash white for its coloured glass and return its brightness, 0 if it can't be one. The game multiplies a
    flash's colour into its picture, so glass can't fade: it shrinks as the flash grows dark."""
    colours = [k for k in track.find_all(fx.COLOUR_KEYS) if k.data[4:8] == COLOUR] if track else []
    sizes = [k for k in track.find_all(fx.FLOAT_KEYS) if k.data[4:8] in (b"WDT\0", b"HGT\0")] if track else []
    if len(colours) != 1 or {k.data[4:8] for k in sizes} != {b"WDT\0", b"HGT\0"}:
        return 0.
    times, at = _keys(colours[0])
    level = np.frombuffer(colours[0].data, "u1", 4 * len(times), at).reshape(-1, 4)[:, :3].max(1) / 255
    if not level.any():
        return 0.
    colours[0].data = colours[0].data[:at] + b"\xff" * 4 * len(times)
    for k in sizes:
        when, at = _keys(k)
        v = np.frombuffer(k.data, "<f4", len(when), at) * np.interp(when, times, level / level.max())
        k.data = k.data[:at] + v.astype("<f4").tobytes() + k.data[at + 4 * len(when):]
    for quad in quads:
        quad.data = quad.data[:-16] + b"\xff" * 4 + quad.data[-12:]
    return float(level.max())


def painted(idx, name, suffix, colour, filters=False):
    """One recoloured play of an effect: particles, flashes and the vertex colours of its meshes (the dome of Yuktopus's
    blast is a grey texture on blue corners). Glowing parts add their light to the scene, which turns red into yellow
    over grass. filters=True is the second copy that plays along with it, [] if it isn't needed: only the glowing
    meshes and flashes, as coloured glass (white where the glow is dark), so what is behind takes on the colour too.
    The game's other ways to blend hide the beams behind (RESEARCH 71)."""
    out = copies(idx, name, suffix, colour, endless=False)
    if not filters:
        for c in out:
            for colours, o, _ in _levels(c):
                colours.data = colours.data[:o] + fx._tint_u32(colours.data[o:o + 4], colour) + colours.data[o + 4:]
        return out
    lacks, front, kept, used = np.array(opposite(colour)) / 255, [], set(), {}
    tracks = {fx.chunk_name(c): c for c in out if c.id == fx.ANIM}
    for c in out:
        levels = _levels(c) if c.id == geom.MESH else []
        # A mesh with dark corners fades out there: its glass would end in a hard edge.
        if not lacks.any() or not (c.id == fx.BILLBOARD or levels and
                                   min(v for *_, v in levels) >= .35 * max(v for *_, v in levels)):
            continue
        glow = {}
        for (kind, shader), (_, chunk) in idx.items():
            if kind == fx.SHADER and shader in fx._strings(c, set()):
                params = geom.decode_shader(chunk)["params"]
                glow[shader] = params["TEX"] if params.get("BLMD") == ADDS and (fx.TEXTURE, params.get("TEX")) in idx else None
        if not glow or None in glow.values():
            continue
        level = (max(v for *_, v in levels) / 255 if levels else
                 _glass_flash(c.find_all(fx.BILLBOARD_QUAD), tracks.get("BQG_" + fx.chunk_name(c))))
        if not level:
            continue
        kept.add(fx.chunk_name(c))
        for shader, texture in glow.items():
            used[shader] = texture, max(used.get(shader, (0, 0))[1], level)
        for colours, o, _ in levels:
            colours.data = colours.data[:o] + b"\xff" * 4 + colours.data[o + 4:]
        fx._rename(c, {shader: shader + suffix for shader in glow})
    if not kept:
        return []
    for shader, (texture, level) in used.items():
        image = f"{shader}{suffix}.bmp"
        light = beams._light(idx[fx.TEXTURE, texture][1])[..., None]
        front.append(roombuild.texture_chunk(image, beams._png(
            np.concatenate((1 - light * level * lacks, np.ones_like(light)), 2)))[0])
        c = copy.deepcopy(idx[fx.SHADER, shader][1])
        fx._pad_rename(c, shader, shader + suffix)
        fx._rename(c, {texture: image})
        for value in c.find_all(geom.SHADER_INT):
            if value.data[:4] == b"BLMD":
                value.data = b"BLMD" + struct.pack("<i", FILTERS)
        front.append(c)
    drawn = (geom.MESH, fx.BILLBOARD, fx.PSYS)
    drop = {fx.chunk_name(c) for c in out if c.id in drawn} - kept
    out = [c for c in out if (fx.chunk_name(c) in kept if c.id in drawn else
                              fx.chunk_name(c) not in {"BQG_" + part for part in drop})]
    for c in out:
        if c.id == fx.COMPOSITE:
            c.children = [part for part in c.children if part.id != fx.PART or p3d.read_pstr(part.data, 8)[0] not in drop]
            c.data = c.data[:-4] + struct.pack("<I", sum(part.id == fx.PART for part in c.children))
    return front + out


def _timing(c):
    """(offset of the length, its format, offset of the loop flag, length) of an animation or a particle system."""
    _, at = p3d.read_pstr(c.data, 4)
    if c.id == fx.ANIM:                       # tag, f32 frames, f32 rate, u32 loop: frames 0 .. length-1
        return at + 4, "<f", at + 12, struct.unpack_from("<f", c.data, at + 4)[0] - 1
    return at + 4, "<I", at + 8, struct.unpack_from("<I", c.data, at + 4)[0]        # f32 rate, u32 frames, u32 loop


def frames(system):
    """Frames until a particle system ends or starts over."""
    return int(_timing(system)[3])


def _stops(system):
    """Whether a particle system falls silent by itself: only those can wait for the rest of the effect."""
    rates = [c for c in system.find_all(fx.FLOAT_KEYS) if c.data[4:8] == b"RAT\0"]
    for c in rates:
        n = struct.unpack_from("<I", c.data, 8)[0]
        if n and struct.unpack_from("<f", c.data, 12 + 2 * n + 4 * (n - 1))[0] > 0:
            return False
    return bool(rates)


def repeat(chunks):
    """Let an effect that ends by itself start over, all its parts together. Parts that loop already are left alone."""
    parts = [(c, *_timing(c)) for c in chunks if c.id in (fx.ANIM, fx.PSYS)]
    once = [p for p in parts if not struct.unpack_from("<I", p[0].data, p[3])[0]]
    length = max((p[4] for p in once), default=0)
    for c, at, fmt, loop, own in once:
        d = bytearray(c.data)
        struct.pack_into("<I", d, loop, 1)
        if own < length and (c.id == fx.ANIM or _stops(c)):
            struct.pack_into(fmt, d, at, type(struct.unpack(fmt, b"\0\0\0\0")[0])(length + (c.id == fx.ANIM)))
        c.data = bytes(d)


def tint_keys(c, rgb):
    """The colours a flash goes through: hue from rgb, brightness and alpha kept."""
    if c.data[4:8] != COLOUR:
        return
    n = struct.unpack_from("<I", c.data, 8)[0]
    d, at = bytearray(c.data), 12 + 2 * n
    for o in range(at, at + 4 * n, 4):
        d[o:o + 4] = fx._tint_u32(d[o:o + 4], rgb)
    c.data = bytes(d)


def resize(c, s):
    """fx.scale_chunk, plus what it doesn't know: the area particles come from and the sizes and paths in animations."""
    if c.id != fx.ANIM:
        fx.scale_chunk(c, s)
    kinds = {fx.PSYS: EMITTER_SIZE, fx.ANIM: (b"WDT\0", b"HGT\0")}.get(c.id, ())

    def floats(k, at, count):
        d = bytearray(k.data)
        v = np.frombuffer(bytes(d[at:at + 4 * count]), "<f4") * s
        d[at:at + 4 * count] = v.astype("<f4").tobytes()
        k.data = bytes(d)

    def walk(node):
        for k in node.children:
            tag = k.data[4:8]
            if k.id == fx.FLOAT_KEYS and tag in kinds:
                n = struct.unpack_from("<I", k.data, 8)[0]
                floats(k, 12 + 2 * n, n)
            elif c.id == fx.ANIM and tag == b"TRAN":
                if k.id == fx.VECTOR_KEYS:
                    n = struct.unpack_from("<I", k.data, 8)[0]
                    floats(k, 12 + 2 * n, 3 * n)
                elif k.id in (0x121102, 0x121103):        # one or two moving axes; the still ones come first
                    n = struct.unpack_from("<I", k.data, 22)[0]
                    floats(k, 10, 3)
                    floats(k, 26 + 2 * n, n * (k.id - 0x121101))
            walk(k)
    if kinds:
        walk(c)
