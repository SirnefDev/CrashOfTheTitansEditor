"""Steer titan: a cutscene event that walks one titan of a battle through points, with an attack at each point if
wanted, and for a ranged attack a target point the shot flies to (up and down too). The cutscene waits until the
titan is done.

How it runs (docs/RESEARCH.md sections 32, 32b, 32c; verified in game 2026-12-02 on Spike and Eelectric):
  - movement: the game's sequencer (DO_Sequencer_AddSequence_MoveToPosition, Play, WAIT_Sequencer_Done). It only
    works while the titan's AI is not held (DO_AI_SetGuardInfo), so a titan spawned with "AI off" is released first.
  - attacks: AI titans attack like the player, through input events their fight tree checks (CheckInputEvent). The
    cutscene sets flag Cott_<cut id>_Atk<n>; the editor's runtime (cott/cutscenes.cpp, line "attack" in
    cutscenes.txt) makes the titan standing at the point "press" that attack once, fills its special charge for a
    special, and clears the flag when the attack has played. The first press binds the titan (an attack can move it).
  - aiming: the ranged titans' AI shots are Lua snippets in their fight trees (Projectile.bfig: Eelectric, Parafox,
    Stinky; Boss.bfig: Uka Uka). patch_tree() turns each into a call of CottShot / CottShotDir (HELPERS, loaded by the
    template script). Those ask the runtime for the titan's aim target through GetTransformRow(AIM_ROW) (a row that
    doesn't exist: the runtime answers it): with a target, they fire with FireInDirection toward it (its vector is in
    the titan's own frame, y honoured); without one, exactly the original call. Battler's shots are always flat:
    he is aimed by where he stands (no target point).
"""
import math
import re

from . import bfig

EVENTS = {"light": 8, "heavy": 7, "special": 9}          # EInputMapEvent_ATTACK_*
ATTACKS = [("", "No attack (just walk there)"), ("light", "Light attack"), ("heavy", "Heavy attack"),
           ("special", "Special attack")]
# the attacks whose AI version shoots at a target (fight-tree snippets FireProjectile / FireInDirection)
RANGED = {"Characters:Eelectric": {"light"}, "Characters:Parafox": {"light", "special"},
          "Characters:Stinky": {"light", "special"}, "Characters:UkaUkaBoss": {"special"}}
# attacks a steered titan can't do: pressing them crashes the game (a null read in sub_820A0580 the moment Roller's
# light or heavy starts: the game's AI Roller only rolls, those two read something only the player's titan has;
# verified in game 2026-12-03, every other titan does all three)
UNSAFE = {"Characters:Roller": {"light", "heavy"}}
# custom titans (project "titans": copies of a character): {name: source}, set by the editor (GameData), so a copy
# steers like the titan it was made from
custom_bases = {}
TREES = ("fighttrees/Projectile.bfig", "fighttrees/Boss.bfig")
AIM_ROW = 77
AI_RADIUS = 6.0           # DO_AI_SetGuardInfo radii when releasing a held titan (objectives.AI_OFF_RADIUS)
WALK_SPEED = 1.5          # units / second assumed for a walk's time limit (titans walk about 3)
WALK_SLACK = 5.0          # seconds added to it
APPROACH = 1.5            # the last stretch of a walk runs straight along the point's facing, this long

HELPERS = r"""
function CottAimDir(s, ox, oy, oz)
  local a = s.m_Actor
  if a == nil then return nil end
  local t = a:GetTransformRow(77)
  if t == nil or t.x == nil or t.x > 1e29 then return nil end
  local p = a:GetTransformRow(3)
  local wx = t.x - p.x
  local wy = t.y - (p.y + 1.5)
  local wz = t.z - p.z
  local r0 = a:GetTransformRow(0)
  local r1 = a:GetTransformRow(1)
  local r2 = a:GetTransformRow(2)
  return { wx * r0.x + wy * r0.y + wz * r0.z + ox, wx * r1.x + wy * r1.y + wz * r1.z + oy,
           wx * r2.x + wy * r2.y + wz * r2.z + oz }
end
function CottShot(s, a1, a2, a3, a4, off)
  local o = off or {0, 0, 0}
  local d = CottAimDir(s, o[1], o[2], o[3])
  if d ~= nil then
    s:FireInDirection( d, s.m_Actor, a1, a2, a3, a4, nil, 20 )
  elseif off ~= nil then
    s:FireProjectile( s.m_TargetingBehaviour:GetTarget(), s.m_Actor, a1, a2, a3, a4, off )
  else
    s:FireProjectile( s.m_TargetingBehaviour:GetTarget(), s.m_Actor, a1, a2, a3, a4 )
  end
end
function CottShotDir(s, dir, a1, a2, a3, a4, name, power)
  local d = CottAimDir(s, 0, 0, 0)
  if d ~= nil then
    local n = math.sqrt(d[1] * d[1] + d[2] * d[2] + d[3] * d[3])
    d = { d[1] + dir[1] * n, d[2], d[3] }
  else
    d = dir
  end
  s:FireInDirection( d, s.m_Actor, a1, a2, a3, a4, name, power )
end
"""

