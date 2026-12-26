"""Level edit model: overlay a project's edits onto the objects read from the game's level scripts.

Project, per level:
  transforms  {object key: {"position"|"rotation"|"scale": [x, y, z]}}      original objects moved
  replace     {object key: {"template": "Characters:Eelectric"}}            original objects given a new asset
  added       [record, ...]                                                 new objects
Added records (all carry a unique "uid"; their in-game names include it so mods never collide):
  {"type": "prop", "name", "template", "position", "rotation", "scale", "colour", ["deps", "dep_decls"]}
  {"type": "locator", "name", "position", "rotation"}
  {"type": "spawn", "after": <key of an original DO_SpawnEnemy/DO_SpawnCollectable>,
   "overrides": {"1": actor name, "2": template, "3": locator name}}      (group/encounter = the source's)
"""
import copy
import uuid

from cotlib import build, level as levelmod, teleport

ADDED_SRC = [["added"]] * 3          # marks added objects' transforms as editable
TEMPLATE_KINDS = ("prop", "DO_SpawnEnemy", "DO_SpawnCollectable")


def new_uid():
    return uuid.uuid4().hex[:8]


def unique_name(base, uid):
    base = base.split("~")[0][:40] if base else "obj"
    return f"{base}~{uid}"


def _vec(v):
    return {"v": [float(x) for x in v], "src": ADDED_SRC}


def added_object(rec, objs, gd):
    uid = rec["uid"]
    key = f"added|{uid}"
    if rec["type"] == "prop":
        cat = rec["template"].split(":")[0]
        return {"key": key, "kind": "prop", "cls": cat, "name": rec["name"], "template": rec["template"],
                "package": gd.template_package(rec["template"]), "position": _vec(rec["position"]),
                "rotation": _vec(rec["rotation"]), "scale": _vec(rec["scale"]), "colour": rec.get("colour"),
                "script": "props_normal", "added": uid, "raw": {"added": rec}}
    if rec["type"] == "volume":
        cls = {"death": "DeathTriggerVolumeBox", "checkpoint": "Checkpoint", "level_end": "LevelEnd",
               "mask_grind": "MaskGrindZone", "teleport": "Teleport"}.get(
            rec.get("role"), "TriggerVolumeBox")
        return {"key": key, "kind": "volume", "cls": cls, "role": rec.get("role"), "name": rec["name"],
                "surface": rec.get("surface"),
                "position": _vec(rec["position"]), "rotation": _vec(rec["rotation"]), "scale": _vec(rec["scale"]),
                "script": "spawn_normal", "added": uid, "raw": {"added": rec}}
    if rec["type"] == "model":                 # an imported model, built into the level (or a prop) on export
        return {"key": key, "kind": "model", "cls": "Model", "name": rec["name"], "file": rec.get("file"),
                "collision": rec.get("collision", True), "build_as": rec.get("build_as", "level"),
                "package": gd.model_preview(rec) if rec.get("file") and hasattr(gd, "model_preview") else None,
                "position": _vec(rec["position"]), "rotation": _vec(rec.get("rotation", [0, 0, 0])),
                "scale": _vec(rec.get("scale", [1, 1, 1])), "script": None, "added": uid, "raw": {"added": rec}}
    if rec["type"] == "light":                 # a light source, baked into a custom level's lighting
        return {"key": key, "kind": "light", "cls": "PointLight", "name": rec["name"],
                "color": rec.get("color"), "strength": rec.get("strength"), "range": rec.get("range"),
                "shadows": rec.get("shadows", True), "position": _vec(rec["position"]),
                "script": None, "added": uid, "raw": {"added": rec}}
    if rec["type"] == "locator":
        return {"key": key, "kind": "locator", "cls": "WorldLocator", "name": rec["name"],
                "position": _vec(rec["position"]), "rotation": _vec(rec["rotation"]),
                "script": "spawn_normal", "added": uid, "raw": {"added": rec}}
    if rec["type"] == "spawn":
        src = objs.get(rec["after"])
        if src is None:
            return None
        ov = rec.get("overrides", {})
        args = list(src.get("args", []))
        for k, v in ov.items():
            if int(k) < len(args):
                args[int(k)] = v
        if src["cls"] == "DO_SpawnEnemy" and "2" in ov and str(levelmod.OPENING_ARG) not in ov:
            _show_species(args, ov["2"], src.get("original_template") or src.get("template"))
        o = {"key": key, "kind": "spawn", "cls": src["cls"], "group": src.get("group"),
             "actor_name": ov.get("1", src.get("actor_name")), "template": ov.get("2", src.get("template")),
             "locator": ov.get("3", src.get("locator")), "objective": src.get("objective"), "args": args,
             "script": "objectives", "added": uid, "raw": {"added": rec, "copied_from": rec["after"]}}
        o["name"] = o["actor_name"] or o["group"] or o["cls"]
        return o
    return None


