"""Custom levels: imported models played as brand-new levels (level list index 21, 22, ...).

Each custom level is a new level folder cloned from the game's SoundTest dev level (the only spare level with
compiled scripts), under its own name (Custom_<Name>). Verified in game on the Definitive Edition (RESEARCH 19-20):

  levels/<L>/*                      SoundTest's level files with its names replaced (streamgraph: room <L>_R1 and
                                    its box grown to the model; objectives: the level name; LevelPackages: room
                                    group, room package ref and level group). Spawn/props/sound/statics/
                                    cameraoverrides scripts are empty compiled chunks (the editor's objects are
                                    patched into them); objectives keeps SoundTest's SpawnPlayer objective, which
                                    puts Crash at PlayerSpawnPosition (an empty objectives crashes the level)
  package/<L>/<hash>.p3d            the room built from the model. The game finds a room's package by the Java
                                    string hash of its file name: hash("<L>_R1") (hashdictionary:
                                    package/SoundTest/SoundTest_R1.p3d -> b1facfd)
  levels/GlobalPackages.p3d         a global declaration of that package (type 14 "room": without it the level
                                    crashes at start) and a group <L> = {SoundTest's shared textures, the room};
                                    every level's local declaration indices then move up (renumbered)
  levels/leveldata.p3d              a new level entry (name, start room, group <L>, PlayerSpawnPosition)
  sound1.rcf sound/zscripts/packages.txt   a "<L>" block (the sound banks the level loads; copy of SoundTest's)
All of it is new archive entries or rebuilt files, so it is played from a rebuilt archive (--game).
"""
import math
import re
import struct

from . import build, lighting, luabc, luaedit, modelimport, music, p3d, roombuild, sky, songs, textbible

TEMPLATE = "SoundTest"
PREFIX = "Custom_"
SCRIPTS = ["spawn_normal", "spawn_reloadable", "props_normal", "props_reloadable", "sound_normal",
           "sound_reloadable", "statics", "cameraoverrides"]
LEVELDATA = "levels\\leveldata.p3d"
GLOBALPACKAGES = "levels\\GlobalPackages.p3d"
SOUND_PACKAGES = "sound1.rcf::sound/zscripts/packages.txt"
# Music: SoundTest has no music set, and the game-over screen plays the level's cue_game_over
# (Frontend.bfig GameOverScreen: PlayMusicTrack) - without one losing the last life crashes the game. A custom level
# gets a copy of a story level's <LEVEL>_music sequence (sound1.rcf sound/zscripts/<level>.p3d) as <L>_music.
MUSIC_FROM = "L1_E1"
MUSIC_LEVELS = ["L1_E1", "L1_E2", "L1_E3", "L1_E4", "L2_E1", "L2_E2", "L2_E4", "L3_E1", "L3_E1A", "L3_E1B", "L3_E2",
                "L3_E3", "L3_E4", "L4_E1", "L4_E2", "L4_E3", "L4_E4", "L5_E1", "L5_E2", "L5_E3"]


def music_path(level):
    return f"sound/zscripts/{level.lower()}.p3d"


SONG_PREFIX = "song:"


def start_cue(spec):
    """The cue the level starts with: spec["music_cue"] is "" (none), a cue of the level's music set, "<LEVEL>:<cue>"
    (another chapter's, copied into the set) or "song:<name>" (one of the level's own songs)."""
    cue = spec.get("music_cue", "cue_start")
    if not cue:
        return ""
    if cue.startswith(SONG_PREFIX):
        return songs.cue_name({"name": cue[len(SONG_PREFIX):]})
    if ":" in cue:
        lv, c = cue.split(":", 1)
        return music.imported_cue_name(lv, c)
    return cue