_A = r" *([^,()]+?) *"
FIRE_AT = re.compile(r"self:FireProjectile\( *self\.m_TargetingBehaviour:GetTarget\(\) *, *self\.m_Actor *,"
                     + ",".join([_A] * 4) + r"(?:, *(\{[^}]*\}) *)?\)")
FIRE_DIR = re.compile(r"self:FireInDirection\( *(\{[^}]*\}) *, *self\.m_Actor *," + ",".join([_A] * 6) + r"\)")


def base_species(species):
    """The game's titan a (custom) species is a copy of; itself for the game's own."""
    for _ in range(8):
        if species not in custom_bases:
            break
        species = custom_bases[species]
    return species


def is_ranged(species, attack):
    return attack in RANGED.get(base_species(species), ())


def attack_ok(species, attack):
    """Whether a steered titan of this species can do this attack (see UNSAFE)."""
    return attack not in UNSAFE.get(base_species(species), ())


def attack_choices(species):
    """[(attack, text)] the editor offers for a steered titan of this species."""
    return [(k, t) for k, t in ATTACKS if not k or attack_ok(species, k)]


def patch_text(text):
    """A shot snippet -> the same with CottShot / CottShotDir calls (None when it has no shot)."""
    new = FIRE_AT.sub(lambda m: "CottShot( self, " + ", ".join(g for g in m.groups() if g) + " )", text)
    new = FIRE_DIR.sub(lambda m: "CottShotDir( self, " + ", ".join(m.groups()) + " )", new)
    return new if new != text else None


def patch_tree(data):
    """The AI's shots of a fight tree (not the jacked titans': the player aims those) call the aim helpers.
    Returns (new data, number of snippets changed)."""
    from . import fighttree
    root = bfig.parse(data)
    recs = list(root.walk())

    def jacked(off):
        best = None
        for r in recs:
            if r.start <= off < r.end and (best is None or r.depth > best.depth):
                best = r
        while best is not None:
            if best.name == "Jacking":
                return True
            best = best.parent
        return False

    todo = []
    for a, b in fighttree._string_records(data):
        text = data[a + 4:b].decode("latin-1")
        new = patch_text(text)
        if new is not None and not jacked(a):
            todo.append((a, text, new))
    out = data
    for a, text, new in reversed(todo):          # from the end: earlier offsets stay valid
        out = bfig.replace_snippet(out, 0, len(out), text.encode("latin-1"), new.encode("latin-1"), at=a + 4)
    if todo:
        bfig.parse(out)
    return out, len(todo)


# -- the cutscene side --------------------------------------------------------------------------------------------
def steer_events(cut):
    """[(point index, event)] of a cutscene's steer events, in the order they run."""
    return [(i, ev) for i, p in enumerate(cut.get("points") or []) for ev in p.get("events") or []
            if ev.get("type") == "steer"]


def attacks(cut):
    """[(n, event, steer point index, steer point)]: the steer points with an attack, numbered in running order
    (flag Cott_<id>_Atk<n>, runtime line "attack ... n ...")."""
    out = []
    for _i, ev in steer_events(cut):
        for j, sp in enumerate(ev.get("points") or []):
            if sp.get("attack") in EVENTS and attack_ok(ev.get("species"), sp.get("attack")):
                out.append((len(out), ev, j, sp))
    return out


def moves(cut):
    """[(k, event, steer point index, steer point)]: every walk, numbered in running order (flags Cott_<id>_Mv<k>,
    Cott_<id>_Stuck<k>, Cott_<id>_Face<k>; runtime lines "move" and "face")."""
    out = []
    for _i, ev in steer_events(cut):
        for j, sp in enumerate(ev.get("points") or []):
            out.append((len(out), ev, j, sp))
    return out


def point_yaw(ev, j, start=None):
    """The way the titan faces at its point j: the point's "yaw" (radians; 0 = +Z, pi/2 = +X, as Crash), or by
    default the way it walked there (from the previous point, or from `start`)."""
    pts = ev.get("points") or []
    sp = pts[j]
    if sp.get("yaw") is not None:
        return float(sp["yaw"])
    prev = pts[j - 1]["position"] if j > 0 else start
    if prev is None:
        return 0.0
    dx, dz = float(sp["position"][0]) - float(prev[0]), float(sp["position"][2]) - float(prev[2])
    return math.atan2(dx, dz) if dx * dx + dz * dz > 1e-6 else 0.0


