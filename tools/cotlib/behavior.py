"""Behavior graphs of fully custom titans: what the titan does when nobody rides it (docs/RESEARCH.md §57).

cfg["behavior"] = {"nodes": [{"id", "type", "x", "y", ...settings}], "wires": [[from id, to id], ...], "next": id}
"next" is the id of the next node: ids are never used again, so a spawned enemy's own radiuses (an objective's spawn
action, "radii": {species: {node id: radius}}) can't end up at another node.
cfg["behavior_on"] = the titan is driven by its graph (else by the game AI in cfg["ai"], as before graphs existed)

A wire carries a signal that is on or off, from a node's right side to another node's left side. Several wires may go
into one node: it is on while any of them is on (AND: all of them). The rules are in
tools/de_runtime/cott/behavior_graph.h, which the runtime runs; the editor only draws and writes the graph.
"""
import copy
import re

# "step1", "step2", ... = one step of the titan's combo on its own
ATTACKS = {"combo": "Full combo", "heavy": "Heavy attack", "special": "Special attack", "guard": "Guard attack"}
STEP = re.compile(r"step([1-9]\d?)$")
OLD_ATTACKS = {"swipe": "step1"}
STEPS = 49                      # species.STEP_MAX

# What a Detect node can look for. name -> (label, bits); behavior_graph.h gets the bits.
BITS = {"guard": 1, "light": 2, "heavy": 4, "special": 8, "spin": 16, "dodge": 32, "jump": 64}
ACTIONS = {
    "guard": ("Guard", BITS["guard"]),
    "light": ("Light attack", BITS["light"]),
    "heavy": ("Heavy attack", BITS["heavy"]),
    "special": ("Special attack (on a titan)", BITS["special"]),
    "spin": ("Spin attack", BITS["spin"]),
    "attack": ("Any attack", BITS["light"] | BITS["heavy"] | BITS["special"] | BITS["spin"]),
    "dodge": ("Dodge", BITS["dodge"]),
    "jump": ("Jump", BITS["jump"]),
}

# type -> (title, takes a signal, gives a signal, settings with their defaults)
TYPES = {
    "radius": ("Radius", False, True, {"name": "", "radius": 5.0, "inverted": False, "fixed": False}),
    "walk": ("Walk", True, False, {"inverted": False, "stop": 2.5, "keep": 1.0}),
    "return": ("Return", True, False, {}),
    "attack": ("Attack", True, True, {"attack": "step1", "rest": 0.5}),
    "guard": ("Guard", True, True, {"seconds": 2.0, "pause": 0.0}),
    "damage": ("Damage taken", False, True, {}),
    "guardhit": ("Guard hit", False, True, {}),
    "detect": ("Detect", False, True, {"action": "guard", "again": 1.0}),
    "and": ("AND", True, True, {}),
    "or": ("OR", True, True, {}),
    "not": ("NOT", True, True, {}),
    "chance": ("Chance", True, True, {"percent": 50.0, "every": 1.0}),
}
LIMITS = {"radius": (0.5, 200.0), "stop": (0.0, 50.0), "keep": (0.0, 60.0), "rest": (0.0, 60.0),
          "percent": (0.0, 100.0), "every": (0.1, 60.0), "seconds": (0.1, 60.0), "pause": (0.0, 60.0), "again": (0.1, 60.0)}
NAME_MAX = 24                   # letters of a radius's name
WAITS = ("attack", "guard")     # their signal comes later, from the game: they may close a loop


def choices(key, cfg=None):
    """[(value, label)] of a node's drop-down setting."""
    if key == "action":
        return [(k, label) for k, (label, _bits) in ACTIONS.items()]
    n = len(cfg["combo"]) if cfg else 1
    return [(f"step{i}", f"Combo step {i}") for i in range(1, min(n, STEPS)+1)]+list(ATTACKS.items())


def label(key, value):
    if key == "action":
        return ACTIONS[value][0]
    m = STEP.match(value)
    return f"Combo step {m[1]}" if m else ATTACKS[value]


def node(kind, x=0.0, y=0.0, id=None, **settings):
    return {"id": id, "type": kind, "x": float(x), "y": float(y), **copy.deepcopy(TYPES[kind][3]), **settings}