def level_music_script(read_sound, level, spec, added):
    """The custom level's sound script: its music set (a copy of a chapter's), plus the start cue from another
    chapter if chosen, plus a track + cue per song (their stand-in streams go into `added`)."""
    src = spec.get("music") or MUSIC_FROM
    script = music_script(read_sound(music_path(src)), src, level)
    cue = spec.get("music_cue", "")
    if cue and ":" in cue and not cue.startswith(SONG_PREFIX):
        lv, c = cue.split(":", 1)
        if lv != src:
            script, _ = music.import_into_script(script, level, [(lv, read_sound(music_path(lv)), c)])
    lst = []
    for song in spec.get("_songs", []):
        stream = songs.stream_name(song)
        data = songs.standin_rsd(stream, song["_samples"])
        added["sound1.rcf::" + songs.rsd_entry(stream).replace(B, "/")] = data
        lst.append(dict(song, _size=len(data)))
    if lst:
        script, _ = songs.add_to_script(script, level, read_sound(music_path(songs.TEMPLATE_LEVEL)), lst)
    return script


def music_script(src_bytes, src_level, level):
    """The custom level's sound script: only the source level's music sequence, renamed <level>_music."""
    head, chunks = music.load(src_bytes)
    c = music.find_music(chunks, src_level)
    if c is None:
        raise KeyError(f"{src_level} has no music set")
    m = music.Music(c[1])
    m.name = f"{level}_music"
    return music.dump(head, [[music.SEQ, m.to_bytes(), c[2]]])
ROOM_DECL = {"type_id": 14, "type": "room"}
B = "\\"


def jhash(s):
    """The game's package-name hash: Java's String.hashCode of the file name without extension, as hex."""
    h = 0
    for c in s.encode("latin-1"):
        h = (h * 31 + c) & 0xFFFFFFFF
    return f"{h:x}"


# Level name limits (tested in the DE): over 22 characters the game crashes while loading the level
# (sub_822D70F0 reads a null pointer), and the loading card's title key "Episode_<L>_Name" fits only 31
# characters - with a longer one the title shows "Invalid key: 0" (an 18-character id works, 19 doesn't).
# The editor keeps every level id within 18.
MAX_LEVEL_ID = 18
MAX_LEVELS = 19          # the game's list of levels has 40 places, 21 are its own


def level_id(name, taken=()):
    """'My arena 2' -> 'Custom_MyArena2' (unique among `taken`, case-insensitive, at most MAX_LEVEL_ID long)."""
    words = re.findall(r"[A-Za-z0-9]+", name or "") or ["Level"]
    base = PREFIX + "".join(w[:1].upper() + w[1:] for w in words)
    low = {t.lower() for t in taken}
    out, n = base[:MAX_LEVEL_ID], 2
    while out.lower() in low:
        out, n = base[:MAX_LEVEL_ID - len(str(n))] + str(n), n + 1
    return out


def room_name(level, k=1):
    return f"{level}_R{k}"


def room_path(level, k=1):
    return f"package{B}{level}{B}{jhash(room_name(level, k))}.p3d"


def room_ref(level, k=1):
    return f"{level}/{jhash(room_name(level, k))}"


def prefix(spec):
    slug = re.sub(r"[^a-z0-9]+", "", spec.get("name", "").lower())[:12] or "level"
    return f"cott_{slug}"


def load_model(spec):
    return modelimport.load(spec["model"], float(spec.get("scale", 1.0)))


def build_room(spec, scene=None):
    """(room package bytes, info) for a custom level spec {"name", "model", "scale", ...}: the first room only.
    info["bounds"] = (min xyz, max xyz) of the model in game space."""
    rooms, info = build_rooms(spec, scene)
    return rooms[0][0], info


def build_rooms(spec, scene=None, lights=(), **limits):
    """([(room package bytes, (xmin, zmin, xmax, zmax))], info) for a custom level: the model lit (cotlib.lighting:
    spec["lighting"] and the placed `lights`), then split into as many rooms as its size needs
    (roombuild.split_scene; one room each for collision under ROOM_COLLISION triangles).
    info: "bounds" (min xyz, max xyz), "rooms", "triangles", "collision_tris", "textures"."""
    scene = scene or load_model(spec)
    scene = lighting.light_scene(scene, spec.get("lighting"), lights,
                                 drawn=lambda m: modelimport.part_role(m) != modelimport.COLONLY)
    parts = roombuild.split_scene(scene, **limits)
    rooms, totals = [], {"triangles": 0, "collision_tris": 0, "textures": 0, "meshes": 0}
    for k, (part, box) in enumerate(parts, 1):
        root, info = roombuild.build_room(part, prefix(spec) + (f"_r{k}" if len(parts) > 1 else ""))
        rooms.append((p3d.dump(root), box))
        for key in totals:
            totals[key] += info.get(key, 0)
    totals["bounds"] = modelimport.bounds(scene)
    totals["rooms"] = len(rooms)
    return rooms, totals