def path_points(rec):
    """The editor objects of a moving prop's path points (a model built as a prop, or a game prop placed in the
    editor; after its own place, the first point): each one can be selected and moved like any object; its record
    stores the offset from the prop."""
    if not ((rec.get("type") == "model" and rec.get("build_as") == "prop") or rec.get("type") == "prop"):
        return []
    base = [float(v) for v in rec["position"]]
    out = []
    for i, off in enumerate((rec.get("path") or {}).get("points") or []):
        key = f"added|{rec['uid']}|pt{i}"
        out.append({"key": key, "kind": "pathpoint", "cls": "PathPoint", "name": f"{rec['name']} · point {i + 2}",
                    "position": _vec([base[k] + float(off[k]) for k in range(3)]), "script": None,
                    "path_of": rec["uid"], "path_index": i, "raw": {"point of": rec["name"]}})
    return out


def teleport_parts(rec):
    """The editor objects that belong to a teleport's box: its destination (kind "teleportdest": moved with W, turned
    with E: the way Crash faces) and, in mojo room mode, the portal (kind "teleportportal"; its record stores the
    offset from the box)."""
    if not teleport.is_teleport(rec):
        return []
    key, name, base = f"added|{rec['uid']}", rec["name"], {"script": None, "teleport_of": rec["uid"]}
    out = [dict(base, key=key + "|dest", kind="teleportdest", cls="TeleportDestination", name=f"{name} · destination",
                position=_vec(rec["destination"]), rotation=_vec([0.0, float(rec.get("facing") or 0.0), 0.0]),
                raw={"destination of": name})]
    if teleport.is_mojo(rec):
        out.append(dict(base, key=key + "|portal", kind="teleportportal", cls="TeleportPortal", name=f"{name} · portal",
                        template=teleport.PORTAL, position=_vec(teleport.portal_position(rec)),
                        rotation=_vec([0.0, float(rec.get("portal_turn") or 0.0), 0.0]), raw={"portal of": name}))
    return out


def cutscene_points(cut):
    """Editor objects of a cutscene's camera points: moved (W) and turned (E: rotation = [pitch, yaw, 0]) like any
    object; the cutscene's record holds them (ledits["cutscenes"])."""
    out = []
    for i, p in enumerate(cut.get("points") or []):
        key = f"cut|{cut['uid']}|{i}"
        out.append({"key": key, "kind": "campoint", "cls": "CameraPoint", "name": f"{cut['name']} · shot {i + 1}",
                    "position": _vec(p["position"]), "rotation": _vec(p.get("rotation") or [0.0, 0.0, 0.0]),
                    "script": None, "cut_of": cut["uid"], "cut_index": i, "cut_name": cut["name"],
                    "raw": {"cutscene": cut["name"], "point": p}})
    return out


