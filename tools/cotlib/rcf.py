"""Radcore "ATG CORE CEMENT LIBRARY" (.rcf) archives, Xbox 360 variant.

Layout (validated against default.rcf, SHA-256 42c04b34...):
  0x00  char[32]  "ATG CORE CEMENT LIBRARY" + NUL padding
  0x20  u8[4]     flags 02 01 01 01 (360: big-endian header/table1)
  0x24  u32be     table1 offset    0x28 u32be table1 size (count*12)
  0x2C  u32be     table2 offset    0x30 u32be table2 size
  0x34  u32be     reserved (0)     0x38 u32be file count
  table1: {u32be name_hash, u32be offset, u32be size} sorted by hash
  table2: u32le alignment(2048), u32le 0, then per file in *physical* order:
          {u32le ?, u32le ?, u32le ?, u32le name_len(incl NUL), name, 3 zero bytes}
  data: each file starts at a 2048-aligned offset, zero padded between.

Format knowledge credit: MojoRecomp (launcher/src-tauri/src/rcf.rs), cement-extractor, Donut Team.
"""
import os
import struct
from dataclasses import dataclass

MAGIC = b"ATG CORE CEMENT LIBRARY"
HEADER_SIZE = 60


@dataclass
class RcfEntry:
    index: int          # table1 index
    hash: int
    offset: int
    size: int
    name: str = ""
    t2_meta: bytes = b""  # the 12 unknown bytes preceding the name in table2


class Rcf:
    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")
        h = self.f.read(HEADER_SIZE)
        if not h.startswith(MAGIC):
            raise ValueError("not an RCF archive")
        self.flags = h[32:36]
        (self.t1_off, self.t1_size, self.t2_off, self.t2_size, _res, count) = struct.unpack_from(">6I", h, 36)
        self.f.seek(self.t1_off)
        t1 = self.f.read(self.t1_size)
        self.entries = [RcfEntry(i, *struct.unpack_from(">III", t1, i * 12)) for i in range(count)]
        self.f.seek(self.t2_off)
        t2 = self.f.read(self.t2_size)
        self.alignment, _ = struct.unpack_from("<II", t2, 0)
        cur = 8
        for e in sorted(self.entries, key=lambda e: e.offset):
            meta = t2[cur:cur + 12]
            (nlen,) = struct.unpack_from("<I", t2, cur + 12)
            e.name = t2[cur + 16:cur + 16 + nlen - 1].decode("ascii")
            e.t2_meta = meta
            cur += 16 + nlen + 3
        self.by_name = {e.name.lower().replace("/", "\\"): e for e in self.entries}

    def find(self, name):
        return self.by_name.get(name.lower().replace("/", "\\"))

    def read(self, entry):
        if isinstance(entry, str):
            entry = self.find(entry)
        self.f.seek(entry.offset)
        return self.f.read(entry.size)

    def extract_all(self, out_dir, filt=None):
        for e in self.entries:
            if filt and not filt(e.name):
                continue
            dst = os.path.join(out_dir, *e.name.replace("\\", "/").split("/"))
            if os.path.exists(dst) and os.path.getsize(dst) == e.size:
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as o:
                o.write(self.read(e))


def _align(v, a):
    return (v + a - 1) & ~(a - 1)


def name_hash(name):
    """The game's directory hash of an entry name (verified on every entry of all 9 archives, 2026-11-27): h*31 + c
    from 0, where c is the signed byte + 32 when below 'a' (the game's own "case folding" - digits and '\\' shift
    too). Found in the recompiled game code next to Radical's 65599 name hashes."""
    h = 0
    for ch in name.encode("latin-1"):
        c = ch - 256 if ch > 127 else ch
        if c < 97:
            c += 32
        h = (h * 31 + c) & 0xFFFFFFFF
    return h


