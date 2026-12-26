"""Imported models as props: a model of the player's own that the game treats as one object (it can move along a
path, like the game's moving platforms), instead of being baked into the level's rooms.

Verified in game (2026-12-02, Definitive Edition): the game's moving platforms are Platform-class props, e.g.
StaticProps:L1:prp_pformCube_whumpa (L1_E3). Its template is one SetBehaviourDataPlatform call that names its model
twice ('obj:prp_pformCube_whumpa', 'prp_pformCube_whumpa'); its package (package\\fd7c9e.p3d) holds:
  textures, shaders, the mesh 'prp_pformCube_whumpaShape' (0x10000), a one-joint skeleton (0x23000), a composite
  drawable listing the mesh (0x123000), the collision 'prp_pformCube_whumpa_COLLISIONShape' (0x7010025, the same
  format as room collision, in the prop's own space) and the state-prop data (0x802000a, 0x8020020, 0x5000000,
  whose 0x5000003 holds a bounding sphere: centre, radius).
A model prop is a copy of both with every name changed to the model's own and the model's textures, shaders, mesh
(all its parts as primitive groups of one mesh) and collision in place of the platform's. Its package is a new
archive file named like the game's own (the package-name hash of its name), loaded through a GlobalPackages group
named after its template, like other props placed outside their home level.
"""
import copy
import re
import struct

from . import collision, luabc, luaedit, p3d, roombuild
from .customlevel import jhash

PLATFORM_TEMPLATE = "StaticProps:L1:prp_pformCube_whumpa"
PLATFORM_LEVEL = "L1_E3"
PLATFORM_NAME = "prp_pformCube_whumpa"
PLATFORM_PACKAGE = "package\\fd7c9e.p3d"

MESH, PRIM, TEXTURE, SHADER = 0x10000, 0x10020, 0x19000, 0x11000
SKELETON, COMPOSITE = 0x23000, 0x123000
STATE_PROP, STATE_CALLBACK, OBJECT_ATTR, SIM_OBJECT, SIM_SPHERE = 0x802000A, 0x8020030, 0x8020020, 0x5000000, 0x5000003
COPIED = (SKELETON, COMPOSITE, STATE_PROP, OBJECT_ATTR, SIM_OBJECT)


def prop_name(uid):
    """The model prop's name in the game's data (meshes, drawable, collision): unique per placed model."""
    return "cottp_" + re.sub(r"[^a-z0-9]", "", str(uid).lower())[:16]


def template_name(uid):
    return f"StaticProps:cott:{prop_name(uid)}"


def package_path(uid):
    return f"package\\{jhash(prop_name(uid))}.p3d"


def is_prop(rec):
    return rec.get("type") == "model" and rec.get("build_as") == "prop"


# ------------------------------------------------------------------------------------------------- package
def _rename(data, old, new):
    """Every length-prefixed name in `data` that starts with `old` renamed to start with `new` instead."""
    ob = old.encode("latin-1")
    out, i = bytearray(), 0
    while True:
        j = data.find(ob, i)
        if j == -1:
            break
        n = data[j - 1] if j > 0 else 0
        if j == 0 or n < len(ob) or j + n > len(data):
            out += data[i:j + len(ob)]
            i = j + len(ob)
            continue
        s = data[j:j + n].split(b"\0", 1)[0].decode("latin-1")
        out += data[i:j - 1] + p3d.pack_pstr(new + s[len(old):])
        i = j + n
    out += data[i:]
    return bytes(out)


def _rename_tree(c, old, new):
    if c.id == STATE_CALLBACK:          # sound / effect callbacks: names of the game's own sound objects
        return
    c.data = _rename(c.data, old, new)
    for k in c.children:
        _rename_tree(k, old, new)


def _one_mesh(meshes, name, positions):
    """All meshes' primitive groups in one mesh called `name` (the drawable lists one mesh)."""
    first = meshes[0]
    prims = [k for m in meshes for k in m.children if k.id == PRIM]
    head = [k for k in first.children if k.id == 0x10021]
    tail = [k for k in first.children if k.id in (0x122000, 0x122001, 0x10017, 0x1001D)]
    bounds = roombuild._bounds_chunks(positions)
    return p3d.Chunk(MESH, p3d.pack_pstr(name) + struct.pack("<II", 0, len(prims)), head + prims + tail + bounds)


