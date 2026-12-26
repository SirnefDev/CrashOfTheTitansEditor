"""Crash of the Titans level model: read a level's scripts into editor objects and write edits back.

Sources (all inside default.rcf, levels/<LEVEL>/):
  spawn_normal.lua     trigger volumes (newActor TriggerVolumeBox) + world locators (enemy/collectable spawn points)
  props_normal.lua     props/collectables (InstantiateActorFromTemplate), death volumes, locators, paths, rails
  props_reloadable.lua props that respawn on checkpoint reload
  sound_normal.lua     ambient sounds and their trigger volumes
  objectives.lua       gameplay script: DO_SpawnEnemy / DO_SpawnCollectable reference locators by name
Every script exists as .lua and .blua with identical structure; edits are applied to both.

Editing strategy: never recompile. Each editable number is traced to the LOADK instruction that produced it,
and an edit retargets that LOADK at a (new) constant. Everything else in the chunk stays byte-identical.
"""
import struct
from collections import defaultdict

from . import luabc as L
from .recorder import Recorder, Vec, Stub, fmt
from .luavm import Table, Closure

LEVEL_SCRIPTS = ["spawn_normal", "spawn_reloadable", "props_normal", "props_reloadable", "sound_normal", "objectives"]
SCRIPT_EXTS = [".lua", ".blua"]


def _num_origin(o):
    return list(o[1:3]) if o and o[0] == "k" else None


def _vec_json(v):
    if not isinstance(v, Vec):
        return None
    return {"v": v.tolist(), "src": [_num_origin(o) for o in v.origins]}


def _val_json(v):
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, float):
        return v
    if isinstance(v, Vec):
        return {"vec": v.tolist()}
    if isinstance(v, Stub):
        return {"enum": v.path}
    if isinstance(v, Table):
        return {"table": {str(k): _val_json(x) for k, x in v.hash.items()}}
    if isinstance(v, Closure):
        return {"function": v.pid}
    return repr(v)


def dfs_protos(p, out=None):
    out = [] if out is None else out
    out.append(p)
    for s in p.protos:
        dfs_protos(s, out)
    return out


def record(data):
    proto = L.load(data)
    rec = Recorder()
    for i, pr in enumerate(dfs_protos(proto)):   # deterministic proto ids = DFS order
        rec.vm.proto_ids[id(pr)] = i
    rec.run(proto)
    return proto, rec


def behaviour_writes(ev):
    """Collect behaviour property writes made by an actor's init closure: {behaviour: {key: value}}."""
    out = defaultdict(dict)
    srcs = defaultdict(dict)
    for sub in ev.children:
        if sub.path.endswith(":GetBehaviourByName") and sub.args:
            bname = sub.args[0]
            for _p, key, val, origin in sub.writes:
                out[bname][key] = _val_json(val)
                srcs[bname][key] = _num_origin(origin)
    return dict(out), dict(srcs)