def _ray_down(scene, x, z):
    """Highest point of the model's upward-facing collision triangles straight under (x, z), or None."""
    best = None
    for m in scene["meshes"]:
        if modelimport.part_role(m) == modelimport.NOCOL:
            continue                            # drawn only: Crash can't stand on it
        pos = m["pos"]
        for a, b, c in m["tris"]:
            pa, pb, pc = pos[a], pos[b], pos[c]
            ux, uz = pb[0] - pa[0], pb[2] - pa[2]
            vx, vz = pc[0] - pa[0], pc[2] - pa[2]
            ny = uz * vx - ux * vz              # y of (pb - pa) x (pc - pa)
            if ny <= 1e-9:
                continue                        # walls and undersides
            wx, wz = x - pa[0], z - pa[2]
            s = (wz * vx - wx * vz) / ny
            t = (uz * wx - ux * wz) / ny        # w = s*u + t*v solved in x/z (determinant -ny)
            if s < 0 or t < 0 or s + t > 1:
                continue
            y = pa[1] + s * (pb[1] - pa[1]) + t * (pc[1] - pa[1])
            if best is None or y > best:
                best = y
    return best


def default_spawn(scene):
    """A standing spot near the middle of the model: the floor under its centre, else the nearest floor."""
    lo, hi = modelimport.bounds(scene)
    cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
    y = _ray_down(scene, cx, cz)
    if y is not None:
        return [round(cx, 3), round(y + 1.0, 3), round(cz, 3)]
    best = None
    for m in scene["meshes"]:
        for a, b, c in m["tris"]:
            p = [(m["pos"][a][k] + m["pos"][b][k] + m["pos"][c][k]) / 3 for k in range(3)]
            y = _ray_down(scene, p[0], p[2])
            if y is None:
                continue
            d = math.hypot(p[0] - cx, p[2] - cz)
            if best is None or d < best[0]:
                best = (d, [round(p[0], 3), round(y + 1.0, 3), round(p[2], 3)])
    return best[1] if best else [round(cx, 3), round(hi[1] + 1.0, 3), round(cz, 3)]


# --------------------------------------------------------------------------------------------- level files
def blank_script(read):
    """A compiled Lua chunk that only returns (from one of the template level's own scripts)."""
    main = luabc.load(read(f"levels/{TEMPLATE}/ocean.blua"))
    main.code = [luabc.abc(luabc.OP["RETURN"], 0, 1, 0)]
    main.lineinfo = [0] if main.lineinfo else main.lineinfo
    main.protos, main.locvars = [], []
    return luabc.dump(main)


def _names(level):
    return {TEMPLATE: level, f"{TEMPLATE}_R1": room_name(level), f"{TEMPLATE}_R1.p3d": room_name(level) + ".p3d"}


def lua_rename(data, level):
    names = _names(level)
    main = luabc.load(data)
    stack = [main]
    while stack:
        p = stack.pop()
        p.consts = [names.get(c, c) if isinstance(c, str) else c for c in p.consts]
        stack += p.protos
    return luabc.dump(main)


def level_packages(data, level, n_rooms=1):
    """The template's LevelPackages with its one room entry made into rooms <L>_R1..n (each: the shared
    packages, its own room package, the level group)."""
    names = _names(level)
    root = p3d.load(data)
    kids = []
    for room in root.children:
        if room.id != build.ROOM:
            kids.append(room)
            continue
        for k in range(1, n_rooms + 1):
            r = p3d.Chunk.parse(room.serialize())
            name, end = p3d.read_pstr(r.data, 4)
            r.data = r.data[:4] + p3d.pack_pstr(room_name(level, k) if name == f"{TEMPLATE}_R1" else
                                                names.get(name, name)) + r.data[end:]
            for ch in r.children:
                ref, end = p3d.read_pstr(ch.data, 4)
                if ch.id == build.REF:         # the template's room package -> this room's; shared ones stay
                    new = room_ref(level, k) if ref == room_ref(TEMPLATE) else ref
                else:                          # the room's level group name
                    new = names.get(ref, ref)
                ch.data = ch.data[:4] + p3d.pack_pstr(new) + ch.data[end:]
            kids.append(r)
    root.children = kids
    return p3d.dump(root)


