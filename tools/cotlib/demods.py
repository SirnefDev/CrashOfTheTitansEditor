"""The Definitive Edition's built-in mods (e.g. remaster_full, the HD remaster) and the editor's changes.

The runtime loads mod folders in order and the first mod that replaces an archive entry wins (runtime/fs/vfs.cpp,
rcf_overlay.cpp): the editor's own mod (--mods) comes first, the built-in ones (<install>/CrashRecomp/data/<x>/mods/
<name>) after it. A built-in mod replaces whole files, so an entry the editor changed in the archive it rebuilds is
not what the game reads when a built-in mod also replaces it: remaster_full replaces most character packages (e.g.
Parafox's package/e387b81a.p3d), and a custom titan's model copy / skin palettes added to the archive's copy were
gone, which crashed the game when the titan spawned (verified in game 2026-12-01, a Parafox copy with a custom skin).

So such an entry is rebuilt on top of the built-in mod's version (rebase: the chunks the editor left as they were
come from the mod, the ones it added or changed from the editor) and goes into the editor's own mod, which wins.
"""
import glob
import os

from . import p3d


def builtin_mods(de_dir):
    """Mod roots of the runtime's built-in mods (the ones holding archive replacements)."""
    base = os.path.join(de_dir or "", "CrashRecomp", "data")
    return sorted(d for d in glob.glob(os.path.join(base, "*", "mods", "*")) if os.path.isdir(os.path.join(d, "rcf")))


def replacement(de_dir, key):
    """The file a built-in mod reads in place of archive entry `key` ("path" = default.rcf, "arc::path"), or None."""
    arc, path = key.split("::", 1) if "::" in key else ("default.rcf", key)
    parts = path.replace("\\", "/").split("/")
    for mod in builtin_mods(de_dir):
        folder = os.path.join(mod, "rcf", arc.rsplit(".", 1)[0])
        f = _find_nocase(folder, parts)
        if f:
            return f
    return None


def _find_nocase(folder, parts):
    cur = folder
    for p in parts:
        if not os.path.isdir(cur):
            return None
        hit = next((n for n in os.listdir(cur) if n.lower() == p.lower()), None)
        if hit is None:
            return None
        cur = os.path.join(cur, hit)
    return cur if os.path.isfile(cur) else None


def _keys(chunks):
    """(id, name, n-th of that id+name) per chunk: how chunks match across versions of a package."""
    seen, out = {}, []
    for c in chunks:
        try:
            name = p3d.read_pstr(c.data, 0)[0] if c.data else None
        except Exception:  # noqa: BLE001 - unnamed chunk
            name = None
        k = (c.id, name)
        seen[k] = seen.get(k, 0) + 1
        out.append((c.id, name, seen[k]))
    return out


def rebase(original, ours, theirs):
    """`ours` (the editor's change of `original`) redone on top of `theirs` (a built-in mod's version of it): a
    top-level chunk the editor didn't change is taken from theirs, one it added or changed from ours. Chunks only
    theirs has are kept (at the end). Not a Pure3D file: ours."""
    try:
        ro, ru, rt = p3d.load(original), p3d.load(ours), p3d.load(theirs)
    except ValueError:
        return ours
    orig = {k: c.serialize() for k, c in zip(_keys(ro.children), ro.children)}
    their = dict(zip(_keys(rt.children), rt.children))
    out, used = [], set()
    for k, c in zip(_keys(ru.children), ru.children):
        if k in their and orig.get(k) == c.serialize():
            out.append(their[k])
            used.add(k)
        else:
            out.append(c)
            used.add(k)
    out += [c for k, c in their.items() if k not in used and k not in orig]
    ro.children = out
    return p3d.dump(ro)


def apply(de_dir, repl, read_original, log=print):
    """{key: data} of the replacements a built-in mod also replaces, rebased on the mod's version."""
    out = {}
    for key, data in repl.items():
        f = replacement(de_dir, key)
        if not f:
            continue
        orig = read_original(key)
        if orig is None or orig == data:
            continue
        with open(f, "rb") as fh:
            theirs = fh.read()
        out[key] = rebase(orig, data, theirs)
    if out:
        log(f"{len(out)} changed file(s) built on the Definitive Edition's own mod version: {sorted(out)[:6]}")
    return out


# -- the HD remaster's broken skin palettes ---------------------------------------------------------------------------
# remaster_full redraws the titans' 256-colour skin textures at twice the size with new colour indices, and rebuilds each
# skin palette for them: new slot i gets the original palette's colour of the original slot that most of slot i's
# pixels come from (checked: that rebuilds almost every palette of every titan exactly). A few came out wrong -
# Scorporilla's normal_A (nearly black body) and jacked_A (red noise for tattoos), Battler's jacked_C - and a titan
# spawned with that skin variant looks broken (seen in game 2026-12-03, Scorporilla in a custom level). The editor
# rebuilds those palettes the same way, into its own mod (which the game reads first).
import json
import struct

PALETTE_ID = 0x19006
PALETTE_FIX_LIMIT = 15.0          # mean colour difference (0-255) above which a palette is taken as broken (good: 0-5)


