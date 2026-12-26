"""Export: build a runnable, modified copy of the game from the read-only original files.

    Data/Original/   untouched files extracted from the ISO (read-only attribute set)
    Data/Export/game default.xex + every other file hardlinked (or copied) from Original,
                     except default.rcf which is rebuilt with replacements.

Nothing here ever writes into Data/Original. Hardlinked files are only ever *replaced* (new inode), never
opened for writing.
"""
import os
import shutil
import struct

from . import p3d, rcf

LOCATOR_ID = 0x05500003
LEVEL_ID = 0x05500001


def _same_volume_link(src, dst):
    try:
        os.link(src, dst)
        return "link"
    except OSError:
        shutil.copy2(src, dst)
        return "copy"


def prepare_game_dir(original_dir, game_dir, log=print):
    """Mirror Original into game_dir (hardlinks), skipping default.rcf which export() writes."""
    os.makedirs(game_dir, exist_ok=True)
    for root, _dirs, files in os.walk(original_dir):
        rel = os.path.relpath(root, original_dir)
        out_root = os.path.join(game_dir, rel) if rel != "." else game_dir
        os.makedirs(out_root, exist_ok=True)
        for fn in files:
            if rel == "." and fn.lower() == "default.rcf":
                continue
            src, dst = os.path.join(root, fn), os.path.join(out_root, fn)
            if os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src):
                continue
            if fn.lower() == "default.xex":
                shutil.copy2(src, dst)
                os.chmod(dst, 0o666)
                log(f"copied {fn}")
            else:
                log(f"{_same_volume_link(src, dst)} {os.path.join(rel, fn)}")


def export(original_dir, game_dir, replacements, log=print, additions=None):
    """replacements: {path inside default.rcf: bytes}; paths written as "other.rcf::path" go to that archive.
    additions: {path: bytes} of NEW default.rcf entries (custom levels; run with the Definitive Edition's --game).
    Every touched archive is rebuilt into game_dir; untouched ones stay hardlinked to the originals."""
    by_archive = {"default.rcf": {}}
    for key, data in replacements.items():
        arc, _, path = key.rpartition("::") if "::" in key else ("default.rcf", "", key)
        by_archive.setdefault(arc, {})[path] = data
    adds_by = {}
    for key, data in (additions or {}).items():
        arc, _, path = key.rpartition("::") if "::" in key else ("default.rcf", "", key)
        adds_by.setdefault(arc, {})[path.replace("/", "\\")] = data
        by_archive.setdefault(arc, {})
    prepare_game_dir(original_dir, game_dir, log)
    for arc, repl in by_archive.items():
        dst = os.path.join(game_dir, arc)
        if arc != "default.rcf" and not repl:
            continue
        if arc != "default.rcf" and os.path.exists(dst):
            os.remove(dst)            # drop the hardlink first; the original is never opened for writing
        adds = adds_by.get(arc) or None
        rcf.rebuild(os.path.join(original_dir, arc), dst, repl, additions=adds)
        log(f"rebuilt {arc} with {len(repl)} replaced file(s)" + (f" and {len(adds)} new one(s)" if adds else ""))
    # archives a previous export modified but this one doesn't: restore the hardlink to the original
    for arc in os.listdir(original_dir):
        if arc.lower().endswith(".rcf") and arc not in by_archive:
            dst, src = os.path.join(game_dir, arc), os.path.join(original_dir, arc)
            if os.path.exists(dst) and not os.path.samefile(dst, src):
                os.remove(dst)
                _same_volume_link(src, dst)
    return os.path.join(game_dir, "default.rcf")


def add_level_sound_banks(packages_txt, level, banks, at_end=False):
    """sound/zscripts/packages.txt ("Text Tree V1") lists the character sound banks each level loads.
    A character whose bank isn't listed crashes the game when it spawns (null dialogue lookup).
    Inserts '"zscripts/<bank>"' lines into the level's "Files" block."""
    text = packages_txt.decode("latin-1")
    key = f'"{level}"'
    i = text.find(key)
    if i < 0:
        raise KeyError(f"{level} not in sound packages.txt")
    files = text.find('"Files"', i)
    open_b = text.find("[", files)
    close_b = text.find("]", open_b)
    block = text[open_b:close_b]
    add = [b for b in banks if f"zscripts/{b}".lower() not in block.lower()]
    if not add:
        return packages_txt, []
    nl = text.rfind("\n", open_b, close_b) + 1 if at_end else text.find("\n", open_b) + 1
    ins = "".join(f'\t\t    "zscripts/{b}"\r\n' if "\r\n" in text else f'\t\t    "zscripts/{b}"\n' for b in add)
    return (text[:nl] + ins + text[nl:]).encode("latin-1"), add


# -- leveldata.p3d -------------------------------------------------------------------------------