# the template room's streaming hull (streamgraph AddFace points): a box; these constants are its sides
_HULL = {"zmin": -74.40623474121094, "zmax": 388.0848083496094, "ymax": 98.24003601074219,
         "ymin": -98.24003601074219, "xmax": 105.5400161743164, "xmin": -105.5400161743164}
HULL_MARGIN = 30.0


def room_hulls(level, rooms, bounds):
    """[{"name", "lo", "hi"}]: each room's streaming box, its footprint cell (outer sides grown by HULL_MARGIN)
    over the whole height of the level (+ margin, and at least the template room's height)."""
    lo, hi = bounds
    x0, z0 = lo[0] - HULL_MARGIN, lo[2] - HULL_MARGIN
    x1, z1 = hi[0] + HULL_MARGIN, hi[2] + HULL_MARGIN
    y0, y1 = min(_HULL["ymin"], lo[1] - HULL_MARGIN), max(_HULL["ymax"], hi[1] + HULL_MARGIN)
    out = []
    e = 1e-3
    for k, (_room, box) in enumerate(rooms, 1):
        bx0, bz0, bx1, bz1 = box
        out.append({"name": room_name(level, k),
                    "lo": [x0 if bx0 <= lo[0] + e else bx0, y0, z0 if bz0 <= lo[2] + e else bz0],
                    "hi": [x1 if bx1 >= hi[0] - e else bx1, y1, z1 if bz1 >= hi[2] - e else bz1]})
    return out


def streamgraph_rooms(data, hulls):
    """The template's streamgraph rewritten for these rooms: per room AddRoom, a box hull (6 faces), its package
    (AddResource <room>.p3d), every other room as adjacent (the game keeps the current room and its adjacent
    rooms loaded: all of a custom level stays loaded and drawn), then the template room's own settings (size,
    fog, sky, ocean)."""
    main = luabc.load(data)
    code = main.code
    ret = len(code) - 1
    assert luabc.decode(code[ret])[0] == luabc.OP["RETURN"]

    def self_name(pc):
        op, a, b, c, *_ = luabc.decode(code[pc])
        return main.consts[c - luabc.MAXSTACK] if op == luabc.OP["SELF"] and c >= luabc.MAXSTACK else None
    start = next(pc for pc in range(ret) if self_name(pc) == "AddRoom")
    tail_from = next(pc for pc in range(start, ret) if self_name(pc) == "SetRoomSize")
    tail = code[tail_from:ret]
    line = main.lineinfo[start] if main.lineinfo else 0
    luaedit.delete(main, start, ret)
    e = luaedit.Emitter(main, base=1)
    for r in hulls:
        e.free_to(1)
        e.method(0, "AddRoom", [r["name"]], 1)            # R1 = room
        e.free_to(2)
        e.method(1, "AddHull", [6.0], 1)                   # R2 = hull
        e.free_to(3)
        (x0, y0, z0), (x1, y1, z1) = r["lo"], r["hi"]
        for n, p in (((0, 0, -1), (0, 0, z0)), ((0, 1, 0), (0, y1, 0)), ((0, 0, 1), (0, 0, z1)),
                     ((0, -1, 0), (0, y0, 0)), ((1, 0, 0), (x1, 0, 0)), ((-1, 0, 0), (x0, 0, 0))):
            v1 = e.vector(n)
            v2 = e.vector(p)
            e.method(2, "AddFace", [("reg", v1), ("reg", v2)])
            e.free_to(3)
        e.free_to(2)
        e.method(1, "AddResource", [r["name"] + ".p3d", ("global", "EManager_WORLD")])
        for other in hulls:
            if other is not r:
                e.method(1, "AddAdjacentRoom", [other["name"]])
        e.code += list(tail)                               # SetRoomSize .. ocean Activate (room in R1)
    luaedit.insert(main, start, e.code, line)
    main.maxstacksize = max(main.maxstacksize, e.max + 1)
    return luabc.dump(main)