def build_package(scene, uid, platform_package):
    """(package bytes, info) of a model prop. `scene`: the model in the prop's own space (its pivot at the
    origin, turned and scaled as placed); `platform_package`: the game's platform package (PLATFORM_PACKAGE)."""
    name = prop_name(uid)
    room, info = roombuild.build_room(scene, name)
    textures = [c for c in room.children if c.id == TEXTURE]
    shaders = [c for c in room.children if c.id == SHADER]
    meshes = [c for c in room.children if c.id == MESH]
    if not meshes:
        raise ValueError("the model has nothing to draw (every part is collision only)")
    drawn = [p for m in scene["meshes"] for p in m["pos"]]
    col = next((c for c in room.children if c.id == collision.ID_COLLISION), None)
    cname = f"{name}_COLLISIONShape"
    if col is None:
        # no collision wanted: a tiny triangle under the model (the prop's data needs a collision shape)
        lo = [min(p[a] for p in drawn) for a in range(3)]
        col = collision.build([(0, lo[1] - 50, 0), (0.2, lo[1] - 50, 0), (0, lo[1] - 50, 0.2)], [(0, 2, 1)], cname)
        cpts = drawn
    else:
        cpts = collision.read(col)["verts"]
        col.data = p3d.pack_pstr(cname) + col.data[p3d.read_pstr(col.data, 0)[1]:]
    src = p3d.load(platform_package)
    copied = {}
    for c in src.children:
        if c.id in COPIED:
            k = copy.deepcopy(c)
            _rename_tree(k, PLATFORM_NAME, name)
            copied[c.id] = k
    missing = [hex(i) for i in COPIED if i not in copied]
    if missing:
        raise ValueError(f"the game's platform package has no {missing}")
    # the bounding sphere the game culls and activates the prop by: around everything the model has
    pts = drawn + list(cpts)
    lo = [min(p[a] for p in pts) for a in range(3)]
    hi = [max(p[a] for p in pts) for a in range(3)]
    centre = [(lo[a] + hi[a]) / 2 for a in range(3)]
    radius = max(0.5, max(sum((p[a] - centre[a]) ** 2 for a in range(3)) ** 0.5 for p in pts))

    def sphere(c):
        if c.id == SIM_SPHERE and len(c.data) >= 16:
            c.data = struct.pack("<4f", *centre, radius) + c.data[16:]
        for k in c.children:
            sphere(k)
    sphere(copied[SIM_OBJECT])
    root = p3d.Chunk(p3d.ROOT_ID)
    root.children = textures + shaders + [copied[SKELETON], _one_mesh(meshes, f"{name}Shape", drawn),
                                          copied[COMPOSITE], col, copied[STATE_PROP], copied[OBJECT_ATTR],
                                          copied[SIM_OBJECT]]
    return p3d.dump(root), dict(info, radius=radius)


# ------------------------------------------------------------------------------------------------ template
def clone_platform(script_bytes, items):
    """The platform's template script (`script_bytes`: PLATFORM_LEVEL's NonSpawnableTemplateActor) with a copy of
    the platform template per item (new template name, model name, render type or None): a Platform-class prop
    (one that can follow a path) drawing / colliding with that model (its "obj:<model>" / "<model>" names).
    Returns a luabc proto to pass to luaedit.transplant_templates as a source."""
    main = luabc.load(script_bytes)
    index, _helpers = luaedit.template_index(main)
    if PLATFORM_TEMPLATE not in index:
        raise KeyError(f"{PLATFORM_TEMPLATE} is not in {PLATFORM_LEVEL}'s template script")
    idx = index[PLATFORM_TEMPLATE]
    start = next(pc - 2 for pc, ins in enumerate(main.code)          # LOADK name, GETGLOBAL table, CLOSURE
                 if luabc.decode(ins)[0] == luabc.OP["CLOSURE"] and luabc.decode(ins)[4] == idx)
    end = next(pc + 1 for pc in range(start, len(main.code)) if luabc.decode(main.code[pc])[0] == luabc.OP["CLOSE"])
    block = main.code[start:end]
    for new_template, new, render in items:
        p = copy.deepcopy(main.protos[idx])

        def rename(q):
            q.consts = [(c.replace(PLATFORM_NAME, new) if isinstance(c, str) and PLATFORM_NAME in c else
                         render if render and c == "ERenderObjectType_OBJECT" else c)
                        for c in q.consts]
            for s_ in q.protos:
                rename(s_)
        rename(p)
        main.protos.append(p)
        nidx = len(main.protos) - 1
        code = []
        for ins in block:
            op, a_, b_, c_, bx, _ = luabc.decode(ins)
            if op == luabc.OP["LOADK"] and main.consts[bx] == PLATFORM_TEMPLATE:
                ins = luabc.abx(op, a_, luaedit.const(main, new_template))
            elif op == luabc.OP["CLOSURE"] and bx == idx:
                ins = luabc.abx(op, a_, nidx)
            code.append(ins)
        luaedit.insert(main, luaedit.end_of_main(main), code)
    return main


def template_source(script_bytes, uids):
    """clone_platform for model props: template_name(uid) drawing prop_name(uid) (the model's own package)."""
    return clone_platform(script_bytes, [(template_name(u), prop_name(u), None) for u in uids])


