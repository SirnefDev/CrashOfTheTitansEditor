"""Frontend text bibles (Pure3D 0x1800D, one 0x1800E per language): the game's localised strings by key.

  0x1800D  pstr name, u32 language count, pstr language letters ("EFGIJRSUW")
    0x1800E  pstr name+letter, u8 letter, u32 count, u32 modulus (65599), u32 buffer bytes,
             u32 keys[count] (sorted), u32 offsets[count] (bytes into the buffer), UTF-16LE buffer (NUL ended)
A text item names its string by key = the key name's bytes as base-64 digits, mod 65599 (key("Yes") = 43128,
key("Episode_L1_E1") = 279 -> "EPISODE 1"; verified on the persistent bible).
"""
import struct

from . import p3d

BIBLE, LANGUAGE = 0x1800D, 0x1800E
MOD = 65599


def key(name):
    v = 0
    for c in name.encode("latin-1"):
        v = (v * 64 + c) % MOD
    return v


class Language:
    def __init__(self, chunk):
        self.chunk = chunk
        d = chunk.data
        self.name, o = p3d.read_pstr(d, 0)
        self.letter = d[o]
        n, self.mod, size = struct.unpack_from("<III", d, o + 1)
        keys = struct.unpack_from(f"<{n}I", d, o + 13)
        offs = struct.unpack_from(f"<{n}I", d, o + 13 + 4 * n)
        buf = d[o + 13 + 8 * n:o + 13 + 8 * n + size]
        self.strings = {}
        for k, a in zip(keys, offs):
            e = a
            while e + 1 < len(buf) and buf[e:e + 2] != b"\0\0":
                e += 2
            self.strings[k] = buf[a:e].decode("utf-16-le", "replace")

    def to_chunk(self):
        keys = sorted(self.strings)
        buf, offs = b"", []
        for k in keys:
            offs.append(len(buf))
            buf += self.strings[k].encode("utf-16-le") + b"\0\0"
        data = (p3d.pack_pstr(self.name) + bytes([self.letter]) + struct.pack("<III", len(keys), self.mod, len(buf))
                + struct.pack(f"<{len(keys)}I", *keys) + struct.pack(f"<{len(keys)}I", *offs) + buf)
        self.chunk.data = data
        return self.chunk


def bibles(root):
    return [c for c in root.children if c.id == BIBLE]


def set_strings(package_bytes, texts):
    """{key name: text} into every language of every bible in the package (same text in all languages).
    Raises if a key collides with an existing, different string."""
    root = p3d.load(package_bytes)
    for b in bibles(root):
        for c in b.children:
            if c.id != LANGUAGE:
                continue
            lang = Language(c)
            for name, text in texts.items():
                k = key(name)
                lang.strings[k] = text
            lang.to_chunk()
    return p3d.dump(root)


def get(package_bytes, name, letter="E"):
    for b in bibles(p3d.load(package_bytes)):
        for c in b.children:
            if c.id == LANGUAGE:
                lang = Language(c)
                if chr(lang.letter) == letter and key(name) in lang.strings:
                    return lang.strings[key(name)]
    return None