def read_level_locators(leveldata_bytes):
    """{level: {locator name: (pos[3], rot[3], scale[3])}}"""
    root = p3d.load(leveldata_bytes)
    out = {}
    for lvl in root.children:
        if lvl.id != LEVEL_ID:
            continue
        name, _ = p3d.read_pstr(lvl.data, 16)  # u32 ver, u32 ?, u32 nLocators, u32 flag, name, start room
        locs = {}
        for c in lvl.children:
            if c.id == LOCATOR_ID:
                ln, o = p3d.read_pstr(c.data, 4)
                f = struct.unpack_from("<9f", c.data, o)
                locs[ln] = (list(f[0:3]), list(f[3:6]), list(f[6:9]))
        out[name] = locs
    return out


# -- package lists (GlobalPackages.p3d / levels/<L>/LevelPackages.p3d) --------------------------------
# D8532100 declaration: u32 0, u32 index, pstr ref, u32 typeId, pstr typeName
#   (GlobalPackages uses indices 0..953; each level declares its extras from 954 upward)
# D8532102 room group:  u32 0, pstr room name; children D8532101 refs {u32 0, pstr ref} + D8532103 level ref
DECL, REF, ROOM = 0xD8532100, 0xD8532101, 0xD8532102


def package_ref(archive_path):
    """'package\\L1_E1\\78c4c2be.p3d' -> 'L1_E1/78c4c2be'; 'fx\\1df9e18b.p3d' -> '1df9e18b'."""
    parts = archive_path.replace("/", "\\").split("\\")
    stem = parts[-1].rsplit(".", 1)[0]
    return "/".join(parts[1:-1] + [stem]) if len(parts) > 2 else stem


def read_declarations(pkg_bytes):
    out = {}
    for c in p3d.load(pkg_bytes).children:
        if c.id == DECL:
            idx = struct.unpack_from("<I", c.data, 4)[0]
            ref, o = p3d.read_pstr(c.data, 8)
            tid = struct.unpack_from("<I", c.data, o)[0]
            tname = p3d.read_pstr(c.data, o + 4)[0]
            out[ref] = {"index": idx, "type_id": tid, "type": tname}
    return out


def read_room_refs(pkg_bytes):
    rooms = {}
    for c in p3d.load(pkg_bytes).children:
        if c.id == ROOM:
            rooms[p3d.read_pstr(c.data, 4)[0]] = [p3d.read_pstr(ch.data, 4)[0] for ch in c.children if ch.id == REF]
    return rooms


def ensure_room_packages(level_pkg_bytes, room, refs, global_decls, decl_templates=None):
    """Make `room` load every ref in `refs`, declaring refs the level/global lists don't know yet.
    decl_templates: {ref: {"type_id", "type"}} for new declarations (default joined_assets / 9)."""
    root = p3d.load(level_pkg_bytes)
    local = read_declarations(level_pkg_bytes)
    next_idx = max([954] + [d["index"] + 1 for d in list(local.values()) + list(global_decls.values())])
    group = next((c for c in root.children if c.id == ROOM and p3d.read_pstr(c.data, 4)[0] == room), None)
    if group is None:
        raise KeyError(f"room {room} not in LevelPackages")
    have = {p3d.read_pstr(ch.data, 4)[0] for ch in group.children if ch.id == REF}
    added = []
    for ref in refs:
        if ref not in global_decls and ref not in local:
            t = (decl_templates or {}).get(ref, {"type_id": 9, "type": "joined_assets"})
            data = struct.pack("<II", 0, next_idx) + p3d.pack_pstr(ref) + struct.pack("<I", t["type_id"]) + p3d.pack_pstr(t["type"])
            # declarations come first in the file: insert after the last existing one
            pos = max([i for i, c in enumerate(root.children) if c.id == DECL] + [-1]) + 1
            root.children.insert(pos, p3d.Chunk(DECL, data))
            local[ref] = {"index": next_idx, **t}
            next_idx += 1
        if ref not in have:
            pos = next((i for i, ch in enumerate(group.children) if ch.id != REF), len(group.children))
            group.children.insert(pos, p3d.Chunk(REF, struct.pack("<I", 0) + p3d.pack_pstr(ref)))
            have.add(ref)
            added.append(ref)
    if added:
        # group header: u32 0, pstr room, u32 refCount, u32, u32 - the loader trusts refCount
        # (verified: equals the number of D8532101 children in all 4758 original groups)
        _, o = p3d.read_pstr(group.data, 4)
        d = bytearray(group.data)
        struct.pack_into("<I", d, o, sum(1 for ch in group.children if ch.id == REF))
        group.data = bytes(d)
    return p3d.dump(root), added


def read_groups(pkg_bytes):
    """{group name: [refs]} for every D8532102 group (rooms in LevelPackages, templates/levels in Global)."""
    return read_room_refs(pkg_bytes)