def streamgraph(data, bounds):
    """The streamgraph with its room box grown to hold the model (+ a margin). The editor places props by
    this box (room_for_point) and the game streams the room by it."""
    lo, hi = bounds
    want = {"xmin": min(_HULL["xmin"], lo[0] - HULL_MARGIN), "xmax": max(_HULL["xmax"], hi[0] + HULL_MARGIN),
            "ymin": min(_HULL["ymin"], lo[1] - HULL_MARGIN), "ymax": max(_HULL["ymax"], hi[1] + HULL_MARGIN),
            "zmin": min(_HULL["zmin"], lo[2] - HULL_MARGIN), "zmax": max(_HULL["zmax"], hi[2] + HULL_MARGIN)}
    main = luabc.load(data)
    f32 = lambda v: struct.unpack("<f", struct.pack("<f", v))[0]  # noqa: E731
    for k, v in _HULL.items():
        i = next(i for i, c in enumerate(main.consts) if isinstance(c, float) and abs(c - f32(v)) < 1e-3)
        main.consts[i] = float(want[k])
    return luabc.dump(main)


def start_locator(level):
    return f"{level}_Start"


# Results screen (DO_GamePlayComplete): "MINION MASTER x/y", "SPYBOTS x/y", "COMBO KING x/y". The targets are set
# by DO_SetEndOfEpisodeValues(minions, spybots, combo) in each level's SpawnPlayer objective (L1_E1 65/3/15, L2_E1
# 20/3/15, L5_E3 35/3/35); the counts are the game's stats EStatInt_FODDERKILLED (minions defeated),
# EStatInt_SpecialProps (spybots: StateProps:global:sp_chamberBot props, each counted by its own objective) and
# EStatInt_LargestCombo. The story levels also show the minion counter and an announcement per target reached.
DEFAULT_MINIONS, DEFAULT_COMBO = 20, 15
SPYBOT_TEMPLATE = "StateProps:global:sp_chamberBot"
TOP_LINE = "CUSTOM LEVEL"
TITLE_PACKAGES = ["package\\1725c617.p3d", "package\\79290aaa.p3d", "package\\b4c85fe7.p3d"]


def targets(spec):
    """(minions, spybots, combo) for the results screen; spybots None = the number placed in the level."""
    sp = spec.get("spybots")
    return (int(spec.get("minions", DEFAULT_MINIONS)), int(sp if sp is not None else spec.get("_spybots_placed", 0)),
            int(spec.get("combo", DEFAULT_COMBO)))


def _stat(name):
    return [("global", "EStatClass_Current"), ("global", name)]


def level_objectives(data, level, kind, spec):
    """spawn_normal: a locator at the start. objectives: the start as the first checkpoint (otherwise Crash respawns
    where he died until he reaches one), the start music, the results screen targets and their counters."""
    spawn = spec.get("spawn") or [0.0, 1.0, 0.0]
    main = luabc.load(data)
    if kind == "spawn_normal":
        luaedit.append_locator(main, start_locator(level), list(spawn), [0.0, float(spec.get("spawn_yaw", 0.0)), 0.0])
        return luabc.dump(main)
    G, LT = ("global", "ECompareType_GREATER_THAN_EQUALS"), ("global", "ECompareType_LESSER_THAN")
    add = lambda name, steps: luaedit.append_objective(main, f"{level}_{name}", level, steps + [("Done", [])])  # noqa: E731
    # every objective ends with Done (registers it); without it nothing runs
    add("StartCheckpoint", [("WAIT_ObjectiveComplete", ["SpawnPlayer"]),
                            ("DO_SetPlayerResetPosition", [start_locator(level)])])
    cue = start_cue(spec)
    if cue:
        add("StartMusic", [("WAIT_ObjectiveComplete", ["SpawnPlayer"]), ("DO_StartMusic", [f"{level}_music", cue, False])])
    minions, spybots, combo = targets(spec)
    add("EpisodeValues", [("DO_SetEndOfEpisodeValues", [float(minions), float(spybots), float(combo)])])
    if minions > 0:
        add("MinionCounter", [("WAIT_StatIntDelta", _stat("EStatInt_FODDERKILLED") + [1.0, G]),
                              ("DO_DisplayFodderCounter", [("global", "EFodderCounterType_CHIRATTA"), 3.0]),
                              ("WAIT_StatIntValue", _stat("EStatInt_FODDERKILLED") + [float(minions), LT]),
                              ("DO_RestartCurrentObjective", [])])
        add("MinionMaster", [("WAIT_StatIntValue", _stat("EStatInt_FODDERKILLED") + [float(minions), G]),
                             ("DO_DisplayAnnouncement", ["InGame_Announcement_Minion", 3.0])])
    if spybots > 0:
        add("AllSpybots", [("WAIT_StatIntValue", _stat("EStatInt_SpecialProps") + [float(spybots), G]),
                           ("DO_DisplayAnnouncement", ["InGame_Announcement_Spybots", 3.0]),
                           ("DO_PlayFrontEndSound", [("global", "EObjectiveSound_2")])])
    if combo > 0:
        add("ComboKing", [("WAIT_StatIntValue", _stat("EStatInt_LargestCombo") + [float(combo), G]),
                          ("DO_DisplayAnnouncement", ["InGame_Announcement_Combo", 5.0])])
    return luabc.dump(main)