def rebuild(src_path, out_path, replacements, progress=None, additions=None):
    """Write a new RCF to out_path, replacing entries by name with bytes or file paths.

    Physical order, table1 order and table2 metadata are preserved; only offsets/sizes change.
    additions: {new entry name ("levels\\X\\y.blua"): bytes} - appended after the existing files (rebuilt tables).
    Refuses to write over the source archive.
    """
    if os.path.abspath(src_path) == os.path.abspath(out_path):
        raise ValueError("refusing to overwrite the source RCF")
    src = Rcf(src_path)
    repl = {}
    for name, data in replacements.items():
        e = src.find(name)
        if e is None:
            raise KeyError(f"not in archive: {name}")
        if not isinstance(data, (bytes, bytearray)):
            with open(data, "rb") as fh:
                data = fh.read()
        repl[e.index] = bytes(data)
    if additions:
        return _rebuild_with_additions(src, out_path, repl, additions)
    data_start = _align(src.t2_off + src.t2_size, src.alignment)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".partial"
    with open(tmp, "wb") as o:
        src.f.seek(0)
        o.write(src.f.read(data_start))
        new = {}
        pos = data_start
        phys = sorted(src.entries, key=lambda e: e.offset)
        for n, e in enumerate(phys):
            pos = _align(pos, src.alignment)
            if o.tell() < pos:
                o.write(b"\0" * (pos - o.tell()))
            if e.index in repl:
                buf = repl[e.index]
                o.write(buf)
                size = len(buf)
            else:
                src.f.seek(e.offset)
                remaining = e.size
                while remaining:
                    chunk = src.f.read(min(remaining, 8 << 20))
                    o.write(chunk)
                    remaining -= len(chunk)
                size = e.size
            new[e.index] = (pos, size)
            pos += size
            if progress and n % 200 == 0:
                progress(n, len(phys))
        if pos > 0xFFFFFFFF:
            raise ValueError("rebuilt RCF exceeds 4 GiB format limit")
        t1 = bytearray()
        for e in src.entries:
            off, size = new[e.index]
            t1 += struct.pack(">III", e.hash, off, size)
        o.seek(src.t1_off)
        o.write(t1)
    os.replace(tmp, out_path)
    return out_path


def _rebuild_with_additions(src, out_path, repl, additions):
    """rebuild() with new entries: header, table1 (sorted by name_hash), table2 (names in physical order) and the
    data are all laid out again; the new files come after the existing ones."""
    new = []
    for name, data in additions.items():
        name = name.replace("/", "\\")
        if src.find(name) is not None:
            raise KeyError(f"already in archive: {name}")
        if not isinstance(data, (bytes, bytearray)):
            with open(data, "rb") as fh:
                data = fh.read()
        new.append((name, bytes(data)))
    hashes = {e.hash for e in src.entries}
    for name, _d in new:
        if name_hash(name) in hashes:
            raise ValueError(f"name hash collision: {name}")
        hashes.add(name_hash(name))
    a = src.alignment
    phys = sorted(src.entries, key=lambda e: e.offset)
    meta_new = phys[0].t2_meta[:4] + struct.pack("<II", a, 0)
    items = [(e.name, e.hash, e.t2_meta, e) for e in phys] + [(n, name_hash(n), meta_new, d) for n, d in new]
    t2 = bytearray(struct.pack("<II", a, 0))
    for name, _h, meta, _x in items:
        raw = name.encode("latin-1") + b"\0"
        t2 += meta + struct.pack("<I", len(raw)) + raw + b"\0\0\0"
    count = len(items)
    t1_off = HEADER_SIZE
    t2_off = _align(t1_off + count * 12, a)
    pos = _align(t2_off + len(t2), a)
    placed = []
    tmp = out_path + ".partial"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(tmp, "wb") as o:
        o.write(b"\0" * pos)
        for name, h, _meta, x in items:
            pos = _align(pos, a)
            o.write(b"\0" * (pos - o.tell()))
            if isinstance(x, (bytes, bytearray)):
                buf = x
            elif x.index in repl:
                buf = repl[x.index]
            else:
                src.f.seek(x.offset)
                buf = src.f.read(x.size)
            o.write(buf)
            placed.append((h, pos, len(buf)))
            pos += len(buf)
        if pos > 0xFFFFFFFF:
            raise ValueError("rebuilt RCF exceeds 4 GiB format limit")
        src.f.seek(0)
        head = bytearray(src.f.read(HEADER_SIZE))
        struct.pack_into(">6I", head, 36, t1_off, count * 12, t2_off, len(t2), 0, count)
        o.seek(0)
        o.write(head)
        o.seek(t1_off)
        for h, off, size in sorted(placed):
            o.write(struct.pack(">III", h, off, size))
        o.seek(t2_off)
        o.write(t2)
    os.replace(tmp, out_path)
    return out_path


def main(argv):
    import sys
    if len(argv) < 3:
        print("usage: rcf.py list|extract <file.rcf> [out_dir] [substring]")
        return 1
    r = Rcf(argv[2])
    if argv[1] == "list":
        for e in sorted(r.entries, key=lambda e: e.offset):
            print(f"{e.size:11d}  {e.hash:08x}  {e.t2_meta.hex()}  {e.name}")
    elif argv[1] == "extract":
        sub = argv[4].lower() if len(argv) > 4 else None
        r.extract_all(argv[3], (lambda n: sub in n.lower()) if sub else None)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
