"""Level music (sound/zscripts/<level>.p3d in sound1.rcf, big-endian Pure3D).

A level's music is one sequence chunk 0x1000001 named <LEVEL>_music:
    pstr name, u32 1, u32 1, pstr "MUSIC", u32 entry count, entries...
(pstr = u32 length + bytes + NUL). Entries are
    cue   e.g. "cue_last_fight" (type "cue"):   SeqEventExpression "($set track last_fight)" + SeqEventCrossFade
    track e.g. "last_fight"     (type "music"): SeqEventStream "sounds\\music\\crash_idea03b_boss_fight" ...
Objectives play a cue with DO_StartMusic/DO_InterruptMusic(<LEVEL>_music, cue). A level only plays its own music set
(verified by recording the game's audio), so music from another chapter is copied into it: its cue + track entries,
renamed so they can't clash.
"""
import re
import struct

SEQ = 0x1000001


def _pstr_at(b, off):
    n = struct.unpack_from(">I", b, off)[0]
    if n > 200 or off + 4 + n + 1 > len(b) or b[off + 4 + n] != 0:
        return None, off
    s = b[off + 4:off + 4 + n]
    if any(c < 32 or c > 126 for c in s):
        return None, off
    return s.decode(), off + 4 + n + 1


def pstr(s):
    s = s.encode()
    return struct.pack(">I", len(s)) + s + b"\0"


# -- chunk file ------------------------------------------------------------------------------------
def load(data):
    """[(id, data)] of the top-level chunks (sound scripts are flat)."""
    _cid, hs, ts = struct.unpack_from(">III", data, 0)
    out, off = [], hs
    while off < ts:
        cid, h, t = struct.unpack_from(">III", data, off)
        out.append([cid, data[off + 12:off + h], data[off + h:off + t]])
        off += t
    return data[:hs], out


def dump(head, chunks):
    body = b"".join(struct.pack(">III", cid, 12 + len(d), 12 + len(d) + len(kids)) + d + kids
                    for cid, d, kids in chunks)
    return head[:4] + struct.pack(">II", 12, 12 + len(body)) + body


def sequence_entries(data):
    """(group name, kind, [entry names]) of any sound sequence chunk (0x1000001) of a sound script: kind "SFX",
    "MUSIC", "StreamDialogue", ...; entries are what a sound is played by (PlaySound(group, entry)). An entry is
    pstr name, pstr type, u32 1..64, u32 small (the header's count field isn't the number of entries)."""
    name, off = _pstr_at(data, 0)
    kind, off2 = _pstr_at(data, off + 8)
    if name is None or kind is None:
        return None, None, []
    out = []
    i = off2 + 4
    while i < len(data) - 8:
        n, j = _pstr_at(data, i)
        if n is not None:
            t, k = _pstr_at(data, j)
            if (t is not None and k + 8 <= len(data) and 1 <= struct.unpack_from(">I", data, k)[0] <= 64
                    and struct.unpack_from(">I", data, k + 4)[0] <= 64 and re.fullmatch(r"[A-Za-z0-9_$]+", n)):
                if n not in out:
                    out.append(n)
                i = k
                continue
        i += 1
    return name, kind, out


def package_sections(packages_txt):
    """{section: {"files": [zscripts/x.p3d], "objects": [obj:...]}} of sound packages.txt."""
    text = packages_txt.decode("latin-1") if isinstance(packages_txt, bytes) else packages_txt
    out = {}
    for m in re.finditer(r'^\s*"(\w+)"\s*\n\s*\[', text, re.M):
        name = m.group(1)
        if name in ("Files", "Objects"):
            continue
        i, depth = m.end() - 1, 0
        j = i
        while j < len(text):
            depth += {"[": 1, "]": -1}.get(text[j], 0)
            if depth == 0:
                break
            j += 1
        sec = text[i:j]
        files, objects = [], []
        for blk, lst in (("Files", files), ("Objects", objects)):
            b = sec.find(f'"{blk}"')
            if b >= 0:
                e = sec.find("]", b)
                lst += re.findall(r'"([^"]+)"', sec[sec.find("[", b):e])
        out[name] = {"files": [f.lower() for f in files], "objects": [o.lower() for o in objects]}
    return out