def add_template_groups(global_bytes, groups, decl_types=None):
    """Make templates loadable anywhere: GlobalPackages groups named after a template list the packages the
    engine loads when that template is instantiated (e.g. 'StateProps:global:sp_crateLarge').
    groups: {template: [refs]}. Refs not declared globally get new global declarations.
    Returns (new bytes, number of declarations added) - level-local indices must then be shifted by that."""
    root = p3d.load(global_bytes)
    decls = read_declarations(global_bytes)
    existing = {p3d.read_pstr(c.data, 4)[0] for c in root.children if c.id == ROOM}
    # group header after the name: u32 refCount, u32 subgroupCount (D8532103 children), u32 0
    # (template groups such as 'StateProps:global:sp_crateLarge' have no subgroups)
    tail = struct.pack("<II", 0, 0)
    next_idx = max(d["index"] for d in decls.values()) + 1
    n_new = 0
    for tpl, refs in groups.items():
        if tpl in existing:
            continue
        for ref in refs:
            if ref not in decls:
                t = (decl_types or {}).get(ref, {"type_id": 9, "type": "joined_assets"})
                data = struct.pack("<II", 0, next_idx) + p3d.pack_pstr(ref) + struct.pack("<I", t["type_id"]) + p3d.pack_pstr(t["type"])
                pos = max(i for i, c in enumerate(root.children) if c.id == DECL) + 1
                root.children.insert(pos, p3d.Chunk(DECL, data))
                decls[ref] = {"index": next_idx, **t}
                next_idx += 1
                n_new += 1
        g = p3d.Chunk(ROOM, struct.pack("<I", 0) + p3d.pack_pstr(tpl) + struct.pack("<I", len(refs)) + tail,
                      [p3d.Chunk(REF, struct.pack("<I", 0) + p3d.pack_pstr(r)) for r in refs])
        root.children.append(g)
        existing.add(tpl)
    return p3d.dump(root), n_new, set(decls)


def next_global_index(global_bytes):
    """First free declaration index after GlobalPackages' own (954 in the original game; more with custom levels)."""
    return max(d["index"] for d in read_declarations(global_bytes).values()) + 1


def renumber_level_declarations(level_pkg_bytes, first_index, global_refs):
    """Level-local declarations continue the global numbering. After adding global declarations, renumber
    them from `first_index` and drop local declarations of refs that are now declared globally."""
    root = p3d.load(level_pkg_bytes)
    out, idx = [], first_index
    for c in root.children:
        if c.id == DECL:
            ref, _ = p3d.read_pstr(c.data, 8)
            if ref in global_refs:
                continue
            d = bytearray(c.data)
            struct.pack_into("<I", d, 4, idx)
            c.data = bytes(d)
            idx += 1
        out.append(c)
    root.children = out
    return p3d.dump(root)


def level_start_room(leveldata_bytes, level):
    for lvl in p3d.load(leveldata_bytes).children:
        if lvl.id == LEVEL_ID and p3d.read_pstr(lvl.data, 16)[0] == level:
            _, o = p3d.read_pstr(lvl.data, 16)
            return p3d.read_pstr(lvl.data, o)[0]
    return None


def set_level_start_room(leveldata_bytes, level, room):
    """LEVEL chunk data: u32 ver, u32 ?, u32 nLocators, u32 flag, pstr name, pstr start room (the room streamed
    in before the player spawns). Rewrites the start room string; chunk sizes are recomputed on dump."""
    root = p3d.load(leveldata_bytes)
    for lvl in root.children:
        if lvl.id == LEVEL_ID and p3d.read_pstr(lvl.data, 16)[0] == level:
            _, o = p3d.read_pstr(lvl.data, 16)
            _, end = p3d.read_pstr(lvl.data, o)
            lvl.data = lvl.data[:o] + p3d.pack_pstr(room) + lvl.data[end:]
            return p3d.dump(root)
    raise KeyError(f"level {level} not found in leveldata.p3d")


def set_level_locator(leveldata_bytes, level, locator, position=None, rotation=None):
    root = p3d.load(leveldata_bytes)
    for lvl in root.children:
        if lvl.id != LEVEL_ID or p3d.read_pstr(lvl.data, 16)[0] != level:
            continue
        for c in lvl.children:
            if c.id == LOCATOR_ID and p3d.read_pstr(c.data, 4)[0] == locator:
                _, o = p3d.read_pstr(c.data, 4)
                d = bytearray(c.data)
                if position is not None:
                    struct.pack_into("<3f", d, o, *position)
                if rotation is not None:
                    struct.pack_into("<3f", d, o + 12, *rotation)
                c.data = bytes(d)
                return p3d.dump(root)
    raise KeyError(f"{level}/{locator} not found in leveldata.p3d")