def _next(graph):
    return max(graph.get("next", 1), 1+max((n["id"] for n in graph["nodes"]), default=0))


def add(graph, kind, x, y, **settings):
    n = node(kind, x, y, _next(graph), **settings)
    if kind == "radius":
        n["name"] = free_name(graph, n["name"])
    graph["nodes"].append(n)
    graph["next"] = n["id"]+1
    return n


def radiuses(graph):
    """The graph's Radius nodes, from top to bottom."""
    return sorted((n for n in graph["nodes"] if n["type"] == "radius"), key=lambda n: (n["y"], n["x"]))


def free_name(graph, wanted="", but=None):
    """The name for a radius (not counting node `but`): as wanted, with a number if another one has it already."""
    wanted = " ".join(str(wanted or "").split())[:NAME_MAX].strip()
    taken = {n["name"].lower() for n in graph["nodes"] if n["type"] == "radius" and n["id"] != but}
    if wanted and wanted.lower() not in taken:
        return wanted
    stem = re.sub(r" \d+$", "", wanted)[:NAME_MAX-4] or "Radius"
    k = 2 if wanted else 1
    while f"{stem} {k}".lower() in taken:
        k += 1
    return f"{stem} {k}"


def remove(graph, ids):
    ids = set(ids)
    graph["nodes"][:] = [n for n in graph["nodes"] if n["id"] not in ids]
    graph["wires"][:] = [w for w in graph["wires"] if not ids & set(w)]


def _reaches(graph, start, goal):
    """Whether a signal from start gets to goal within one step (an Attack's or Guard's output comes later)."""
    kinds = {n["id"]: n["type"] for n in graph["nodes"]}
    todo, seen = [start], set()
    while todo:
        at = todo.pop()
        if at == goal:
            return True
        if at in seen or kinds[at] in WAITS:
            continue
        seen.add(at)
        todo += [b for a, b in graph["wires"] if a == at]
    return False


def refusal(graph, a, b):
    """Why a wire from node a to node b can't be drawn, or ""."""
    kinds = {n["id"]: n["type"] for n in graph["nodes"]}
    if a not in kinds or b not in kinds:
        return "That node is gone."
    if not TYPES[kinds[a]][2]:
        return f"{TYPES[kinds[a]][0]} gives no signal."
    if not TYPES[kinds[b]][1]:
        return f"{TYPES[kinds[b]][0]} takes no signal."
    if [a, b] in graph["wires"]:
        return "These nodes are already connected."
    if kinds[a] not in WAITS and _reaches(graph, b, a):
        return "This would feed the signal back into itself. Only an Attack or a Guard can close a loop."
    return ""


def connect(graph, a, b):
    why = refusal(graph, a, b)
    if not why:
        graph["wires"].append([a, b])
    return why


def clean(graph):
    """A graph read from a file, made safe: known node types, settings in range, no broken wires."""
    out = {"nodes": [], "wires": []}
    used = set()
    for n in (graph or {}).get("nodes", []):
        if n.get("type") not in TYPES or not isinstance(n.get("id"), int) or n["id"] in used:
            continue
        used.add(n["id"])
        fresh = node(n["type"], n.get("x", 0), n.get("y", 0), n["id"])
        for key, default in TYPES[n["type"]][3].items():
            value = n.get(key, default)
            if isinstance(default, bool):
                value = bool(value)
            elif isinstance(default, float):
                lo, hi = LIMITS[key]
                value = min(hi, max(lo, float(value)))
            elif key == "action":
                value = value if value in ACTIONS else default
            elif key == "name":
                value = str(value or "")
            else:
                value = OLD_ATTACKS.get(value, value)
                if value not in ATTACKS and not STEP.match(str(value)):
                    value = default
            fresh[key] = value
        out["nodes"].append(fresh)
    named = {"nodes": []}
    radii = [n for n in out["nodes"] if n["type"] == "radius"]
    for n in sorted(radii, key=lambda n: not n["name"].strip()):    # one without a name gets what the others leave
        n["name"] = free_name(named, n["name"])
        named["nodes"].append(n)
    out["next"] = _next({"nodes": out["nodes"], "next": int((graph or {}).get("next", 1))})
    for a, b in (graph or {}).get("wires", []):
        connect(out, a, b)
    return out