# --------------------------------------------------------------------------------------- moving game props
# A prop of the game (a crate, a rock ...) placed in the editor can move along a path too: it becomes a copy of the
# platform template that draws that prop's own model (its template's "obj:<model>" / "<model>" names, the same
# render type), with the prop's own packages loaded. Its path works as a model prop's.
def moving_template_name(uid):
    return f"StaticProps:cott:cottm_{uid}"


def is_moving_game_prop(rec):
    return rec.get("type") == "prop" and bool((rec.get("path") or {}).get("points")) and not rec.get("model_prop")


def drawable_of(proto):
    """(model name, render type) a prop template draws: its "obj:<model>" constant and ERenderObjectType_*."""
    out = []

    def walk(q):
        out.extend(c for c in q.consts if isinstance(c, str))
        for s_ in q.protos:
            walk(s_)
    walk(proto)
    name = next((c[4:] for c in out if c.startswith("obj:") and len(c) > 4), None)
    render = next((c for c in out if c.startswith("ERenderObjectType_")), None)
    return name, render


def as_moving_record(rec):
    """The "added" record a moving game prop becomes in its level's scripts: its platform copy and its path."""
    out = dict(rec, template=moving_template_name(rec["uid"]), moving_from=rec["template"], path=game_path(rec))
    return out


# --------------------------------------------------------------------------------------------------- paths
# record["path"] of a model prop (the editor's): {"points": [[dx, dy, dz], ...] offsets from the model's place
# (its own place is the first point and isn't stored), "mode": "once" | "back_and_forth",
# "start": "level" | "message", "pause": seconds it stops at each point}.
# There is no speed: the game moves every platform at its own pace. Tested in game (2026-12-02): SetPathSpeed
# (0, 1 / 2 / 8), (8, 8), (8, 0), SetPathPointAdditionalSpeed(8), point durations with wait type 0 and the
# template's numbers after the rotation type (rotation speeds) all moved the same.
PATH_DEFAULTS = {"points": [[4.0, 0.0, 0.0]], "mode": "back_and_forth", "start": "level", "pause": 0.0}
GAME_SPEED = 2.0                    # what the story levels pass to SetPathSpeed
# The game's path settings (Managers.WorldManager; verified in game 2026-12-02 on a moving L1_E3 platform):
#   path type 0 (and 1): back and forth between the ends; 2: round and back to the start.
#   point wait type 0: don't stop; 1: stop for the point's duration; 3: stop for the duration or until a
#   DO_PlatformMessage(name, "NEXT_WAIT_POINT") - duration 0 = until the message (so "once" = the last point waits
#   for a message that never comes).
#   DO_PlatformMessage(name, "PAUSE") holds it where it is, "CONTINUE" sets it going again: "start on a message"
#   pauses it when the level starts (an objective, see core.build_replacements) and the "Move object" action
#   continues it.
WAIT_NONE, WAIT_TIME, WAIT_MESSAGE = 0, 1, 3
MODE_TYPE = {"back_and_forth": 0, "once": 0}


def world_points(rec):
    """The path's points in game space: the model's place, then each stored offset from it."""
    base = [float(v) for v in rec["position"]]
    pts = (rec.get("path") or {}).get("points") or []
    return [base] + [[base[i] + float(p[i]) for i in range(3)] for p in pts]


def game_path(rec):
    """record["path"] in the game's terms for level.platform_path: {points, type, speed, waits, durations}."""
    path = dict(PATH_DEFAULTS, **(rec.get("path") or {}))
    pts = world_points(rec)
    pause = max(0.0, float(path.get("pause") or 0.0))
    waits = [WAIT_TIME if pause > 0 else WAIT_NONE] * len(pts)
    durations = [pause] * len(pts)
    if path.get("mode") == "once":
        waits[-1], durations[-1] = WAIT_MESSAGE, 0.0
    return {"points": pts, "type": MODE_TYPE.get(path.get("mode"), 0), "speed": GAME_SPEED,
            "waits": waits, "durations": durations, "rot_type": 0, "start_paused": path.get("start") == "message"}


def hold_objective(rec):
    """An objective that pauses a model prop set to start on a message as soon as the level runs."""
    return {"uid": f"hold{rec['uid']}", "name": f"{prop_name(rec['uid'])}_Hold", "start": {"type": "level"},
            "on_start": [{"type": "raw", "method": "DO_PlatformMessage", "args": [rec["name"], "PAUSE"]}],
            "during": {"actions": [], "repeat": "cleared", "seconds": 2}, "on_finish": [],
            "complete": {"type": "none"}, "clear_on_finish": True, "repeat": False}


def as_prop_record(rec):
    """The "added" prop record a model prop becomes in its level's scripts (its path with it)."""
    out = {"type": "prop", "uid": rec["uid"], "name": rec["name"], "template": template_name(rec["uid"]),
           "position": [float(v) for v in rec["position"]], "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0],
           "model_prop": True}
    if rec.get("path") and (rec["path"].get("points") or []):
        out["path"] = game_path(rec)
    return out