def steer_points(cut, objectives=()):
    """Editor objects of a cutscene's steer-titan events: each titan point (kind "steerpoint", key
    steer|<cut uid>|<event uid>|<j>; turned with E: its yaw is the way the titan faces there) and each ranged shot's
    target (kind "aimpoint", key aim|...|<j>)."""
    from cotlib import steer as steermod
    out = []
    for i, p in enumerate(cut.get("points") or []):
        for ev in p.get("events") or []:
            if ev.get("type") != "steer" or not ev.get("uid"):
                continue
            who = ev.get("actor") or "titan"
            _obj, spawn = steermod.spawn_of(objectives, ev)
            for j, sp in enumerate(ev.get("points") or []):
                yaw = steermod.point_yaw(ev, j, (spawn or {}).get("position"))
                base = {"script": None, "steer_of": (cut["uid"], ev["uid"]), "steer_index": j,
                        "cut_of_shot": i, "cut_name": cut["name"], "steer_actor": who}
                out.append(dict(base, key=f"steer|{cut['uid']}|{ev['uid']}|{j}", kind="steerpoint", cls="SteerPoint",
                                name=f"{cut['name']} · {who} point {j + 1}", position=_vec(sp["position"]),
                                rotation=_vec([0.0, yaw, 0.0]),
                                raw={"cutscene": cut["name"], "steer": who, "point": sp}))
                if sp.get("target"):
                    out.append(dict(base, key=f"aim|{cut['uid']}|{ev['uid']}|{j}", kind="aimpoint", cls="AimPoint",
                                    name=f"{cut['name']} · {who} point {j + 1} target", position=_vec(sp["target"]),
                                    raw={"cutscene": cut["name"], "steer": who, "target of point": j + 1}))
    return out


def find_steer(ledits, cut_uid, ev_uid):
    """(cutscene, shot index, steer event) or (None, None, None)."""
    cut = find_cutscene(ledits, cut_uid)
    for i, p in enumerate((cut or {}).get("points") or []):
        for ev in p.get("events") or []:
            if ev.get("type") == "steer" and ev.get("uid") == ev_uid:
                return cut, i, ev
    return None, None, None


def find_cutscene(ledits, uid):
    return next((c for c in ledits.get("cutscenes", []) if c["uid"] == uid), None)


def link(objs):
    """Spawners take their position from the named locator (original or added)."""
    locs = {}
    for o in objs.values():
        o.pop("used_by", None)
        if o["kind"] == "locator":
            locs.setdefault(o["name"], o)
    for o in objs.values():
        if o["kind"] == "spawn":
            loc = locs.get(o.get("locator"))
            if loc is not None:
                o["locator_key"] = loc["key"]
                o["position"], o["rotation"] = loc.get("position"), loc.get("rotation")
                loc.setdefault("used_by", []).append(o["key"])
            else:
                o.pop("locator_key", None)


def _show_species(args, species, original):
    """A spawner's arguments as the export writes them for another species (its opening move may have to go)."""
    if len(args) > 2:
        args[2] = species
    if len(args) > levelmod.OPENING_ARG:
        args[levelmod.OPENING_ARG] = levelmod.opening_for(species, args[levelmod.OPENING_ARG], original)


def overlay(base_objects, ledits, gd):
    objs = {o["key"]: copy.deepcopy(o) for o in base_objects}
    for o in objs.values():
        o.pop("locator_key", None)
    for key, fields in ledits.get("transforms", {}).items():
        t = objs.get(key)
        if t:
            for k, v in fields.items():
                if t.get(k):
                    t[k]["v"] = list(v)
    for key, rep in ledits.get("replace", {}).items():
        t = objs.get(key)
        if t:
            t["original_template"] = t.get("template")
            t["template"] = rep["template"]
            t["package"] = gd.template_package(rep["template"])       # the model the 3D view shows
            if t["cls"] == "DO_SpawnEnemy":
                _show_species(t["args"], rep["template"], t["original_template"])
            if t["kind"] == "prop":
                t["cls"] = rep["template"].split(":")[0]
    for key, group in ledits.get("regroup", {}).items():
        t = objs.get(key)
        if t:
            t["original_group"] = t.get("group")
            t["group"] = group
            if t.get("args"):
                t["args"][0] = repr(group)
    for key in ledits.get("delete", []):
        if key in objs:
            objs[key]["deleted"] = True
    for rec in ledits.get("added", []):
        o = added_object(rec, objs, gd)
        if o is not None:
            if "0" in rec.get("overrides", {}):
                o["group"] = rec["overrides"]["0"]
            objs[o["key"]] = o
            for pt in path_points(rec) + teleport_parts(rec):
                objs[pt["key"]] = pt
    for obj in ledits.get("objectives", []):
        for o in objective_enemies(obj):
            objs[o["key"]] = o
    for camera in ledits.get("cameras", []):
        key = "camera|" + camera["uid"]
        objs[key] = dict(key=key, kind="camera", cls="GameplayCamera", name=camera["name"],
                         position=_vec(camera["position"]), rotation=_vec(camera["rotation"]),
                         script=None, camera_uid=camera["uid"], raw={"camera": camera})
    for cut in ledits.get("cutscenes", []):
        for o in cutscene_points(cut) + steer_points(cut, ledits.get("objectives", [])):
            objs[o["key"]] = o
    link(objs)
    return objs