def problems(graph, cfg=None):
    """[(node id or None, text)]: what won't do anything in the game."""
    out = []
    fed = {b for _a, b in graph["wires"]}
    used = {a for a, _b in graph["wires"]}
    if not any(n["type"] in ("walk", "return", "attack", "guard") for n in graph["nodes"]):
        out.append((None, "Nothing to do yet: add a Walk, Return, Attack or Guard node, or the titan just stands there."))
    guards = any(n["type"] == "guard" and n["id"] in fed for n in graph["nodes"])
    for n in graph["nodes"]:
        title, takes, gives, _s = TYPES[n["type"]]
        if takes and n["id"] not in fed and n["type"] != "not":
            out.append((n["id"], f"{title}: no signal reaches this node."))
        if gives and n["type"] not in WAITS and n["id"] not in used:
            out.append((n["id"], f"{title}: its signal goes nowhere."))
        if n["type"] == "attack" and n["attack"] == "guard" and cfg is not None and not cfg.get("guard_attack"):
            out.append((n["id"], "Guard attack: turn it on in the Guard tab first."))
        m = STEP.match(n["attack"]) if n["type"] == "attack" else None
        if m and cfg is not None and int(m[1]) > len(cfg["combo"]):
            out.append((n["id"], f"Combo step {m[1]}: this titan's combo has only {len(cfg['combo'])}. "
                                 "It uses the last step."))
        if n["type"] == "guardhit" and not guards:
            out.append((n["id"], "Guard hit: this titan never guards. Add a Guard node."))
    return out


def starter(kind="Run and attack", first=1):
    """A graph to begin with. The names are the game AIs' that the old Behavior drop-down had. first: its first node's id."""
    g = {"nodes": [], "wires": [], "next": first}

    def put(kind, x, y, **settings):
        return add(g, kind, x, y, **settings)["id"]

    def wire(*pairs):
        for a, b in pairs:
            if connect(g, a, b):
                raise ValueError("bad starter graph")
    if kind == "Run and attack":
        sees, far, near = put("radius", 0, 0, radius=25.0, name="Sight"), \
            put("radius", 0, 80, radius=4.5, inverted=True, name="Walk until"), put("radius", 0, 180, radius=4.5, name="Attack range")
        both, walk = put("and", 170, 40), put("walk", 340, 40)
        combo, maybe, heavy = put("attack", 170, 180, attack="combo"), put("chance", 340, 180, percent=40.0), \
            put("attack", 510, 180, attack="heavy")
        wire((sees, both), (far, both), (both, walk), (near, combo), (combo, maybe), (maybe, heavy))
    elif kind == "Keep your distance":
        close, reach = put("radius", 0, 0, radius=8.0, name="Too close"), put("radius", 0, 100, radius=20.0, name="Attack range")
        away, special = put("walk", 220, 0, inverted=True), put("attack", 220, 100, attack="special", rest=2.0)
        wire((close, away), (reach, special))
    elif kind == "Stay and attack":
        near = put("radius", 0, 0, radius=6.0, name="Attack range")
        swipe, maybe, special = put("attack", 170, 0, attack="step1"), put("chance", 340, 0, percent=30.0), \
            put("attack", 510, 0, attack="special")
        wire((near, swipe), (swipe, maybe), (maybe, special))
    elif kind == "Defend and counter":
        far, near = put("radius", 0, 0, radius=4.0, inverted=True, name="Walk until"), \
            put("radius", 0, 80, radius=4.5, name="Attack range")
        walk, swipe = put("walk", 170, 0), put("attack", 170, 80, attack="step1", rest=1.5)
        attacks, maybe = put("detect", 0, 180, action="attack"), put("chance", 170, 180, percent=60.0)
        guard, hit = put("guard", 340, 180), put("guardhit", 0, 260)
        combo = put("attack", 170, 260, attack="combo")
        guards, heavy = put("detect", 0, 340, action="guard"), put("attack", 170, 340, attack="heavy")
        wire((far, walk), (near, swipe), (attacks, maybe), (maybe, guard), (hit, combo), (guards, heavy))
    return g