# -- music sequence ----------------------------------------------------------------------------------
class Music:
    """A <LEVEL>_music sequence split into entries {name, type, raw bytes}."""

    def __init__(self, data):
        self.name, off = _pstr_at(data, 0)
        self.head_mid = data[off:off + 8]
        kind, off = _pstr_at(data, off + 8)
        if kind != "MUSIC":
            raise ValueError("not a MUSIC sequence")
        self.kind = kind
        self.count = struct.unpack_from(">I", data, off)[0]
        off += 4
        starts = []
        i = off
        while i < len(data) - 8:     # entry = pstr name, pstr type ("cue" / "music" / ""), u32 1, u32 0, ...
            n, j = _pstr_at(data, i)
            if n is not None:
                t, k = _pstr_at(data, j)
                if t in ("cue", "music", "") and data[k:k + 8] == b"\0\0\0\1\0\0\0\0" and \
                        re.fullmatch(r"[A-Za-z0-9_$]+", n):
                    starts.append(i)
                    i = k
                    continue
            i += 1
        if len(starts) != self.count:
            raise ValueError(f"{self.name}: found {len(starts)} entries, header says {self.count}")
        self.entries = []
        for a, b in zip(starts, starts[1:] + [len(data)]):
            n, j = _pstr_at(data, a)
            t, _k = _pstr_at(data, j)
            self.entries.append({"name": n, "type": t, "raw": data[a:b]})

    def cues(self):
        return [e["name"] for e in self.entries if e["type"] == "cue"]

    def entry(self, name):
        return next((e for e in self.entries if e["name"] == name), None)

    def cue_track(self, cue):
        """Track a cue switches to: the name in its '($set track X)' expression."""
        e = self.entry(cue)
        if e is None:
            return None
        m = re.search(rb"\(\$set track ([A-Za-z0-9_]+)\)", e["raw"])
        if m:
            return m.group(1).decode()
        tracks = {x["name"] for x in self.entries if x["type"] == "music"}
        for i in range(len(e["raw"]) - 4):         # a cue that crossfades straight to a track
            n, _j = _pstr_at(e["raw"], i)
            if n in tracks and n != cue:
                return n
        return None

    def track_streams(self, track):
        e = self.entry(track)
        return [m.decode() for m in re.findall(rb"sounds\\music\\[A-Za-z0-9_ ]+", e["raw"])] if e else []

    def to_bytes(self):
        return (pstr(self.name) + self.head_mid + pstr(self.kind) + struct.pack(">I", len(self.entries)) +
                b"".join(e["raw"] for e in self.entries))


def rename_in(raw, old, new):
    """Replace every pstr equal to `old` (and the '($set track old)' expression) inside an entry's bytes."""
    raw = raw.replace(pstr(old), pstr(new))
    oe, ne = f"($set track {old})", f"($set track {new})"
    return raw.replace(pstr(oe), pstr(ne))


def import_cue(target, source, cue, new_cue, new_track):
    """Copy `cue` and its track from Music `source` into Music `target` as new_cue / new_track."""
    track = source.cue_track(cue)
    if track is None:
        raise KeyError(f"{source.name}: {cue} doesn't switch to a track")
    if target.entry(new_cue):
        return new_cue
    t_entry = source.entry(track)
    c_entry = source.entry(cue)
    nt = {"name": new_track, "type": t_entry["type"], "raw": rename_in(t_entry["raw"], track, new_track)}
    nc = {"name": new_cue, "type": "cue",
          "raw": rename_in(rename_in(c_entry["raw"], cue, new_cue), track, new_track)}
    target.entries += [nc, nt]
    return new_cue


def find_music(chunks, level):
    name = f"{level}_music"
    for c in chunks:
        if c[0] == SEQ and c[1][4:4 + len(name)].decode("latin-1").lower() == name.lower():
            return c
    return None


def level_music(sound_script_bytes, level):
    _h, chunks = load(sound_script_bytes)
    c = find_music(chunks, level)
    return Music(c[1]) if c else None


def imported_cue_name(src_level, cue):
    return f"{cue}__{src_level}"


def import_into_script(target_script, level, sources):
    """sources: [(src level, src script bytes, cue)]. Returns (new target script bytes, [imported cue names])."""
    head, chunks = load(target_script)
    c = find_music(chunks, level)
    if c is None:
        raise KeyError(f"{level} has no music set")
    tgt = Music(c[1])
    done = []
    for src_level, src_script, cue in sources:
        src = level_music(src_script, src_level)
        if src is None or src.entry(cue) is None:
            raise KeyError(f"{src_level} music has no {cue}")
        track = src.cue_track(cue)
        name = imported_cue_name(src_level, cue)
        import_cue(tgt, src, cue, name, f"{track}__{src_level}")
        done.append(name)
    c[1] = tgt.to_bytes()
    return dump(head, chunks), done


# -- music files (for previews) ----------------------------------------------------------------------
# Streams are sound1/2.rcf sound\rsd\<x>\<hash>.rsd, RSD6XMA (Xbox 360 XMA). Their header holds the source path
# "...\sounds\music\<name>.wav", which is how a cue's stream name ("sounds\music\<name>") finds its file.
def stream_index(archives):
    """{lower-case stream name without folder/extension: (archive key, entry name)} for every .rsd.
    archives: {archive key: Rcf}."""
    out = {}
    for key, R in archives.items():
        for e in R.entries:
            if not e.name.lower().endswith(".rsd"):
                continue
            head = R.read(e)[:512]
            m = re.search(rb"[\\/]([^\\/\x00]+)\.wav", head)
            if m:
                out.setdefault(m.group(1).decode("latin-1").lower(), (key, e.name))
    return out
