"""Read-only XDVDFS (Xbox 360 XGD2/XGD3 game partition) reader.

Usage:
  python xiso.py list    <image.iso>
  python xiso.py extract <image.iso> <out_dir> [path-substring ...]

The ISO is opened read-only; nothing is ever written to it.
"""
import os
import struct
import sys

SECTOR = 0x800
MAGIC = b"MICROSOFT*XBOX*MEDIA"
# Known game-partition offsets: plain XISO, XGD3, XGD2, XGD1
PARTITION_OFFSETS = (0, 0x2080000, 0xFD90000, 0x18300000)

ATTR_DIRECTORY = 0x10


class XISO:
    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")
        self.base = None
        for off in PARTITION_OFFSETS:
            self.f.seek(off + 32 * SECTOR)
            if self.f.read(20) == MAGIC:
                self.base = off
                break
        if self.base is None:
            raise ValueError("No XDVDFS volume descriptor found")
        self.f.seek(self.base + 32 * SECTOR + 20)
        self.root_sector, self.root_size = struct.unpack("<II", self.f.read(8))

    def read_at(self, sector, size, offset=0):
        self.f.seek(self.base + sector * SECTOR + offset)
        return self.f.read(size)

    def _walk_dir(self, sector, size, prefix):
        """XDVDFS directories are AVL trees stored in a sector run; walk it from the root node."""
        if size == 0:
            return
        data = self.read_at(sector, size)
        stack = [0]
        seen = set()
        while stack:
            off = stack.pop()
            if off in seen or off + 14 > len(data):
                continue
            seen.add(off)
            left, right, start, length, attr, nlen = struct.unpack_from("<HHIIBB", data, off)
            if left == 0xFFFF:  # padding
                continue
            name = data[off + 14 : off + 14 + nlen].decode("latin-1")
            path = prefix + name
            if attr & ATTR_DIRECTORY:
                yield path + "/", start, length, True
                yield from self._walk_dir(start, length, path + "/")
            else:
                yield path, start, length, False
            if left:
                stack.append(left * 4)
            if right:
                stack.append(right * 4)

    def entries(self):
        yield from self._walk_dir(self.root_sector, self.root_size, "")

    def extract_file(self, start, length, out_path, chunk=16 << 20):
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        self.f.seek(self.base + start * SECTOR)
        remaining = length
        with open(out_path, "wb") as o:
            while remaining:
                b = self.f.read(min(chunk, remaining))
                if not b:
                    raise IOError("Unexpected end of image")
                o.write(b)
                remaining -= len(b)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 1
    cmd, iso = argv[1], argv[2]
    x = XISO(iso)
    if cmd == "list":
        print(f"# partition base 0x{x.base:X}")
        for path, start, length, is_dir in sorted(x.entries()):
            if not is_dir:
                print(f"{length:12d}  sector {start:8d}  {path}")
    elif cmd == "extract":
        out = argv[3]
        filters = [s.lower() for s in argv[4:]]
        for path, start, length, is_dir in x.entries():
            if is_dir:
                continue
            if filters and not any(s in path.lower() for s in filters):
                continue
            dst = os.path.join(out, *path.split("/"))
            if os.path.exists(dst) and os.path.getsize(dst) == length:
                print("skip", path)
                continue
            print("extract", path, length)
            x.extract_file(start, length, dst)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