STARTERS = ("Run and attack", "Stay and attack", "Keep your distance", "Defend and counter", "Empty")


def active(cfg):
    return bool(cfg.get("behavior_on") and cfg.get("behavior"))


def reach(cfg):
    """How far away the titan has to notice Crash: its widest radius."""
    return max([n["radius"] for n in cfg["behavior"]["nodes"] if n["type"] == "radius"], default=0.0)


def territory(cfg):
    """How far apart the titan and Crash can be with both of them inside its widest fixed radius."""
    return 2*max([n["radius"] for n in cfg["behavior"]["nodes"] if n["type"] == "radius" and n.get("fixed")], default=0.0)


def own_radii(a, graph):
    """{node id: radius} a spawn action sets itself for its titan's graph, where that differs from the graph."""
    out = {}
    mine = (a.get("radii") or {}).get(a.get("species")) or {}
    for n in graph["nodes"]:
        if n["type"] == "radius" and str(n["id"]) in mine:
            lo, hi = LIMITS["radius"]
            r = min(hi, max(lo, float(mine[str(n["id"])])))
            if abs(r-n["radius"]) > 1e-3:
                out[n["id"]] = r
    return out


def spawned(project, t):
    """[(spawn action, its own radiuses)] of the enemies the project's objectives spawn of titan t that have any."""
    from . import objectives
    cfg = t.get("custom_rig") or {}
    if not active(cfg):
        return []
    graph = clean(cfg["behavior"])
    found = [(a, own_radii(a, graph)) for ledits in (project.get("levels") or {}).values()
             for obj in ledits.get("objectives") or [] for a in objectives.spawns(obj) if a.get("species") == t["name"]]
    return [(a, own) for a, own in found if own]


def as_spawned(cfg, own):
    """The titan's settings with one spawned enemy's own radiuses."""
    graph = dict(cfg["behavior"], nodes=[dict(n, radius=own.get(n["id"], n["radius"])) if n["type"] == "radius" else n
                                         for n in cfg["behavior"]["nodes"]])
    return dict(cfg, behavior=graph)


def uses(cfg, kind):
    return active(cfg) and any(n["type"] == kind for n in cfg["behavior"]["nodes"])


def span(cfg, n):
    """(first, last) combo step an Attack node plays, or None. A step the titan doesn't have: its last one."""
    m, have = STEP.match(n["attack"]), min(len(cfg["combo"]), STEPS)
    if n["attack"] == "guard" and not cfg.get("guard_attack"):
        return 1, 1
    if n["attack"] == "combo":
        return 1, have
    return (min(int(m[1]), have),)*2 if m else None


def steps(cfg):
    """The steps after the first (1 = the second) that the graph plays: each needs its own attack in the fight tree."""
    spans = [span(cfg, n) for n in clean(cfg["behavior"])["nodes"] if n["type"] == "attack"]
    return sorted({i-1 for s in spans if s for i in range(s[0], s[1]+1) if i > 1})


def name_id(text):
    """The number the game knows a name by (sub_822845A0). A spawned enemy is known by its locator's: each has its own."""
    out = 0
    for c in text.encode("latin-1"):
        out = (out*65599 & 0xFFFFFFFFFFFFFFFF) ^ c
    return out


