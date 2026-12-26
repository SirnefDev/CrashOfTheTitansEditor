"""Pure3D (.p3d) chunk container, as used by Radical's Crash of the Titans (Xbox 360 build).

File:  'P3D' 0xFF magic chunk (id 0xFF443350), u32 header size (12), u32 total size, then children.
Chunk: u32 id, u32 size of (12-byte header + own data), u32 total size incl. children, data, children.
All little-endian on the 360 data we have.

The tree keeps every chunk's raw bytes so that unknown chunks survive a rewrite untouched.
"""
import struct

ROOT_ID = 0xFF443350


class Chunk:
    __slots__ = ("id", "data", "children")

    def __init__(self, cid, data=b"", children=None):
        self.id = cid
        self.data = bytes(data)
        self.children = children if children is not None else []

    # -- parsing -------------------------------------------------------------------------------
    @classmethod
    def parse(cls, buf, off=0, end=None):
        cid, hsize, tsize = struct.unpack_from("<III", buf, off)
        if hsize < 12 or tsize < hsize or off + tsize > len(buf):
            raise ValueError(f"bad chunk 0x{cid:08X} at 0x{off:X} (h={hsize}, t={tsize})")
        c = cls(cid, buf[off + 12: off + hsize])
        pos, cend = off + hsize, off + tsize
        while pos < cend:
            child = cls.parse(buf, pos, cend)
            c.children.append(child)
            pos += child.total_size()
        return c

    # -- writing -------------------------------------------------------------------------------
    def total_size(self):
        return 12 + len(self.data) + sum(ch.total_size() for ch in self.children)

    def serialize(self):
        body = b"".join(ch.serialize() for ch in self.children)
        return struct.pack("<III", self.id, 12 + len(self.data), 12 + len(self.data) + len(body)) + self.data + body

    # -- helpers -------------------------------------------------------------------------------
    def walk(self, depth=0):
        yield depth, self
        for ch in self.children:
            yield from ch.walk(depth + 1)

    def find_all(self, cid):
        return [c for _, c in self.walk() if c.id == cid]

    def name(self):
        """Most Pure3D chunks start with a length-prefixed (u8) NUL-padded name."""
        return read_pstr(self.data, 0)[0] if self.data else ""


def read_pstr(buf, off):
    n = buf[off]
    raw = buf[off + 1: off + 1 + n]
    return raw.split(b"\0", 1)[0].decode("latin-1"), off + 1 + n


def pack_pstr(s):
    raw = s.encode("latin-1")
    raw += b"\0" * ((-len(raw)) % 4)  # Pure3D pads to 4 bytes; no terminator when already aligned
    return bytes([len(raw)]) + raw


def load(path_or_bytes):
    buf = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, "rb").read()
    if buf[:4] != b"P3D\xff":
        raise ValueError("not a Pure3D file")
    return Chunk.parse(buf, 0)


def dump(root):
    return root.serialize()


if __name__ == "__main__":
    import sys
    root = load(sys.argv[1])
    for depth, c in root.walk():
        nm = ""
        if c.data and 0 < c.data[0] < 64 and all(32 <= b < 127 for b in c.data[1:c.data[0]].rstrip(b"\0")[:8]):
            try:
                nm = c.name()
            except Exception:
                pass
        print(f"{'  ' * depth}{c.id:08X}  data={len(c.data):6d}  kids={len(c.children):4d}  {nm}")