def extract_objects(script, rec):
    """Turn a recorded event log into editor objects."""
    objs = []
    counts = defaultdict(int)
    # attach child events (calls made inside init closures) to their actor event
    for e in rec.events:
        e.children = []
    for e in rec.events:
        if e.context is not None:
            e.context.children.append(e)

    def key_for(kind, name):
        k = f"{script}|{kind}|{name}"
        counts[k] += 1
        return k if counts[k] == 1 else f"{k}#{counts[k]}"

    by_result = {}
    objectives = {}   # id(NewObjective() result stub) -> objective name
    props_by_result = {}
    for e in rec.events:
        if e.context is not None:
            continue
        m = e.path.split(":")[-1]
        a = e.args
        o = None
        if e.path == "NewObjective" and a:
            objectives[id(e.result)] = a[0]
            continue
        if m == "SetColour" and e.self_obj is not None and id(e.self_obj) in props_by_result and a:
            props_by_result[id(e.self_obj)]["colour"] = a[0].tolist() if isinstance(a[0], Vec) else None
            continue
        if e.path == "newActor" and len(a) >= 6:
            cls = a[0].path if isinstance(a[0], Stub) else str(a[0])
            name = a[2] if isinstance(a[2], str) else f"<{cls}>"
            bw, bsrc = behaviour_writes(e)
            o = dict(kind="volume" if "Volume" in cls else "actor", cls=cls, name=name,
                     position=_vec_json(a[3]), rotation=_vec_json(a[4]), scale=_vec_json(a[5]),
                     behaviours=bw, behaviour_src=bsrc)
        elif e.path == "InstantiateActorFromTemplate" and len(a) >= 6:
            tpl = a[2]
            cat = tpl.split(":")[0] if isinstance(tpl, str) else "?"
            o = dict(kind="prop", cls=cat, name=a[1], template=tpl,
                     position=_vec_json(a[3]), rotation=_vec_json(a[4]), scale=_vec_json(a[5]))
            props_by_result[id(e.result)] = o
        elif m == "AddWorldLocator" and len(a) >= 2:
            o = dict(kind="locator", cls="WorldLocator", name=a[0],
                     position=_vec_json(a[1]), rotation=_vec_json(a[2]) if len(a) > 2 else None)
        elif m == "AddRopeTarget" and len(a) >= 2 and isinstance(a[1], Table):
            t = a[1]
            vals = [t.get(1.0), t.get(2.0), t.get(3.0)]
            srcs = [_num_origin(t.origin.get(float(i))) for i in (1, 2, 3)]
            o = dict(kind="locator", cls="RopeTarget", name=a[0], position={"v": vals, "src": srcs})
        elif m == "CreatePath":
            o = dict(kind="path", cls="Path", name=a[0] if a else "?", points=[])
            by_result[id(e.result)] = o
        elif m == "AddPathPoint":
            tgt = by_result.get(id(e.self_obj))
            if tgt is not None and a and isinstance(a[0], Vec):
                tgt["points"].append(_vec_json(a[0]))
            continue
        elif m in ("DO_SpawnEnemy", "DO_SpawnCollectable", "DO_SpawnProp", "DO_PreSpawnActor",
                   "DO_SpawnPlayer", "DO_TeleportPlayer", "DO_SetPlayerResetPosition"):
            o = dict(kind="spawn", cls=m, name=(a[1] if len(a) > 1 and a[1] else a[0]) if a else m,
                     args=[_val_json(x) for x in a],
                     objective=objectives.get(id(e.self_obj)))
            if m == "DO_SpawnEnemy" and len(a) >= 4:
                o.update(group=a[0], actor_name=a[1], template=a[2], locator=a[3])
            elif m == "DO_SpawnCollectable" and len(a) >= 4:
                o.update(group=a[0], actor_name=a[1], template=a[2], locator=a[3])
            elif m == "DO_SpawnProp" and len(a) >= 3:
                o.update(template=a[1] if len(a) > 1 else None, locator=a[2] if len(a) > 2 else None)
            elif m == "DO_PreSpawnActor":
                o.update(template=a[0] if a else None)
        if o is not None:
            o["key"] = key_for(o["kind"], o["name"])
            o["script"] = script
            o["raw"] = {"call": e.path, "pid": e.pid, "pc": e.pc,
                        "args": [fmt(x) for x in a]}
            # where each argument came from: [pid, pc] of the LOADK, or None (computed / register / bool)
            o["arg_src"] = [_num_origin(x) for x in e.origins]
            objs.append(o)
    return objs


# Places for world locators in a level; the next one crashes the game while loading (RESEARCH 67). The installed game has
# STOCK_LOCATORS, the editor's runtime MAX_LOCATORS (tools/de_runtime/cott/locators.cpp).
STOCK_LOCATORS, MAX_LOCATORS = 256, 1024


def locator_count(read_file, level):
    """How many world locators the level's scripts make (every spawned enemy has one)."""
    return sum(o["cls"] == "WorldLocator" for o in LevelSource(read_file, level).objects())


