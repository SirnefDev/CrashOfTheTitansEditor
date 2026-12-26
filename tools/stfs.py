"""Read Xbox 360 STFS packages (CON/LIVE/PIRS) - e.g. game saves - and extract their files.

usage: python tools/stfs.py <package> [out_dir]      (lists files; extracts them when out_dir is given)
"""
import os
import struct
import sys


class Stfs:
    def __init__(self, data):
        self.d = data
        if data[:4] not in (b"CON ", b"LIVE", b"PIRS"):
            raise ValueError("not an STFS package")
        header_size = struct.unpack_from(">I", data, 0x340)[0]
        self.first_table = (header_size + 0xFFF) & 0xFFFFF000
        vd = 0x379
        self.sep = data[vd + 2]
        self.ft_count = struct.unpack_from("<H", data, vd + 3)[0]
        self.ft_block = int.from_bytes(data[vd + 5:vd + 8], "little")
        self.shift = 0 if (self.sep & 1) else 1

    def _backing(self, block):
        r = (((block + 0xAA) // 0xAA) << self.shift) + block
        if block < 0xAA:
            return r
        if block < 0x70E4:
            return r + (((block + 0x70E4) // 0x70E4) << self.shift)
        return (1 << self.shift) + r + (((block + 0x70E4) // 0x70E4) << self.shift)

    def _offset(self, block):
        return self.first_table + (self._backing(block) << 12)

    def _next_block(self, block):
        """Next block of a non-contiguous file, from the hash table entry of `block`."""
        rec = block % 0xAA
        table_block = (block // 0xAA) * 0xAA
        # level-0 hash table sits right before the first data block of its group
        off = self._offset(table_block) - (0x1000 << self.shift) + rec * 0x18
        return int.from_bytes(self.d[off + 0x15:off + 0x18], "big")

    def files(self):
        out = []
        block = self.ft_block
        for _ in range(self.ft_count):
            base = self._offset(block)
            for i in range(0x40):
                e = self.d[base + i * 0x40: base + (i + 1) * 0x40]
                flags = e[0x28]
                n = flags & 0x3F
                if n == 0:
                    continue
                name = e[:n].decode("latin-1")
                blocks = int.from_bytes(e[0x29:0x2C], "little")
                start = int.from_bytes(e[0x2F:0x32], "little")
                path = struct.unpack_from(">h", e, 0x32)[0]
                size = struct.unpack_from(">I", e, 0x34)[0]
                out.append({"name": name, "dir": bool(flags & 0x80), "contiguous": bool(flags & 0x40), "blocks": blocks, "start": start, "path": path, "size": size})
            block += 1
        return out

    def read(self, f):
        buf = bytearray()
        block = f["start"]
        for i in range(f["blocks"]):
            off = self._offset(block)
            buf += self.d[off:off + 0x1000]
            block = block + 1 if f["contiguous"] else self._next_block(block)
        return bytes(buf[:f["size"]])


def main(argv):
    p = Stfs(open(argv[1], "rb").read())
    for f in p.files():
        print(f"{f['size']:8d}  {f['name']}{'/' if f['dir'] else ''}")
        if len(argv) > 2 and not f["dir"]:
            os.makedirs(argv[2], exist_ok=True)
            with open(os.path.join(argv[2], f["name"]), "wb") as o:
                o.write(p.read(f))


if __name__ == "__main__":
    main(sys.argv)