def title_texts(spec):
    """The loading card's two lines: the engine shows text keys Episode_<L> (top) and Episode_<L>_Name (title)."""
    lv = spec["level"]
    return {f"Episode_{lv}": spec.get("top_line") or TOP_LINE, f"Episode_{lv}_Name": spec.get("title") or spec["name"]}


# Camera (cameradata.p3d, the template's is empty): a list of camera zones, 0x5432104 {u32 count} > 0x5432103
# {u32 index} > three boxes of 8 corners (pstr name + 24 floats): I_ where the player is, C_ where the camera goes,
# L_ where it looks; the player's place in I_ maps to the same place in C_ and L_ (L5_E3: C_ = I_ moved 10 back
# and 6 up, L_ = I_ moved 4 up). Without any zone the game camera computes NaN as soon as it takes over from the
# Definitive Edition's free camera (Crash dying) and the game crashes; with the free camera off nothing works.
CAMERA_BACK, CAMERA_UP, LOOK_UP = 9.0, 5.0, 2.0


def _box(name, lo, hi):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    pts = [(x0, y0, z0), (x1, y0, z0), (x0, y1, z0), (x1, y1, z0), (x0, y1, z1), (x1, y1, z1), (x0, y0, z1), (x1, y0, z1)]
    return p3d.pack_pstr(name) + struct.pack("<24f", *[c for p in pts for c in p])


def cameradata(bounds):
    """One camera zone over the whole level: the camera follows Crash from behind (-Z) and above, looking +Z
    (the direction the level starts facing)."""
    lo = [bounds[0][0] - HULL_MARGIN, bounds[0][1] - 10.0, bounds[0][2] - HULL_MARGIN]
    hi = [bounds[1][0] + HULL_MARGIN, bounds[1][1] + 30.0, bounds[1][2] + HULL_MARGIN]
    move = lambda v, dy, dz: [v[0], v[1] + dy, v[2] + dz]  # noqa: E731
    seg = p3d.Chunk(0x5432103, struct.pack("<I", 0), [
        p3d.Chunk(0x5432100, _box("I_000Shape", lo, hi)),
        p3d.Chunk(0x5432101, _box("C_000Shape", move(lo, CAMERA_UP, -CAMERA_BACK), move(hi, CAMERA_UP, -CAMERA_BACK))),
        p3d.Chunk(0x5432102, _box("L_000Shape", move(lo, LOOK_UP, 0), move(hi, LOOK_UP, 0)))])
    root = p3d.Chunk(p3d.ROOT_ID, b"", [p3d.Chunk(0x5432104, struct.pack("<I", 1), [seg])])
    return p3d.dump(root)


SKY_DEFAULT = TEMPLATE            # SoundTest's stormy sky, what custom levels had before the setting
# levels with a sky of their own (levels/<L>/Skybox.p3d; sky.sky_levels lists them from the archive)
SKY_LEVELS = ["SoundTest", "L1_E1", "L1_E2", "L1_E3", "L1_E4", "L2_E1", "L2_E2", "L2_E4", "L3_E1", "L3_E1A",
              "L3_E1B", "L3_E2", "L3_E3", "L3_E4", "L4_E1", "L4_E2", "L4_E3", "L4_E4", "L5_E1", "L5_E2", "L5_E3",
              "CombatArena01", "AI_pathfind"]