class LevelSource:
    """Reads a level's scripts from an extracted tree (or any mapping path->bytes)."""

    def __init__(self, read_file, level):
        self.read_file = read_file
        self.level = level

    def script_bytes(self, script, ext=".lua"):
        return self.read_file(f"levels/{self.level}/{script}{ext}")

    def objects(self):
        out = []
        for s in LEVEL_SCRIPTS:
            data = self.script_bytes(s)
            if data is None:
                continue
            _proto, rec = record(data)
            out.extend(extract_objects(s, rec))
        _link_spawners(out)
        return out


def _link_spawners(objs):
    locs = {o["name"]: o for o in objs if o["kind"] == "locator"}
    for o in objs:
        if o["kind"] == "spawn" and o.get("locator") in locs:
            loc = locs[o["locator"]]
            o["position"] = loc.get("position")
            o["rotation"] = loc.get("rotation")
            o["locator_key"] = loc["key"]
            loc.setdefault("used_by", []).append(o["key"])


def stream_rooms(streamgraph_bytes):
    """Rooms from streamgraph.lua: [{name, hulls: [[(normal, point), ...]], adjacent: [...], resources: [...]}].
    A point is inside a room when it is behind every face plane of one of its convex hulls."""
    _proto, rec = record(streamgraph_bytes)
    rooms, by_stub, hulls = [], {}, {}
    for e in rec.events:
        m = e.path.split(":")[-1]
        if m == "AddRoom" and e.args:
            r = {"name": e.args[0], "hulls": [], "adjacent": [], "resources": []}
            rooms.append(r)
            by_stub[id(e.result)] = r
        elif m == "AddHull":
            r = by_stub.get(id(e.self_obj))
            if r is not None:
                h = []
                r["hulls"].append(h)
                hulls[id(e.result)] = h
        elif m == "AddFace" and len(e.args) >= 2 and isinstance(e.args[0], Vec):
            h = hulls.get(id(e.self_obj))
            if h is not None:
                h.append((e.args[0].tolist(), e.args[1].tolist()))
        elif m == "AddAdjacentRoom" and e.args:
            r = by_stub.get(id(e.self_obj))
            if r is not None:
                r["adjacent"].append(e.args[0])
        elif m == "AddResource" and e.args:
            r = by_stub.get(id(e.self_obj))
            if r is not None:
                r["resources"].append(e.args[0])
    return rooms


def room_for_point(rooms, p, margin=0.01):
    """Name of the smallest room whose hull contains p (rooms overlap at their seams)."""
    best = None
    for r in rooms:
        for h in r["hulls"]:
            if h and all(sum(n[i] * (p[i] - q[i]) for i in range(3)) <= margin for n, q in h):
                ext = [max(q[i] for _, q in h) - min(q[i] for _, q in h) for i in range(3)]
                vol = ext[0] * ext[1] * ext[2]
                if best is None or vol < best[0]:
                    best = (vol, r["name"])
    return best[1] if best else None


# ----------------------------------------------------------------------------------------------
# writing


def _find_or_add_const(proto, value):
    want = struct.pack("<f", float(value))
    for i, k in enumerate(proto.consts):
        if isinstance(k, float) and struct.pack("<f", k) == want:
            return i
    proto.consts.append(float(struct.unpack("<f", want)[0]))
    return len(proto.consts) - 1


def patch_numbers(data, edits):
    """edits: list of (pid, pc, new_value). Retarget each LOADK at a constant holding new_value."""
    proto = L.load(data)
    protos = dfs_protos(proto)
    for pid, pc, value in edits:
        p = protos[pid]
        op, a, b, c, bx, sbx = L.decode(p.code[pc])
        if op != L.OP["LOADK"]:
            raise ValueError(f"instruction at {pid}:{pc} is {L.OPNAMES[op]}, not LOADK")
        k = _find_or_add_const(p, value)
        if k > 0x3FFFF:
            raise ValueError("constant table overflow")
        p.code[pc] = L.abx(L.OP["LOADK"], a, k)
    return L.dump(proto)


