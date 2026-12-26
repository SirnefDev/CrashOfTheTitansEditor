"""Passive visual effects of a custom titan: they hang on its bones and play all the time, like the frost on Ratcicle's
claws. The game starts them from HLConstantEffects, a node next to the fight moves (docs/RESEARCH.md §64), so no attack,
timing or sound changes. cfg["passive_effects"]: [VFX key without a time: name, joint, center, rotation, scale, color,
and space / pivot / tilt (titanparts.placed)]."""
import copy
import struct

import numpy as np

from . import fx, p3d

NODE, STOCK = 1085, 1086        # Strong.bfig: HLConstantEffects and Ratcicle's own block in it
SLOT = "@passive"               # their list next to the actions' effects while a titan is compiled
DEFAULT = "cha_fx_ratsicle_frosty_claws"
LIMIT = 33                      # the game runs only the first 33 events of an animation section
EMITTER_SIZE = (b"RAD\0", b"WDT\0", b"HGT\0")
COLOUR = b"CLR\0"


def effects(cfg):
    return cfg.get("passive_effects") or []


def copies(idx, name, suffix, colour=None, scale=1.):
    """The parts of an effect that repeats for ever, called name + suffix; they use the original's textures and shaders.
    Every piece is resized (an event's own scale reaches only particles), and what ends by itself starts over."""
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