def sky_package(read, spec, template_sky=None):
    """The custom level's Skybox.p3d: a sky built from a panorama ("sky_image", or a built "sky_file" from a .cott
    mod), else a copy of a level's own sky ("sky": a level name, default SoundTest's)."""
    if spec.get("sky_file"):
        with open(spec["sky_file"], "rb") as f:
            return f.read()
    if spec.get("sky_image"):
        with open(spec["sky_image"], "rb") as f:
            img = f.read()
        return sky.build(read, img, name=f"cott_sky_{spec['level'].lower()}",
                         turn=math.radians(float(spec.get("sky_turn", 0.0))))
    src = spec.get("sky") or SKY_DEFAULT
    data = read(f"levels/{src}/Skybox.p3d")
    return data if data is not None else template_sky


def level_folder(entries, read, level, bounds, blank, spec, hulls=None):
    """{archive path: bytes} of levels/<level>/ cloned from the template level. `entries` = archive names.
    hulls (room_hulls): the level's rooms; None = the one template room grown to the bounds."""
    out = {}
    pre = f"levels{B}{TEMPLATE}{B}".lower()
    for name in entries:
        if not name.lower().startswith(pre):
            continue
        fn = name.split(B)[-1]
        stem, ext = fn.rsplit(".", 1) if "." in fn else (fn, "")
        data = read(name.replace(B, "/"))
        if ext.lower() in ("lua", "blua"):
            data = blank if stem in SCRIPTS else lua_rename(data, level)
            if stem == "streamgraph":
                data = streamgraph_rooms(data, hulls) if hulls else streamgraph(data, bounds)
        elif fn == "LevelPackages.p3d":
            data = level_packages(data, level, len(hulls) if hulls else 1)
        elif fn == "cameradata.p3d":
            data = cameradata(bounds)
        elif fn.lower() == "skybox.p3d":
            data = sky_package(read, spec, data)
        out[f"levels{B}{level}{B}{fn}"] = data
    for s in SCRIPTS:
        for ext in (".lua", ".blua"):
            out.setdefault(f"levels{B}{level}{B}{s}{ext}", blank)
    for s in ("spawn_normal", "objectives"):
        for ext in (".lua", ".blua"):
            k = f"levels{B}{level}{B}{s}{ext}"
            out[k] = level_objectives(out[k], level, s, spec)
    return out


def add_level_entry(leveldata_bytes, level, spawn, start_room=None, yaw=0.0):
    """A new level-list entry (after the last one) cloned from the template's, for `level`. start_room: the
    room Crash starts in (the game won't finish loading if the spawn is outside it); default <L>_R1."""
    root = p3d.load(leveldata_bytes)
    names = _names(level)
    src = next(c for c in root.children if c.id == build.LEVEL_ID and p3d.read_pstr(c.data, 16)[0] == TEMPLATE)
    new = p3d.Chunk.parse(src.serialize())
    _n, o2 = p3d.read_pstr(new.data, 16)
    _s, o3 = p3d.read_pstr(new.data, o2)
    new.data = new.data[:16] + p3d.pack_pstr(level) + p3d.pack_pstr(start_room or room_name(level)) + new.data[o3:]
    kids = []
    for ch in new.children:
        if ch.id == 0x5500002:
            g, end = p3d.read_pstr(ch.data, 4)
            if g.endswith("_preloading"):
                continue                       # SoundTest_preloading: loads SoundTest's room
            ch.data = ch.data[:4] + p3d.pack_pstr(names.get(g, g)) + ch.data[end:]
        elif ch.id == 0x5500003:
            nm, end = p3d.read_pstr(ch.data, 4)
            if nm == "PlayerSpawnPosition":
                ch.data = ch.data[:end] + struct.pack("<6f", *spawn, 0.0, float(yaw), 0.0) + ch.data[end + 24:]
            elif nm in names:
                ch.data = ch.data[:4] + p3d.pack_pstr(names[nm]) + ch.data[end:]
        kids.append(ch)
    new.children = kids
    root.children.append(new)
    return p3d.dump(root)