OBJ_LISTS = ("on_start", "during", "on_finish")


def action_list(obj, where):
    """The action list of a custom objective section (DURING keeps its actions in a sub-dict)."""
    if where == "during":
        return obj.setdefault("during", {"actions": [], "repeat": "cleared", "seconds": 2}).setdefault("actions", [])
    return obj.setdefault(where, [])


def objective_enemies(obj):
    """Scene objects for the enemies a custom objective spawns (key cobj|<uid>|<section>|<index>)."""
    out = []
    for where in OBJ_LISTS:
        acts = (obj.get("during") or {}).get("actions", []) if where == "during" else obj.get(where, [])
        for i, a in enumerate(acts):
            if a.get("type") != "spawn" or a.get("position") is None:
                continue
            args = [a.get("group"), a.get("actor_name", ""), a["species"], a["locator"], a.get("opening", ""),
                    float(a.get("strength", 20)), bool(a.get("attacking", True))]
            out.append({"key": f"cobj|{obj['uid']}|{where}|{i}", "kind": "spawn", "cls": "DO_SpawnEnemy",
                        "template": a["species"], "group": a.get("group"), "actor_name": a.get("actor_name", ""),
                        "locator": a["locator"], "objective": obj["name"], "args": args,
                        "name": a.get("actor_name") or a["species"],
                        "position": _vec(a["position"]), "rotation": _vec(a.get("rotation", [0, 0, 0])),
                        "script": "objectives", "custom_objective": (obj["uid"], where, i),
                        "raw": {"objective": obj["name"], "section": where, "action": a}})
    return out


def find_objective_action(ledits, ref):
    uid, where, i = ref
    obj = next((o for o in ledits.get("objectives", []) if o["uid"] == uid), None)
    if obj is None:
        return None, None
    acts = action_list(obj, where)
    return obj, (acts[i] if i < len(acts) else None)


DELETABLE_CLS = ("DO_SpawnEnemy", "DO_SpawnCollectable", "DO_SpawnProp")


def can_delete_original(o):
    """Original objects the export can remove: props, and spawner steps in objectives (not ones inside functions)."""
    if (o.get("raw") or {}).get("pid") != 0:
        return False
    return o["kind"] == "prop" or o["cls"] in DELETABLE_CLS


def group_members(objs, ledits, group):
    """(enemy/collectable spawners, object names) that belong to a group."""
    spawners = [o for o in objs.values() if o["kind"] == "spawn" and o.get("group") == group and not o.get("deleted")]
    props = list((ledits.get("groups", {}).get(group) or {}).get("props", []))
    return spawners, props


def all_groups(objs, ledits):
    names = {o.get("group") for o in objs.values() if o["kind"] == "spawn" and o.get("group")}
    names |= set(ledits.get("groups", {}))
    return sorted(n for n in names if n)


def find_added(ledits, uid):
    return next((a for a in ledits.get("added", []) if a["uid"] == uid), None)


def spawn_source_key(o, ledits):
    """The original spawner an (added or original) spawner is based on."""
    if o.get("added"):
        rec = find_added(ledits, o["added"])
        return rec["after"] if rec else None
    return o["key"]


# -- clipboard ------------------------------------------------------------------------------------