def walk_limit(ev, j, start=None):
    """Seconds the walk to point j may take before the cutscene gives up on it (the titan is stuck)."""
    pts = ev.get("points") or []
    prev = pts[j - 1]["position"] if j > 0 else start
    if prev is None:
        return 30.0
    d = math.dist([float(v) for v in prev], [float(v) for v in pts[j]["position"]])
    return round(d / WALK_SPEED + WALK_SLACK, 2)


def move_flag(cut_id, k):
    return f"Cott_{cut_id}_Mv{k}"


def stuck_flag(cut_id, k):
    return f"Cott_{cut_id}_Stuck{k}"


def approach_point(sp, yaw):
    """Where the titan walks first so that the last stretch onto its point runs the way the point faces: it arrives
    facing that way (the sequencer turns a titan the way it walks)."""
    x, y, z = (float(v) for v in sp["position"])
    return [x - APPROACH * math.sin(yaw), y, z - APPROACH * math.cos(yaw)]


def aimed(sp, species):
    """The point's shot target, when its attack is the species' ranged one and it has a target."""
    t = sp.get("target")
    return list(t) if t and is_ranged(species, sp.get("attack")) else None


def needs_aim(project):
    """Whether any cutscene aims a ranged shot (then the ranged fight trees get the aim helpers)."""
    for ledits in project.get("levels", {}).values():
        for cut in ledits.get("cutscenes", []):
            for _n, ev, _j, sp in attacks(cut):
                if aimed(sp, ev.get("species")):
                    return True
    return False


def spawn_of(objectives, ev):
    """The battle's spawn action the event steers (None when it is gone)."""
    from . import objectives as objmod
    obj = next((o for o in objectives if o.get("name") == ev.get("objective")), None)
    if obj is None:
        return None, None
    sps = objmod.spawns(obj)
    k = ev.get("spawn", -1)
    if not (0 <= k < len(sps)):
        return obj, None
    return obj, sps[k]


def attack_flag(cut_id, n):
    return f"Cott_{cut_id}_Atk{n}"


def event_steps(ev, cut_id, numbers, objectives, warnings, cut_name, walks=None):
    """Objective steps of one steer event. numbers: {(id(ev), j): n} from attacks(); walks: {(id(ev), j): k} from
    moves(). Each walk: a step behind the point (so the titan arrives facing the point's way) and the point, then
    flag Mv<k> on: the runtime clears it when a titan reaches the point, or past the walk's time limit (a point it
    can't get to; it then sets Stuck<k> and the watchdog objective stops the sequencer). The game's own
    WAIT_Sequencer_Done isn't used: nothing releases it (DO_Sequencer_Stop doesn't), so a stuck titan would hang the
    cutscene forever (verified in game 2026-12-03). Then the point's attack."""
    obj, sp = spawn_of(objectives, ev)
    actor = ev.get("actor") or (sp or {}).get("actor_name")
    if sp is None or not actor:
        warnings.append(f"cutscene {cut_name}: steer titan: its titan ({ev.get('objective')!r} #{ev.get('spawn')}) "
                        "is gone; skipped")
        return []
    if sp.get("actor_name") != actor:
        warnings.append(f"cutscene {cut_name}: steer titan: {ev.get('objective')} enemy #{ev.get('spawn')} has no "
                        f"actor name {actor!r}; skipped")
        return []
    steps = []
    for j, p in enumerate(ev.get("points") or []):
        if p.get("attack") in EVENTS and not attack_ok(ev.get("species"), p["attack"]):
            warnings.append(f"cutscene {cut_name}: steer titan {actor} point {j + 1}: "
                            f"{base_species(ev.get('species') or '').split(':')[-1]} can't do a steered "
                            f"{p['attack']} attack (it crashes the game); it just walks there")
    from . import objectives as objmod
    if sp.get("ai", True) is False or objmod.sight(sp):    # a held titan doesn't follow the sequencer: release it
        loc = sp.get("locator") or ""
        steps.append(("DO_AI_SetGuardInfo", [actor, False, loc, loc, AI_RADIUS, AI_RADIUS]))
    steps.append(("DO_Sequencer_Enable", [actor]))
    # unaware of Crash while steered: an aware titan turns to face him while it attacks, over the point's facing
    # (Scorporilla's special in the user's level turned from -10 to -172 degrees; unaware it kept -10, verified in game
    # 2026-12-03); ai_back_steps makes it aware again
    steps.append(("DO_AI_SetAwarenessState", [actor, objmod.G("ENPCAwarenessState_UNAWARE")]))
    start = sp.get("position")
    for j, p in enumerate(ev.get("points") or []):
        x, y, z = (float(v) for v in p["position"])
        k = (walks or {}).get((id(ev), j))
        ax, ay, az = approach_point(p, point_yaw(ev, j, start))
        if j > 0:       # the last walk may still count as running (it ends near the point): a new Play is ignored
            steps.append(("DO_Sequencer_Stop", [actor]))
        steps += [("DO_Sequencer_AddSequence_MoveToPosition", [actor, ax, ay, az, 1.0, False]),
                  ("DO_Sequencer_AddSequence_MoveToPosition", [actor, x, y, z, 1.0, False]),
                  ("DO_Sequencer_Play", [actor])]
        if k is not None:
            f = move_flag(cut_id, k)
            steps += [("DO_SetNamedFlag", [f, True]), ("WAIT_CheckNamedFlag", [f, False])]
        else:
            steps.append(("WAIT_Sequencer_Done", [actor]))
        n = numbers.get((id(ev), j))
        if n is not None:
            f = attack_flag(cut_id, n)
            steps += [("DO_SetNamedFlag", [f, True]), ("WAIT_CheckNamedFlag", [f, False])]
    return steps