def runtime_text(project, identifier):
    """<mod>/cott/behavior.txt. Nodes from top to bottom, then left to right: the runtime takes the first of two
    attacks that are otherwise equal."""
    out = []
    for t in project.get("titans", []):
        cfg = t.get("custom_rig")
        if not cfg or not active(cfg):
            continue
        graph = clean(cfg["behavior"])
        nodes = sorted(graph["nodes"], key=lambda n: (n["y"], n["x"]))
        at = {n["id"]: i for i, n in enumerate(nodes)}
        out.append(f"titan {identifier(t)}")
        for n in nodes:
            k = n["type"]
            settings = {"radius": lambda: f" {n['radius']:g} {int(n['inverted'])} {int(n['fixed'])}",
                        "walk": lambda: f" {int(n['inverted'])} {n['stop']:g} {n['keep']:g}",
                        "attack": lambda: " {} {:g} {} {}".format(*attack(cfg, n)),
                        "guard": lambda: f" {n['seconds']:g} {n['pause']:g}",
                        "detect": lambda: f" {ACTIONS[n['action']][1]} {n['again']:g}",
                        "chance": lambda: f" {n['percent']:g} {n['every']:g}"}.get(k, str)
            out.append(f"node {k}{settings()}")
        out += [f"wire {at[a]} {at[b]}" for a, b in graph["wires"]]
        out += [f"spawn {name_id(a['locator']):016x} {identifier(t)}"+"".join(f" {at[i]} {r:g}" for i, r in own.items())
                for a, own in spawned(project, t)]
    return "".join(line+"\n" for line in out)


def attack(cfg, n):
    """(kind, rest, first step, last step) for the runtime. No guard attack on this titan: its first swipe."""
    s = span(cfg, n)
    if not s:
        return n["attack"], n["rest"], 0, 0
    return "combo" if n["attack"] == "combo" else f"step{s[0]}", n["rest"], *s


# -- what Crash is doing: the names of the moves in the game's fight trees, his own and those of the titans he rides
TREES = ("crash", "bear", "boss", "captain", "projectile", "strong")
_THROUGH = re.compile(r"^(Normal|Charged|EarlyOut|SpiderForm|TransformToBiped|BeatCycle|Slam|ContinueAttack|.*Loop(Intro)?)$")
_MOVES = [(re.compile(pattern), move) for pattern, move in (
    (r"Cooldown|Recover", None),
    (r"SpinToDizzy|Dizzy", None),
    (r"SpinAttack", "spin"),
    (r"^Dodge", "dodge"),
    (r"^(Jump|JumpPadJump|AutoSlideJump|Hover|SlideJump|SlideAirJump)$|JumpingWithRail$", "jump"),
    (r"AttackSpecial|SpecialAttack|FireSpecial", "special"),
    (r"HeavyAttack|AttackHeavy|LightToHeavy|KickNuts|BoardSlam|HeavyLoop", "heavy"),
    (r"AttackLight|LightAttack|JabAttack|AimAttack|SquishedAttack|LightPS2", "light"),
    (r"^(BlockStart|Block|AttackBlocked|JackedBlock|JackedBlockIdle|JackedAttackBlocked|JackedBattlerBlock|"
     r"SquishedCycleGround)$", "guard"),
)]


def moves(data, tree):
    """{record index: name in BITS} of a fight tree file: the nodes in which Crash (or the titan he rides) does it."""
    from . import bfig
    out = {}
    for i, r in enumerate(bfig.parse(data).walk(), 1):
        names, q = [], r
        while q is not None and q.type != bfig.TREE:
            if q.type != bfig.EXIT:
                names.append((q.type in bfig.SUBTYPE_BLOCKS or q.type == bfig.BLOCK, q.name))
            q = q.parent
        if r.type in bfig.SUBTYPE_BLOCKS or r.type in (bfig.EXIT, bfig.BLOCK):
            continue
        if tree != "crash" and not any("Jack" in name for _b, name in names):
            continue            # the AI's half
        for k, (block, name) in enumerate(names):
            found = next((move for pattern, move in _MOVES if pattern.search(name)), "") if not block else ""
            if name == "HeavyAttackNormal" and any(n == "JackedBlock" for _b, n in names[k+1:k+3]):
                found = "light"         # a custom titan's guard attack (species.GUARD)
            if found:
                out[i] = found
            if found or found is None or not block and not _THROUGH.match(name):
                break
    return out


def moves_text(read):
    """<mod>/cott/moves.txt: "tree index bits" per node. read(path) -> the fight tree as the game will load it."""
    out = []
    for tree in TREES:
        data = read(f"fighttrees/{tree}.bfig")
        out += [f"{tree} {i} {BITS[move]}\n" for i, move in moves(data, tree).items()] if data else []
    return "".join(out)