def _palette_prediction(original, theirs):
    """(base texture, {palette name: (rebuilt BGRA bytes, difference from the mod's)}) or None."""
    import numpy as np
    from . import titans
    otex, rtex = titans.indexed_textures(original), titans.indexed_textures(theirs)
    opal, rpal = titans.palettes(original), titans.palettes(theirs)
    names = {n.lower() for n in rpal}
    base = [n for n in rtex if n.lower() in names and n in otex]
    if len(base) != 1:
        return None
    b = base[0]
    w0, h0, i0, _ = otex[b]
    w1, h1, i1, _ = rtex[b]
    if len(i0) < w0 * h0 or len(i1) < w1 * h1:
        return None
    a0 = np.frombuffer(i0, np.uint8)[:w0 * h0].reshape(h0, w0)
    a1 = np.frombuffer(i1, np.uint8)[:w1 * h1].reshape(h1, w1)
    src = a0[(np.arange(h1) * h0) // h1][:, (np.arange(w1) * w0) // w1]
    counts = np.bincount(a1.astype(np.int64).ravel() * 256 + src.astype(np.int64).ravel(),
                         minlength=65536).reshape(256, 256)
    used, mode = counts.sum(1), counts.argmax(1)
    # only the base texture's own skin palettes ("scorporilla_normal_A" for scorporilla_normal.bmp): a package can
    # hold palettes of other textures (Crash: his face, the spin blur), which this mapping doesn't describe
    stem = b.lower().rsplit(".", 1)[0].split("_normal")[0] + "_"
    out = {}
    for n, pal in rpal.items():
        if n not in opal or len(pal) != 1024 or len(opal[n]) != 1024 or not n.lower().startswith(stem):
            continue
        o = np.frombuffer(opal[n], np.uint8).reshape(256, 4)
        r = np.frombuffer(pal, np.uint8).reshape(256, 4)
        pred = o[mode].copy()
        pred[used == 0] = r[used == 0]                 # slots no pixel uses: as the mod has them
        diff = np.abs(pred[:, :3].astype(np.int32) - r[:, :3].astype(np.int32)).mean(1)
        out[n] = (pred.tobytes(), float((diff * used).sum() / max(1, used.sum())))
    return b, out


def fix_palettes(original, theirs):
    """The mod's package with its broken skin palettes rebuilt, or None when none is broken."""
    from . import p3d
    pr = _palette_prediction(original, theirs)
    if pr is None:
        return None
    # the base palette (named as the texture) must come out right, or the mapping doesn't fit this package (Crash's
    # costumes: the remaster rearranged those textures) and nothing is touched
    base = next((d for n, (_x, d) in pr[1].items() if n.lower() == pr[0].lower()), None)
    if base is None or base > PALETTE_FIX_LIMIT:
        return None
    bad = {n: data for n, (data, d) in pr[1].items() if d > PALETTE_FIX_LIMIT}
    if not bad:
        return None
    root = p3d.load(theirs)
    for c in root.children:
        if c.id == PALETTE_ID and c.children and p3d.read_pstr(c.data, 0)[0] in bad:
            c.children[0].data = bad[p3d.read_pstr(c.data, 0)[0]]
    return p3d.dump(root)


def broken_palette_packages(de_dir, read_original, cache_file=None):
    """Archive keys ("package/x.p3d") of the built-in mods' packages whose skin palettes are broken. Scanning reads
    every replaced package that holds palettes (a few seconds), so the answer is cached by the files' size and time."""
    cache = {}
    if cache_file and os.path.isfile(cache_file):
        try:
            cache = json.load(open(cache_file, encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}
    out, changed = [], False
    pal_tag = struct.pack("<I", PALETTE_ID)
    for mod in builtin_mods(de_dir):
        folder = os.path.join(mod, "rcf", "default", "package")
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            f = os.path.join(folder, name)
            if not os.path.isfile(f) or not name.lower().endswith(".p3d"):
                continue
            st = os.stat(f)
            stamp = f"{st.st_size}:{int(st.st_mtime)}"
            key = "package/" + name
            hit = cache.get(f)
            if hit is None or hit.get("stamp") != stamp:
                with open(f, "rb") as fh:
                    theirs = fh.read()
                broken = False
                if pal_tag in theirs:
                    orig = read_original(key)
                    if orig is not None:
                        try:
                            broken = fix_palettes(orig, theirs) is not None
                        except (ValueError, struct.error):
                            broken = False
                hit = cache[f] = {"stamp": stamp, "broken": broken}
                changed = True
            if hit["broken"] and key not in out:
                out.append(key)
    if changed and cache_file:
        os.makedirs(os.path.dirname(cache_file), exist_ok=True)
        json.dump(cache, open(cache_file, "w", encoding="utf-8"))
    return out


def palette_fixes(de_dir, repl, read_original, cache_file=None, log=print):
    """{key: data}: the built-in mods' packages with broken skin palettes, rebuilt (on top of the editor's own change
    of them when `repl` already has one)."""
    out = {}
    # the archives name their entries with "\\": the editor's change of a package must be found either way, or it is lost
    ours = {k.replace("\\", "/").lower(): k for k in repl}
    for key in broken_palette_packages(de_dir, read_original, cache_file):
        key = ours.get(key.lower(), key)
        base = repl.get(key)
        if base is None:
            f = replacement(de_dir, key)
            if not f:
                continue
            with open(f, "rb") as fh:
                base = fh.read()
        fixed = fix_palettes(read_original(key), base)
        if fixed is not None:
            out[key] = fixed
    if out:
        log(f"fixed the HD remaster's broken skin palettes in {sorted(out)}")
    return out