def start_room(hulls, spawn):
    """The room whose box holds the spawn point (the nearest one when it's outside all of them)."""
    def dist(h):
        return sum(max(h["lo"][i] - spawn[i], 0, spawn[i] - h["hi"][i]) ** 2 for i in (0, 2))
    return min(hulls, key=dist)["name"]


def add_sound_block(packages_txt, level):
    """sound/zscripts/packages.txt: a "<level>" block copied from the template's (its sound banks), with the
    level's own sound script (its music) first, like the story levels."""
    text = packages_txt.decode("latin-1")
    i = text.find(f'"{TEMPLATE}"')
    j = text.find("[", i)
    depth, k = 0, j
    while True:
        if text[k] == "[":
            depth += 1
        elif text[k] == "]":
            depth -= 1
            if depth == 0:
                break
        k += 1
    block = text[i:k + 1].replace(f'"{TEMPLATE}"', f'"{level}"', 1)
    f = block.find('"Files"')
    f = block.find("[", f) + 1
    block = block[:f] + f'\n\t\t    "zscripts/{level.lower()}.p3d"' + block[f:]
    return (text[:k + 1] + "\n\t" + block + text[k + 1:]).encode("latin-1")


def files(entries, read, read_sound, levels):
    """-> (replaced {archive path: bytes}, added {archive path: bytes}) for every custom level.
    entries: the original default.rcf entry names; read(path) / read_sound(path) read the original default.rcf /
    sound1.rcf; levels: [(spec with "level" and "spawn", rooms, bounds)], rooms = room package bytes (one
    room) or [(bytes, (xmin, zmin, xmax, zmax))] (build_rooms)."""
    added = {}
    ld = read("levels/leveldata.p3d")
    gp = read("levels/GlobalPackages.p3d")
    pk = read_sound("sound/zscripts/packages.txt")
    blank = blank_script(read)
    shared = build.read_groups(gp).get(TEMPLATE, [])
    groups, decl_types = {}, {}
    for spec, rooms, bounds in levels:
        lv = spec["level"]
        src = spec.get("music") or MUSIC_FROM
        if isinstance(rooms, (bytes, bytearray)):
            rooms = [(rooms, None)]
        hulls = room_hulls(lv, rooms, bounds) if len(rooms) > 1 else None
        added.update(level_folder(entries, read, lv, bounds, blank, spec, hulls))
        added["sound1.rcf::" + music_path(lv)] = level_music_script(read_sound, lv, spec, added)
        for k, (room, _box) in enumerate(rooms, 1):
            added[room_path(lv, k)] = room
            decl_types[room_ref(lv, k)] = ROOM_DECL
        spawn = spec.get("spawn") or [0.0, 1.0, 0.0]
        start = start_room(hulls, spawn) if hulls else None
        ld = add_level_entry(ld, lv, spawn, start, float(spec.get("spawn_yaw", 0.0)))
        pk = add_sound_block(pk, lv)
        groups[lv] = list(shared) + [room_ref(lv, k) for k in range(1, len(rooms) + 1)]
    replaced = {LEVELDATA: ld, SOUND_PACKAGES: pk}
    texts = {}
    for spec, _room, _b in levels:
        texts.update(title_texts(spec))
    for path in TITLE_PACKAGES:                # the loading card (GameLoad_Loading.pag) reads these bibles
        replaced[path] = textbible.set_strings(read(path.replace(B, "/")), texts)
    if groups:
        gp, n_new, grefs = build.add_template_groups(gp, groups, decl_types)
        replaced[GLOBALPACKAGES] = gp
        if n_new:
            first = build.next_global_index(gp)
            pre = "levels" + B
            for name in entries:
                if name.lower().startswith(pre.lower()) and name.endswith(B + "LevelPackages.p3d"):
                    old = read(name.replace(B, "/"))
                    new = build.renumber_level_declarations(old, first, grefs)
                    if new != old:             # only levels with local declarations change
                        replaced[name] = new
            for name in list(added):
                if name.endswith(B + "LevelPackages.p3d"):
                    added[name] = build.renumber_level_declarations(added[name], first, grefs)
    return replaced, added