def watchdog_objectives(cut, cut_id, objectives=()):
    """[(objective name, steps)]: per walk, one that stops the titan's sequencer when the runtime says the walk is
    stuck (a point it can't reach: the game's WAIT_Sequencer_Done would wait forever and the cutscene never end)."""
    out = []
    for k, ev, j, _sp in moves(cut):
        actor = ev.get("actor")
        if actor:
            out.append((f"Cutscene_{cut['name']}_Walk{k + 1}",
                        [("WAIT_CheckNamedFlag", [stuck_flag(cut_id, k), True]), ("DO_Sequencer_Stop", [actor]),
                         ("DO_SetNamedFlag", [stuck_flag(cut_id, k), False]), ("Done", [])]))
    return out


def end_steps(cut, objectives=()):
    """When the cutscene ends, before its fade-out: the steered titans' sequencers stopped and released."""
    steps = []
    for actor in _steered_actors(cut):
        steps += [("DO_Sequencer_Stop", [actor]), ("DO_Sequencer_Disable", [actor])]
    return steps


def ai_back_steps(cut, objectives=()):
    """Once the camera is back on Crash (after the cutscene's End and fade-in): the steered titans' AI as it was set
    for them - aware of the player again (verified needed: a titan left as the sequencer had it stood still), or held
    again for one spawned with AI off. Done earlier, the titan turned to Crash while the cutscene faded out."""
    from . import objectives as objmod
    steps = []
    for actor in _steered_actors(cut):
        ev = next(e for _i, e in steer_events(cut) if e.get("actor") == actor)
        _obj, sp = spawn_of(objectives, ev)
        loc = (sp or {}).get("locator") or ""
        if sp is not None and sp.get("ai", True) is False:
            steps.append(("DO_AI_SetGuardInfo", [actor, True, loc, loc, AI_RADIUS, AI_RADIUS]))
        elif sp is not None and objmod.sight(sp):      # its own sight: that decides whether it sees Crash
            steps.append(("DO_AI_SetGuardInfo", [actor, True, loc, loc, *objmod.sight(sp)]))
        else:       # aware of the player (a titan spawned not attacking stays unaware); no guard info: even "off"
                    # with an area keeps the titan near that spot (seen in game 2026-12-03)
            steps.append(("DO_AI_SetAwarenessState", [actor, objmod.G("ENPCAwarenessState_AWARE")]))
    return steps


def _steered_actors(cut):
    return list(dict.fromkeys(ev.get("actor") for _i, ev in steer_events(cut) if ev.get("actor")))


def runtime_lines(cut, cut_id, objectives=()):
    """cutscenes.txt lines: attack <id> <n> <x y z> <event> <titan> [<target x y z>];
    move <id> <k> <time limit> <point x y z>."""
    lines = []
    for k, ev, j, sp in moves(cut):
        _obj, spawn = spawn_of(objectives, ev)
        start = (spawn or {}).get("position")
        lines.append("\t".join(["move", cut_id, str(k), f"{walk_limit(ev, j, start) + APPROACH:.2f}"]
                               + [f"{float(v):.4f}" for v in sp["position"]]))
    for n, ev, _j, sp in attacks(cut):
        vals = ["attack", cut_id, str(n)] + [f"{float(v):.4f}" for v in sp["position"]]
        vals += [str(EVENTS[sp["attack"]]), ev.get("actor") or f"{cut_id}_{n}"]
        t = aimed(sp, ev.get("species"))
        if t:
            vals += [f"{float(v):.4f}" for v in t]
        lines.append("\t".join(vals))
    return lines