def apply_transform_edits(data, script, edits):
    """edits: {object_key: {"position": [x,y,z], "rotation": [...], "scale": [...]}} for one script file.

    Objects are found by key in *this* file's recording, so .lua and .blua variants are patched
    independently even though their provenance differs.
    """
    _proto, rec = record(data)
    objs = {o["key"]: o for o in extract_objects(script, rec)}
    num_edits = []
    missing = []
    for key, fields in edits.items():
        o = objs.get(key)
        if o is None:
            missing.append(key)
            continue
        for field, vals in fields.items():
            vec = o.get(field)
            if not vec or "src" not in vec:
                raise ValueError(f"{key}: field {field} is not editable")
            for comp, (src, new) in enumerate(zip(vec["src"], vals)):
                if new is None or abs(new - vec["v"][comp]) < 1e-7:
                    continue
                if src is None:
                    raise ValueError(f"{key}: {field}[{comp}] has no constant source")
                num_edits.append((src[0], src[1], new))
    out = patch_numbers(data, num_edits) if num_edits else data
    return out, missing


TRIGGERED_BY = {"either": "ETriggeredBy_EITHER_PLAYER", "both": "ETriggeredBy_BOTH_PLAYERS",
                "mid": "ETriggeredBy_MID_POINT_OF_ALL_ACTIVE_PLAYERS"}


def encounter_steps(enc):
    """Objective steps for a custom fight, using only commands the game's own levels use:
      DO_PreSpawnActor(species)                 make sure every species is loaded
      WAIT_ObjectiveComplete(o) | WAIT_TriggerVolume(v, by) | (none = at level load)
      WAIT_Time(delay)
      DO_SetMaxAttackPower(p)                   the original fights use 200
      DO_SpawnEnemy(group, actorName, template, locator, openingMove, 20, spawnAttacking)
      WAIT_NumActorsInGroup(group, 0)           fight over when all are dead
      DO_DisplayAnnouncement(text, seconds)     optional
      DO_RestartCurrentObjective()              optional: the fight can happen again
    """
    steps = []
    tr = enc.get("trigger", {"type": "objective", "name": "SpawnPlayer"})
    if tr["type"] == "objective":
        steps.append(("WAIT_ObjectiveComplete", [tr["name"]]))
    elif tr["type"] == "volume":
        steps.append(("WAIT_TriggerVolume", [tr["name"], ("global", TRIGGERED_BY[tr.get("by", "mid")])]))
    # Preload after the trigger, like the game's own levels do (NIS01 preloads once the intro has played).
    # Verified: preloading at level load, during the intro cinematic, crashes the game.
    steps += [("DO_PreSpawnActor", [s]) for s in sorted({e["species"] for e in enc["enemies"]})]
    steps.append(("WAIT_Time", [max(1.0, float(enc.get("delay") or 0))]))
    steps.append(("DO_SetMaxAttackPower", [float(enc.get("max_attack_power", 200))]))
    group = enc["group"]
    for i,en in enumerate(enc["enemies"]):
        radius = enc.get("patrols",{}).get(en["species"])
        name = en.get("actor_name") or (f"{group}_Guard{i}" if radius else "")
        steps.append(("DO_SpawnEnemy", [group, name, en["species"], en["locator"],
                                        en.get("opening", ""), float(en.get("arg6", 20)), bool(en.get("attacking", False))]))
        if radius:
            steps.append(("DO_AI_SetGuardInfo",[name,True,en["locator"],en["locator"],float(radius),float(radius)]))
    steps.append(("WAIT_NumActorsInGroup", [group, 0.0]))
    if enc.get("done_message"):
        steps.append(("DO_DisplayAnnouncement", [enc["done_message"], 3.0]))
    if enc.get("repeat"):
        steps.append(("DO_RestartCurrentObjective", []))
    steps.append(("Done", []))
    return steps