def copy_record(o, objs, level, gd):
    """Clipboard entry for an object (enough to recreate it in this or another level). None: it can't be copied
    (also objects without a place of their own: references to Crash, teleport steps, the game's paths)."""
    t = objs.get(o["locator_key"]) if o.get("locator_key") else o
    if not (t and t.get("position")):
        return None
    pos = list(t["position"]["v"])
    rot = list(t["rotation"]["v"]) if t.get("rotation") else [0.0, 0.0, 0.0]
    if o["kind"] == "prop":
        rec = {"type": "prop", "template": o["template"], "name": o["name"], "position": pos, "rotation": rot,
               "scale": list(o["scale"]["v"]) if o.get("scale") else [1.0, 1.0, 1.0],
               "colour": o.get("colour") or [255.0, 255.0, 255.0], "level": level}
        rec["deps"], rec["dep_decls"] = fx_dependencies(gd, level, pos)
        return rec
    if o["kind"] == "spawn" and o["cls"] in ("DO_SpawnEnemy", "DO_SpawnCollectable"):
        return {"type": "spawn", "cls": o["cls"], "template": o["template"], "actor_name": o.get("actor_name") or "",
                "locator": o.get("locator"), "position": pos, "rotation": rot, "level": level, "key": o["key"]}
    if o["kind"] == "locator":
        return {"type": "locator", "name": o["name"], "position": pos, "rotation": rot, "level": level}
    if o["kind"] == "light":
        src = (o.get("raw") or {}).get("added") or {}
        return dict({k: v for k, v in src.items() if k != "uid"}, position=pos, level=level)
    if o["kind"] == "model":
        src = (o.get("raw") or {}).get("added") or {}
        return dict({k: v for k, v in src.items() if k not in ("uid", "package_file", "package")}, position=pos,
                    rotation=rot, scale=list(o["scale"]["v"]), level=level)
    return None


def fx_dependencies(gd, level, pos):
    """FX packages the source room loads (breakable props spawn debris/impact effects from them)."""
    try:
        lp = gd.read(f"levels/{level}/LevelPackages.p3d")
        rooms = levelmod.stream_rooms(gd.read(f"levels/{level}/streamgraph.lua"))
        room = levelmod.room_for_point(rooms, pos)
        refs = build.read_room_refs(lp).get(room, [])
        glob = build.read_declarations(gd.read("levels/GlobalPackages.p3d"))
        local = build.read_declarations(lp)
        deps, decls = [], {}
        for r in refs:
            d = glob.get(r) or local.get(r)
            if d and "fx" in d["type"]:
                deps.append(r)
                if r not in glob:
                    decls[r] = {"type_id": d["type_id"], "type": d["type"]}
        return deps, decls
    except Exception:
        return [], {}


def paste_records(clip, level, objs, ledits, at_position, target_spawner=None):
    """Records to add for one clipboard entry. Returns (records, error message or None)."""
    uid = new_uid()
    same_level = clip.get("level") == level
    if clip["type"] == "prop":
        rec = {"uid": uid, "type": "prop", "name": unique_name(clip["name"], uid), "template": clip["template"],
               "position": list(at_position), "rotation": clip["rotation"], "scale": clip["scale"],
               "colour": clip.get("colour")}
        if not same_level:
            rec["deps"], rec["dep_decls"] = clip.get("deps", []), clip.get("dep_decls", {})
            rec["template_from"] = clip.get("level")
        return [rec], None
    if clip["type"] == "locator":
        return [{"uid": uid, "type": "locator", "name": unique_name(clip["name"], uid),
                 "position": list(at_position), "rotation": clip["rotation"]}], None
    if clip["type"] == "spawn":
        if target_spawner is not None:
            after = spawn_source_key(target_spawner, ledits)
        elif same_level:
            src = objs.get(clip["key"])
            after = spawn_source_key(src, ledits) if src else None
        else:
            after = None
        if after is None or after not in objs:
            return [], ("Select an enemy spawner in this level first: the pasted enemy joins that spawner's "
                        "group and encounter.")
        src = objs[after]
        if src["cls"] != clip["cls"]:
            return [], "Select a spawner of the same kind (enemy vs collectable) to paste into."
        loc_name = unique_name(clip.get("locator") or "Locator", uid)
        loc = {"uid": uid + "L", "type": "locator", "name": loc_name, "position": list(at_position),
               "rotation": clip["rotation"]}
        sp = {"uid": uid, "type": "spawn", "after": after,
              "overrides": {"1": "", "2": clip["template"], "3": loc_name}}
        return [loc, sp], None
    if clip["type"] in ("model", "light"):
        rec = {k: v for k, v in clip.items() if k != "level"}
        rec.update(uid=uid, position=list(at_position))
        if clip["type"] == "light":
            rec["name"] = unique_name(rec.get("name") or "Light", uid)
        return [rec], None
    return [], "This kind of object can't be copied yet."
