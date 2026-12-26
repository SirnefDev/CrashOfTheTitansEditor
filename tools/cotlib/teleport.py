"""Teleport volumes: a trigger box that moves Crash to its destination, the ways the game's own levels do it.

An added volume with role "teleport" (project ledits["added"]):
  {"type": "volume", "role": "teleport", "uid", "name", "position", "rotation", "scale",
   "mode": "fade" | "mojo",
   "destination": [x, y, z], "facing": yaw      where Crash comes out and the way he faces (0 = +Z, pi/2 = +X)
   "portal": [dx, dy, dz], "portal_turn": yaw}  mojo: the portal prop, as an offset from the box's middle

Both modes are the game's own objectives (RESEARCH section 61):
  fade  L4_E1_TeleportVolume1: Crash walks into the box, the screen fades to black and back.
  mojo  L1_E1_MojoRoomReset: the mojo rooms' portal stands in the box; its button prompt starts the same fade.
        Only on foot: on a titan the game's "Mojo_Jack_Enter" message shows instead.
The game ignores a teleport into a room it has not streamed in, so every one of its own teleports goes to a room
listed as adjacent. add_links puts the destination's room on that list.
"""
from . import level as levelmod, luabc, luaedit

ROLE = "teleport"
MODES = {"fade": "Fade to black (walk in)", "mojo": "Mojo room (portal, press the button)"}
PORTAL = "StateProps:global:sp_mojoRoomLocator"
FADE_OUT, FADE_IN = 1.0, 2.0                    # the game's own times
HOLD = 0.6                                      # black a little longer, while the camera flies there (0.3 still showed it on its way)


def G(name):
    return ("global", name)


def is_teleport(a):
    return a.get("type") == "volume" and a.get("role") == ROLE


def teleports(ledits):
    return [a for a in ledits.get("added", []) if is_teleport(a)]


def is_mojo(a):
    return a.get("mode") == "mojo"


def default_portal(scale):
    """The floor under a new box (the editor puts its middle half its half-height above the floor)."""
    return [0.0, -scale[1] / 2, 0.0]


def portal_position(a):
    off = a.get("portal") or default_portal(a["scale"])
    return [float(a["position"][i]) + float(off[i]) for i in range(3)]


def dest_name(a):
    return a["name"] + "_Dest"


def portal_name(a):
    return a["name"] + "_Portal"


def helper_records(a):
    """The added objects a teleport needs besides its box: the destination's locator, the portal."""
    out = [{"uid": a["uid"] + "D", "type": "locator", "name": dest_name(a), "position": list(a["destination"]),
            "rotation": [0.0, float(a.get("facing") or 0.0), 0.0]}]
    if is_mojo(a):
        out.append({"uid": a["uid"] + "P", "type": "prop", "name": portal_name(a), "template": PORTAL,
                    "position": portal_position(a), "rotation": [0.0, float(a.get("portal_turn") or 0.0), 0.0],
                    "scale": [1.0, 1.0, 1.0], "colour": [255.0, 255.0, 255.0]})
    return out


def expand(ledits):
    """ledits with every teleport's helper records added (the same object when there is no teleport)."""
    extra = [r for a in teleports(ledits) for r in helper_records(a)]
    return dict(ledits, added=list(ledits["added"]) + extra) if extra else ledits


def objectives(a):
    """[(name, steps)] of one teleport."""
    inside = ("WAIT_TriggerVolume", [a["name"], G("ETriggeredBy_EITHER_PLAYER")])
    use = ("WAIT_Interaction", [portal_name(a)])
    start = [inside, ("AND", []), use, ("AND", []), ("NOT", []), ("WAIT_Jacking", [])] if is_mojo(a) else [inside]
    out = [(a["name"] + "_Teleport", start + [
        ("DO_LockAllControllers", [True]), ("WAIT_FadeOut", [FADE_OUT]),
        ("DO_TeleportAllPlayers", [dest_name(a)]), ("WAIT_Time", [HOLD]),
        ("WAIT_FadeIn", [FADE_IN]), ("DO_LockAllControllers", [False]),
        ("DO_RestartCurrentObjective", []), ("Done", [])])]
    if is_mojo(a):
        out.append((a["name"] + "_OnFootOnly", [
            inside, ("AND", []), use, ("AND", []), ("WAIT_Jacking", []),
            ("DO_DisplayMessageBar", ["Mojo_Jack_Enter", 5.0]), ("DO_PlayFrontEndSound", [G("EObjectiveSound_1")]),
            ("WAIT_Time", [5.0]), ("DO_RestartCurrentObjective", []), ("Done", [])]))
    return out


def rooms_at(rooms, p, margin=0.01):
    """Every room that contains p (rooms overlap at their seams, and Crash may be in either)."""
    return [r["name"] for r in rooms if levelmod.room_for_point([r], p, margin)]


def links(ledits, rooms):
    """-> ([(room, room it must also stream in)], warnings) for the teleports of a level."""
    adjacent = {r["name"]: set(r["adjacent"]) for r in rooms}
    out, warnings = [], []
    for a in teleports(ledits):
        to = levelmod.room_for_point(rooms, a["destination"])
        if rooms and to is None:
            warnings.append(f"{a['name']}: its destination is outside every room of the level, so it won't work")
            continue
        for src in rooms_at(rooms, a["position"]):
            if src != to and to not in adjacent[src]:
                adjacent[src].add(to)
                out.append((src, to))
    return out, warnings


def add_links(data, pairs):
    """A streamgraph script with rooms added to other rooms' adjacent lists."""
    proto, rec = levelmod.record(data)
    owner, last = {}, {}
    for e in rec.events:
        m = e.path.split(":")[-1]
        if m == "AddRoom" and e.args:
            owner[id(e.result)] = e.args[0]
        elif m == "AddAdjacentRoom" and id(e.self_obj) in owner:
            last[owner[id(e.self_obj)]] = e.pc
    missing = [src for src, _to in pairs if src not in last]
    if missing:
        raise ValueError(f"no adjacent room to copy in {', '.join(missing)}")
    for src, to in sorted(pairs, key=lambda p: -last[p[0]]):        # from the end: earlier positions stay valid
        luaedit.duplicate_call_after(proto, last[src], {0: to})
    return luabc.dump(proto)


def inside(a, p):
    """Is p inside the teleport's box?"""
    from math import cos, sin
    d = [p[i] - a["position"][i] for i in range(3)]
    x, y, z = (float(v) for v in a.get("rotation") or (0, 0, 0))
    if not x and not z:                                             # boxes are turned about Y
        d = [d[0] * cos(y) - d[2] * sin(y), d[1], d[0] * sin(y) + d[2] * cos(y)]
        return all(abs(d[i]) <= abs(a["scale"][i]) for i in range(3))
    r = max(abs(v) for v in a["scale"])                             # tilted: a cautious guess
    return all(abs(v) <= r for v in d)


def loops(ledits):
    """[(teleport, fade teleport)]: comes out inside a box that sends Crash on at once."""
    ts = teleports(ledits)
    return [(a, b) for a in ts for b in ts if not is_mojo(b) and inside(b, a["destination"])]