# Opening moves the game's own levels use per species. A move the species' fight tree doesn't have crashes the
# game at spawn (verified: Characters:UkaUkaBoss with 'IntroIdle'), so only these are offered.
OPENINGS = {
    "Battler": ["IntroIdle", "AttackHeavy"], "Bratgirl": ["AttackSpecial"],
    "Chiratta": ["IntroIdle", "IntroIdle3", "IntroIdle5", "AttackLight", "Ground", "ChirattaPopUp", "ChirattaHanging",
                 "ChirattaDangle", "ChirattaBalance", "ChirattaClimb"],
    "Cortex": ["CortexHoverDown"], "Eelectric": ["Intro", "AttackLight", "AttackHeavy"], "Grizzly": ["IntroIdle", "AttackLight"],
    "Koala": ["Cheer", "Ground"], "Monkey": ["AttackLight", "IntroIdle", "IntroIdle3", "IntroIdle4", "IntroIdle5", "IntroIdle6"],
    "Parafox": ["AttackSpecial"], "Rabbit": ["IntroIdle", "IntroIdle2", "AttackSpecial", "AttackLight"],
    "Ratcicle": ["IntroIdle", "IntroIdle2", "Block", "AttackLight"], "Roller": ["SpecialAttackLoop"],
    "Scorporilla": ["Ground", "AttackLight", "AttackSpecial"], "Shellephant": ["IntroIdle", "IntroIdle2", "AttackHeavy"],
    "Shurtle": ["IntroIdle", "AttackSpecial", "AttackHeavy"], "Sludge": ["IntroIdle", "PopUpAttack", "AttackHeavy", "AttackSpecial"],
    "Spike": ["AttackSpecial"], "Stinky": ["AttackSpecial"],
}


def openings_for(species):
    return [""] + OPENINGS.get((species or "").split(":")[-1], [])


def opening_for(species, opening, original):
    """The opening move a spawner of `original` with the move `opening` can keep when it spawns `species` instead:
    the same one if the game also uses it for that species, else none."""
    return opening if not opening or species == original or opening in openings_for(species) else ""


# argument index of the opening move in DO_SpawnEnemy
OPENING_ARG = 4
# argument index of the template string for objects whose template can be swapped
TEMPLATE_ARG = {"prop": 2, "DO_SpawnEnemy": 2, "DO_SpawnCollectable": 2, "DO_SpawnProp": 1, "DO_PreSpawnActor": 0}
# original spawner steps that can be removed from an objective
DELETABLE_SPAWNS = ("DO_SpawnEnemy", "DO_SpawnCollectable", "DO_SpawnProp")
# script that receives each kind of added object
ADD_SCRIPT = {"prop": "props_normal", "locator": "spawn_normal", "spawn": "objectives", "volume": "spawn_normal"}


# trigger volumes with a role (added in the editor): "checkpoint" sets where Crash respawns after dying,
# "death" kills him (pits), "level_end" completes the level. Verified like the game's own levels do it (L1_E1:
# WhumpaE1ResetVolumeN + WhumpaE1ResetLocatorN + objective WAIT_TriggerVolume / DO_SetPlayerResetPosition;
# L1_E1DeathVolumeN = DeathTriggerVolumeBox; Trigger_Load_L1_E2: WAIT_TriggerVolume / DO_GamePlayComplete).
VOLUME_CLASS = {"death": "DeathTriggerVolumeBox"}
# "mask_grind" volumes: every floor inside is one of the game's slide surfaces, which force Crash onto his mask
# (cott/grind.cpp). key: (label, row in script/surfacedata.lua: rock_slide, water_slide). Its metal and wood slides
# look and move like the rock one.
GRIND_SURFACES = {"ground": ("Ground (sparks and dust)", 36), "water": ("Water (spray)", 44)}
GRIND_DEFAULT = "ground"
SPYBOT_TEMPLATE = "StateProps:global:sp_chamberBot"


def respawn_point(add):
    """Where a checkpoint volume puts Crash: its middle, on the floor it was placed on (the editor puts a new box's
    centre half its height above the floor), a little above it."""
    x, y, z = add["position"]
    return [x, y - add["scale"][1] / 2 + 0.5, z]


def path_name(add):
    return f".:{add['name']}:{add['name']}_Path"


def platform_path(add):
    """(path name, points, path type, speed, rot type) of an added platform's path (record "path":
    {"points": [xyz...], "speed", "type", "waits": [...], "durations": [...]})."""
    p = add["path"]
    pts = p["points"]
    waits = p.get("waits") or [0] * len(pts)
    durs = p.get("durations") or [0.0] * len(pts)
    return (path_name(add), [(pts[i], durs[i], waits[i]) for i in range(len(pts))], p.get("type", 0),
            p.get("speed", 2.0), p.get("rot_type", 0))


# roles whose volumes run objectives (role_objectives)
OBJECTIVE_ROLES = ("checkpoint", "level_end", "teleport")


def role_objectives(add, level):
    """[(objective name, steps)] of a checkpoint / level end / teleport volume."""
    role = add.get("role")
    if role == "checkpoint":
        return [(f"{add['name']}_Checkpoint", [
            ("WAIT_TriggerVolume", [add["name"], ("global", TRIGGERED_BY["mid"])]),
            ("DO_SetPlayerResetPosition", [add["name"] + "_Respawn"]), ("Done", [])])]
    if role == "level_end":
        return [(f"{add['name']}_LevelEnd", [
            ("WAIT_TriggerVolume", [add["name"], ("global", TRIGGERED_BY["either"])]),
            ("DO_StartMusic", [f"{level}_music", "cue_end", False]),
            ("DO_GamePlayComplete", [("global", "EGamePlayType_EPISODE")]), ("Done", [])])]
    if role == "teleport":
        from . import teleport
        return teleport.objectives(add)
    return []


def apply_level_edits(data, script, ledits, volume_model=None):
    """Apply one level's project edits to one script file (.lua or .blua). Returns (bytes, warnings).

    ledits = {"transforms": {key: {position|rotation|scale: [x,y,z]}},
              "replace":    {key: {"template": "Characters:Eelectric"}},
              "added":      [{"type": "prop"|"locator"|"spawn", ...}]}
    Order: constant retargeting first (positions unchanged), then insertions from the highest pc down,
    then appends at the end of the chunk.
    """
    from . import luaedit

    warnings = []
    proto, rec = record(data)
    protos = dfs_protos(proto)
    objs = {o["key"]: o for o in extract_objects(script, rec)}

    def mine(key):
        return key.split("|")[0] == script

    # 1) transforms
    for key, fields in ledits.get("transforms", {}).items():
        if not mine(key):
            continue
        o = objs.get(key)
        if o is None:
            warnings.append(f"{script}: object not found: {key}")
            continue
        for field, vals in fields.items():
            vec = o.get(field)
            if not vec or "src" not in vec:
                warnings.append(f"{key}: {field} not editable")
                continue
            for comp, (src, new) in enumerate(zip(vec["src"], vals)):
                if new is None or abs(new - vec["v"][comp]) < 1e-7:
                    continue
                if src is None:
                    warnings.append(f"{key}: {field}[{comp}] has no constant source")
                    continue
                luaedit.retarget_const(protos[src[0]], src[1], float(new))
            if field == "scale" and o["kind"] == "volume" and o["raw"].get("pid") == 0:
                # the box size is repeated inside the volume's setup function
                child = luaedit.volume_setup_proto(protos[0], o["raw"]["pc"])
                if child is None or not luaedit.set_setup_box_size(child, vals):
                    warnings.append(f"{key}: trigger size in the setup function not updated")
    # 2) template replacement (keeps position, group, objective: only the template string changes)
    for key, rep in ledits.get("replace", {}).items():
        if not mine(key):
            continue
        o = objs.get(key)
        if o is None:
            warnings.append(f"{script}: object not found: {key}")
            continue
        idx = TEMPLATE_ARG.get(o["kind"] if o["kind"] == "prop" else o["cls"])
        src = o["arg_src"][idx] if idx is not None and idx < len(o["arg_src"]) else None
        if src is None:
            warnings.append(f"{key}: template is not a constant; cannot replace")
            continue
        luaedit.retarget_const(protos[src[0]], src[1], rep["template"])
        if o["cls"] == "DO_SpawnEnemy" and len(o["args"]) > OPENING_ARG:
            opening = opening_for(rep["template"], o["args"][OPENING_ARG], o["template"])
            src = o["arg_src"][OPENING_ARG]
            if opening != o["args"][OPENING_ARG]:
                if src is None:
                    warnings.append(f"{key}: opening move is not a constant; {rep['template']} may crash with it")
                else:
                    luaedit.retarget_const(protos[src[0]], src[1], opening)
    # 2b) spawn group changes on original spawners (the group is the first argument of the spawn step)
    for key, group in ledits.get("regroup", {}).items():
        if not mine(key):
            continue
        o = objs.get(key)
        src = o["arg_src"][0] if o is not None and o.get("arg_src") else None
        if src is None:
            warnings.append(f"{key}: group is not a constant; cannot change it")
            continue
        luaedit.retarget_const(protos[src[0]], src[1], group)
    # 3) spawner duplicates: insert a copy of the source DO_SpawnEnemy call right after it
    inserts = []
    # characters must be preloaded by the level (DO_PreSpawnActor) or spawning them crashes the game
    # (verified 2026-10-05: replacing a Chiratta spawner with Characters:Eelectric in L1_E1 crashed;
    # replacing with the already-preloaded Characters:Spike worked).
    if script == "objectives":
        pre = [o for o in objs.values() if o["cls"] == "DO_PreSpawnActor" and o["raw"]["pid"] == 0]
        preloaded = {o.get("template") for o in pre}
        needed = set()
        for key, rep in ledits.get("replace", {}).items():
            if mine(key) and str(rep.get("template", "")).startswith("Characters:"):
                needed.add(rep["template"])
        for add in ledits.get("added", []):
            t = (add.get("overrides") or {}).get("2") if add["type"] == "spawn" else None
            if isinstance(t, str) and t.startswith("Characters:"):
                needed.add(t)
        missing = sorted(needed - preloaded)
        if missing and not pre:
            warnings.append(f"no DO_PreSpawnActor in this level; {missing} may crash when spawned")
        elif missing:
            for t in missing:
                inserts.append((pre[0]["raw"]["pc"], {"overrides": {"0": t}}))
                warnings.append(f"info: added DO_PreSpawnActor('{t}') so the level loads it")
    for add in ledits.get("added", []):
        if add["type"] != "spawn" or ADD_SCRIPT["spawn"] != script:
            continue
        src = objs.get(add["after"])
        if src is None:
            warnings.append(f"added spawn {add['uid']}: source spawner not found: {add['after']}")
            continue
        if src["raw"]["pid"] != 0:
            warnings.append(f"added spawn {add['uid']}: source spawner is inside a function; not supported")
            continue
        ov = add.get("overrides") or {}
        if src["cls"] == "DO_SpawnEnemy" and len(src["args"]) > OPENING_ARG and str(OPENING_ARG) not in ov and "2" in ov:
            opening = opening_for(ov["2"], src["args"][OPENING_ARG], src["template"])
            if opening != src["args"][OPENING_ARG]:
                add = dict(add, overrides=dict(ov, **{str(OPENING_ARG): opening}))
        inserts.append((src["raw"]["pc"], add))
    # deleted original objects: a prop's whole creation block, or a spawner's objective step
    deletes = []
    for key in ledits.get("delete", []):
        if not mine(key):
            continue
        o = objs.get(key)
        if o is None:
            warnings.append(f"{script}: object to delete not found: {key}")
            continue
        try:
            if o["raw"].get("pid") != 0:
                raise ValueError("it is created inside a function")
            if o["kind"] == "prop":
                deletes.append(luaedit.prop_block(proto, o["raw"]["pc"]))
            elif o["cls"] in DELETABLE_SPAWNS:
                s, e = luaedit.call_span(proto, o["raw"]["pc"])
                deletes.append((s, e + 1))
            else:
                raise ValueError(f"{o['kind']} objects can't be deleted")
        except ValueError as e:
            warnings.append(f"{key}: not deleted ({e})")
    # structural edits from the highest position down, so earlier positions stay valid
    ops = [(pc + 1, 1, ("ins", pc, add)) for pc, add in inserts] + [(s, 0, ("del", s, e)) for s, e in deletes]
    for _pos, _order, op in sorted(ops, key=lambda t: (-t[0], -t[1])):
        if op[0] == "ins":
            overrides = {int(k): v for k, v in op[2].get("overrides", {}).items()}
            luaedit.duplicate_call_after(proto, op[1], overrides)
        else:
            luaedit.delete(proto, op[1], op[2])
    # 4) custom fights (encounters): locators + one objective each
    for enc in ledits.get("encounters", []):
        if script == "spawn_normal":
            for en in enc.get("enemies", []):
                luaedit.append_locator(proto, en["locator"], en["position"], en.get("rotation", [0, 0, 0]))
        elif script == "objectives" and enc.get("enemies"):
            luaedit.append_objective(proto, enc["name"], enc.get("level", ""), encounter_steps(enc))
    # 4b) custom objectives (main objective + its DURING / counting helpers)
    from . import objectives as objmod
    for obj in ledits.get("objectives", []):
        if script == "spawn_normal":
            for loc, pos, rot in objmod.locators(obj):
                luaedit.append_locator(proto, loc, pos, rot)
        elif script == "objectives":
            compiled, warns = objmod.compile_objective(obj, obj.get("level", ""))
            warnings += warns
            for oname, steps in compiled:
                luaedit.append_objective(proto, oname, obj.get("level", ""), steps)
    # 4c) custom cutscenes (cotlib.cutscenes): objectives; the runtime flies the camera. Their effects' locators.
    if script == "spawn_normal" and ledits.get("cutscenes"):
        from . import cutscenes as cutmod
        for cut in ledits["cutscenes"]:
            for loc, pos, rot in cutmod.locators(cut):
                luaedit.append_locator(proto, loc, pos, rot)
    if script == "objectives" and ledits.get("cutscenes"):
        from . import cutscenes as cutmod
        for cut in ledits["cutscenes"]:
            compiled, warns = cutmod.compile_cutscene(cut, ledits.get("level", ""), ledits.get("objectives", []))
            warnings += warns
            for oname, steps in compiled:
                luaedit.append_objective(proto, oname, ledits.get("level", ""), steps)
    # 5) appended props / locators
    for add in ledits.get("added", []):
        if ADD_SCRIPT.get(add["type"]) != script or add["type"] == "spawn":
            continue
        if add["type"] == "prop":
            luaedit.append_prop(proto, add["name"], add["template"], add["position"], add["rotation"],
                                add["scale"], add.get("colour") or (255, 255, 255))
            if add.get("path"):                       # a platform that follows a path (see platform_path)
                luaedit.append_path(proto, *platform_path(add))
        elif add["type"] == "locator":
            luaedit.append_locator(proto, add["name"], add["position"], add["rotation"])
        elif add["type"] == "volume":
            luaedit.append_volume(proto, add["name"], add["position"], add["rotation"], add["scale"],
                                  cls=VOLUME_CLASS.get(add.get("role"), "TriggerVolumeBox"), model=volume_model)
            if add.get("role") == "checkpoint":
                luaedit.append_locator(proto, add["name"] + "_Respawn", respawn_point(add), add["rotation"])
    # 6) objectives of checkpoint / level end / teleport volumes; spybots counted for the results screen (custom levels:
    #    each sp_chamberBot breaking adds 1 to EStatInt_SpecialProps, as L1_E1's BreakMe1-3 objectives do)
    if script == "objectives":
        for add in ledits.get("added", []):
            if ledits.get("count_spybots") and add["type"] == "prop" and add.get("template") == SPYBOT_TEMPLATE:
                luaedit.append_objective(proto, f"{add['name']}_Spybot", ledits.get("level", ""), [
                    ("WAIT_StatePropInState", [add["name"], "break1"]),
                    ("DO_StatSetIntDelta", [("global", "EStatClass_Current"), ("global", "EStatInt_SpecialProps"), 1.0]),
                    ("DO_DisplayToilet", [3.5]), ("Done", [])])
        for add in ledits.get("added", []):
            for oname, steps in role_objectives(add, ledits.get("level", "")) if add["type"] == "volume" else ():
                luaedit.append_objective(proto, oname, ledits.get("level", ""), steps)
    return L.dump(proto), warnings
