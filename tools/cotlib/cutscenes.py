"""Custom cutscenes: a camera that flies through points the author places, with events at each point.

How it runs in the game (the editor's Definitive Edition runtime, tools/de_runtime/cott/cutscenes.cpp):
  - each cutscene becomes objectives of its level (compile_cutscene):
        the cutscene:   start trigger -> lock the controllers -> flag Cott_<id>_Go0 on (the camera starts) ->
                        wait for Cott_<id>_Cam (the camera is through) and every shot's Cott_<id>_Done<i> ->
                        flag Cott_<id>_End on -> unlock the controllers
        each shot with events:  wait for Cott_<id>_At<i> -> its events, in order -> flag Cott_<id>_Done<i> on
    So a shot's events start when the camera gets there and keep running after the camera has moved on.
  - the runtime reads <mod>/cott/cutscenes.txt (runtime_text): the camera points. On Go0 it flies the game's view
    camera along one smooth curve through the points (flight / sample below: the points are a guide, the camera
    doesn't stop at them), staying only where a point has a hold time; sets At<i> as it passes point i and Cam at the
    end, then holds the last view until End is set and hands the camera back (clearing the flags: it can play
    again). The game shows its letterbox and hides the HUD meanwhile.
Named flags (verified in the recompiled game, RESEARCH section 32): one list at 0x824A832C {begin, end, capacity}
of 8-byte entries {name hash (sub_822846C0), byte: 0x80 = on}; DO_SetNamedFlag / WAIT_CheckNamedFlag use it.

Data (project ledits["cutscenes"], list of):
  {"uid", "name",
   "start": an objective start ({"type": "level"} / "objective" / "volume" / "flag" / "jacking" / "jack"), or
            {"type": "action"}: only when an objective's "Play cutscene" action plays it,
   "lock_controls": true,
   "delay": seconds it waits after its start trigger before it plays (default 0),
   "fade": seconds of the fade to black and back when it starts and ends (default FADE; 0 = no fade: the camera
           flies from the player's view to the first point and blends back at the end),
   "points": [{"position": [x, y, z], "rotation": [pitch, yaw, 0] (radians; pitch > 0 looks down),
               "travel": seconds from the previous point (the first: from the game's camera; 0 = cut),
               "hold": seconds the camera stays at the point (default 0: it flies straight through),
               "events": [event...] in the order they run}]}
Events:
  {"type": "trigger", "objective"}   start an objective whose start is "When a cutscene triggers it"
  {"type": "wait", "seconds"}         the camera holds; later events wait
  {"type": "disable_battle", "objective"}  stop a battle: its waves off, every enemy it spawned removed
  {"type": "end_level"}               the level's ending (end music + results screen)
  {"type": "sfx", "group", "entry", "volume"}   play a sound of the game's sound scripts (group = a sound sequence such
                                      as FE_SFX or props' "bombs", entry = one of its sounds); doesn't wait for it
  {"type": "vfx", "template", "position", "rotation", "seconds"}   show an effect (an effect prop, e.g. a campfire or
                                      an explosion) at a point for `seconds` (0: it stays); doesn't wait for it
  {"type": "steer", "objective": battle, "spawn": index of its spawn action, "actor": that enemy's actor name,
   "species", "points": [{"position", "attack": "" | "light" | "heavy" | "special", "target": [x, y, z] | None}]}
                                      walk a battle's titan through points, attacking at some (cotlib/steer.py);
                                      the cutscene waits until it is done
"""
import math
import re

from . import objectives as objmod
from . import steer as steermod

G = objmod.G


FADE = 1.0


def fade_of(cut):
    return max(0.0, float(cut.get("fade", FADE)))


def cut_id(cut):
    """The cutscene's id in flag names: Cott_<id>_Go0 ... (letters and digits of its uid)."""
    return re.sub(r"[^A-Za-z0-9]", "", str(cut.get("uid") or cut["name"]))[:16]


def go_flag(cut, i):
    return f"Cott_{cut_id(cut)}_Go{i}"


def at_flag(cut, i):
    return f"Cott_{cut_id(cut)}_At{i}"


def end_flag(cut):
    return f"Cott_{cut_id(cut)}_End"


def cam_flag(cut):
    """Set by the runtime when the camera has been through every point."""
    return f"Cott_{cut_id(cut)}_Cam"


def done_flag(cut, i):
    """Set by shot i's objective when its events are done."""
    return f"Cott_{cut_id(cut)}_Done{i}"


def sfx_flag(cut, n):
    return f"Cott_{cut_id(cut)}_Sfx{n}"


def sfx_events(cut):
    """[(n, event)] of a cutscene's sound events in running order (flag Cott_<id>_Sfx<n>, runtime line "sfx")."""
    evs = [ev for p in cut.get("points") or [] for ev in p.get("events") or [] if ev.get("type") == "sfx"]
    return list(enumerate(evs))


def vfx_events(cut):
    """[(n, event)] of a cutscene's effect events in running order."""
    evs = [ev for p in cut.get("points") or [] for ev in p.get("events") or [] if ev.get("type") == "vfx"]
    return list(enumerate(evs))


def vfx_flag(cut, n):
    return f"Cott_{cut_id(cut)}_Vfx{n}"


def vfx_names(cut, n):
    """(locator, spawn group, actor name) of effect n."""
    c = cut_id(cut)
    return f"CottVfxL_{c}_{n}", f"CottVfxG_{c}_{n}", f"CottVfx_{c}_{n}"


def locators(cut):
    """[(name, position, rotation)] the cutscene's effects are spawned at (added to spawn_normal)."""
    return [(vfx_names(cut, n)[0], ev["position"], ev.get("rotation") or [0, 0, 0])
            for n, ev in vfx_events(cut) if ev.get("template") and ev.get("position") is not None]


def vfx_props(cut):
    """The effects as prop records, for the build: their templates defined in the level, their packages loaded by
    the rooms around them (as placed props)."""
    return [{"type": "prop", "name": vfx_names(cut, n)[2], "template": ev["template"], "position": list(ev["position"])}
            for n, ev in vfx_events(cut) if ev.get("template") and ev.get("position") is not None]


def shot_objective_name(cut, i):
    return f"Cutscene_{cut['name']}_Shot{i + 1}"


def play_flag(cut_name):
    """Set by an objective's "Play cutscene" action (start type "action")."""
    return f"CottPlay_{cut_name}"


def trigger_flag(objective_name):
    """Set by a cutscene's "trigger" event; the objective's start "cutscene" waits for it."""
    return f"CottTrigger_{objective_name}"


def objective_name(cut):
    return f"Cutscene_{cut['name']}"


def direction(rotation):
    """The way the camera looks: rotation [pitch, yaw, roll] in radians (yaw 0 = +Z, pi/2 = +X, as Crash faces;
    pitch > 0 looks down)."""
    pitch, yaw = float(rotation[0]), float(rotation[1])
    return [math.sin(yaw) * math.cos(pitch), -math.sin(pitch), math.cos(yaw) * math.cos(pitch)]


def rotation_of(d):
    """[pitch, yaw, 0] that looks along direction d."""
    x, y, z = (float(v) for v in d)
    h = math.hypot(x, z)
    return [math.atan2(-y, h), math.atan2(x, z) if h > 1e-9 else 0.0, 0.0]


# -- the camera's flight (the runtime, tools/de_runtime/cott/cutscenes.cpp, does the same) --------------------------
def _smooth(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3.0 - 2.0 * t)


def flight(points, start_pos, start_dir, from_first=False):
    """The camera's flight as phases: ("run", [keys], [durations]) flies through keys (a curve through them, eased in at
    its start and out at its end only), ("hold", seconds) stays, ("cut",) jumps. keys are (pos, dir, point index or
    -1 for the game's camera). A run ends where the camera stops: a point with a hold time, a cut (travel 0), the end."""
    phases = []
    keys = [(list(start_pos), list(start_dir), -1)]
    durs = []
    first = 0
    if from_first and points:           # after a fade to black: the flight starts on the first point
        p = points[0]
        k = (list(p["position"]), direction(p.get("rotation") or [0, 0, 0]), 0)
        phases.append(("cut", k))
        keys = [k]
        if float(p.get("hold", 0.0)) > 0.0:
            phases.append(("hold", float(p["hold"]), 0))
        first = 1
    for i, p in enumerate(points):
        if i < first:
            continue
        k = (list(p["position"]), direction(p.get("rotation") or [0, 0, 0]), i)
        travel = max(0.0, float(p.get("travel", 2.0)))
        if travel <= 0.0:
            if durs:
                phases.append(("run", keys, durs))
            phases.append(("cut", k))
            keys, durs = [k], []
        else:
            keys.append(k)
            durs.append(travel)
        hold = max(0.0, float(p.get("hold", 0.0)))
        if hold > 0.0:
            if durs:
                phases.append(("run", keys, durs))
            phases.append(("hold", hold, i))
            keys, durs = [k], []
    if durs:
        phases.append(("run", keys, durs))
    return phases


def _catmull(p0, p1, p2, p3, u):
    u2, u3 = u * u, u * u * u
    return [0.5 * (2 * b + (-a + c) * u + (2 * a - 5 * b + 4 * c - d) * u2 + (-a + 3 * b - 3 * c + d) * u3)
            for a, b, c, d in zip(p0, p1, p2, p3)]


def _norm(v, fallback=(0.0, 0.0, 1.0)):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n > 1e-6 else list(fallback)


def sample(phases, t):
    """(position, direction, points reached so far, finished) at t seconds into the flight."""
    reached = 0
    pos, d = None, None
    for ph in phases:
        if ph[0] == "cut":
            pos, d = ph[1][0], ph[1][1]
            reached = max(reached, ph[1][2] + 1)
            continue
        if ph[0] == "hold":
            reached = max(reached, ph[2] + 1)
            if t < ph[1]:
                return pos, d, reached, False
            t -= ph[1]
            continue
        keys, durs = ph[1], ph[2]
        total = sum(durs)
        if t >= total:
            pos, d = keys[-1][0], keys[-1][1]
            reached = max(reached, keys[-1][2] + 1)
            t -= total
            continue
        s = _smooth(t / total) * total
        j = 0
        while j < len(durs) - 1 and s >= durs[j]:
            s -= durs[j]
            j += 1
        u = min(1.0, s / durs[j])
        reached = max(reached, keys[j][2] + 1)
        k = [keys[max(0, j - 1)], keys[j], keys[j + 1], keys[min(len(keys) - 1, j + 2)]]
        pos = _catmull(*[x[0] for x in k], u)
        d = _norm(_catmull(*[x[1] for x in k], u), keys[j + 1][1])
        return pos, d, reached, False
    return pos, d, reached, True


def _battle_groups(objectives, name):
    obj = next((o for o in objectives if o.get("name") == name), None)
    if obj is None:
        return None
    return sorted({a["group"] for a in objmod.spawns(obj) if a.get("group")})


def event_steps(ev, level, objectives, warnings, cut_name):
    t = ev.get("type")
    if t == "wait":
        return [("WAIT_Time", [max(0.1, float(ev.get("seconds", 1)))])]
    if t == "trigger":
        if not ev.get("objective"):
            warnings.append(f"cutscene {cut_name}: a trigger event has no objective")
            return []
        return [("DO_SetNamedFlag", [trigger_flag(ev["objective"]), True])]
    if t == "disable_battle":
        name = ev.get("objective")
        groups = _battle_groups(objectives, name)
        if groups is None:
            warnings.append(f"cutscene {cut_name}: battle {name!r} not found")
            return []
        return [("DO_SetNamedFlag", [f"{name}_Active", False])] + [("DO_ClearSpawnGroup", [g]) for g in groups]
    if t == "end_level":
        return [("DO_StartMusic", [f"{level}_music", "cue_end", False]),
                ("DO_GamePlayComplete", [G("EGamePlayType_EPISODE")])]
    warnings.append(f"cutscene {cut_name}: unknown event {t!r} skipped")
    return []


def compile_cutscene(cut, level, objectives=()):
    """-> ([(objective name, steps)], warnings)."""
    warnings = []
    pts = cut.get("points") or []
    if not pts:
        return [], [f"cutscene {cut['name']}: no camera points"]
    start = cut.get("start") or {"type": "action"}
    if start.get("type") == "action":
        steps = [("WAIT_CheckNamedFlag", [play_flag(cut["name"]), True])]
    else:
        steps = objmod._start_steps(start)
    delay = max(0.0, float(cut.get("delay", 0.0)))
    if delay > 0:                        # started, but plays a little later
        steps.append(("WAIT_Time", [delay]))
    lock = cut.get("lock_controls", True)
    if lock:
        steps.append(("DO_LockAllControllers", [True]))
    fade = fade_of(cut)
    if fade > 0:                         # fade to black; the camera starts on the first point; fade back in
        steps.append(("WAIT_FadeOut", [fade]))
    numbers = {(id(ev), j): n for n, ev, j, _sp in steermod.attacks(cut)}
    walks = {(id(ev), j): k for k, ev, j, _sp in steermod.moves(cut)}
    sounds = {id(ev): n for n, ev in sfx_events(cut)}
    effects = {id(ev): n for n, ev in vfx_events(cut)}
    shots = []                   # each shot with events runs them on its own, from when the camera gets there
    for i, p in enumerate(pts):
        evs = p.get("events") or []
        if not evs:
            continue
        sst = [("WAIT_CheckNamedFlag", [at_flag(cut, i), True])]
        for ev in evs:
            if ev.get("type") == "steer":
                sst += steermod.event_steps(ev, cut_id(cut), numbers, objectives, warnings, cut["name"], walks)
            elif ev.get("type") == "vfx":
                if ev.get("template") and ev.get("position") is not None:
                    sst.append(("DO_SetNamedFlag", [vfx_flag(cut, effects[id(ev)]), True]))
                else:
                    warnings.append(f"cutscene {cut['name']}: an effect event has no effect or point")
            elif ev.get("type") == "sfx":
                if ev.get("group") and ev.get("entry"):
                    sst.append(("DO_SetNamedFlag", [sfx_flag(cut, sounds[id(ev)]), True]))
                else:
                    warnings.append(f"cutscene {cut['name']}: a sound event has no sound")
            else:
                sst += event_steps(ev, level, objectives, warnings, cut["name"])
        sst += [("DO_SetNamedFlag", [done_flag(cut, i), True]), ("Done", [])]
        shots.append((i, sst))
    steps.append(("DO_SetNamedFlag", [go_flag(cut, 0), True]))
    if fade > 0:
        steps += [("WAIT_Time", [0.1]), ("WAIT_FadeIn", [fade])]
    steps.append(("WAIT_CheckNamedFlag", [cam_flag(cut), True]))
    steps += [("WAIT_CheckNamedFlag", [done_flag(cut, i), True]) for i, _s in shots]
    steps += steermod.end_steps(cut, objectives)
    if fade > 0:
        steps.append(("WAIT_FadeOut", [fade]))
    steps.append(("DO_SetNamedFlag", [end_flag(cut), True]))
    if fade > 0:
        steps += [("WAIT_Time", [0.1]), ("WAIT_FadeIn", [fade])]
    back = steermod.ai_back_steps(cut, objectives)
    if back:                      # the steered titans' AI only once the camera is back on Crash (and faded in)
        if fade <= 0:
            steps.append(("WAIT_Time", [0.1]))       # the runtime hands the camera back on the End flag
        steps += back
    if lock:
        steps.append(("DO_LockAllControllers", [False]))
    if start.get("type") == "action":
        steps.append(("DO_SetNamedFlag", [play_flag(cut["name"]), False]))
    steps.append(("Done", []))
    vfx = []                     # each effect: spawned when its shot gets there, removed after its time
    for n, ev in vfx_events(cut):
        if not ev.get("template") or ev.get("position") is None:
            continue
        loc, group, actor = vfx_names(cut, n)
        vst = [("WAIT_CheckNamedFlag", [vfx_flag(cut, n), True]), ("DO_SetNamedFlag", [vfx_flag(cut, n), False]),
               ("DO_SpawnProp", [group, actor, ev["template"], loc])]
        secs = float(ev.get("seconds", 3.0))
        if secs > 0:
            vst += [("WAIT_Time", [secs]), ("DO_ClearSpawnGroup", [group])]
        vst.append(("Done", []))
        vfx.append((f"Cutscene_{cut['name']}_Vfx{n + 1}", vst))
    return ([(objective_name(cut), steps)] + [(shot_objective_name(cut, i), s) for i, s in shots] + vfx
            + steermod.watchdog_objectives(cut, cut_id(cut), objectives)), warnings


def runtime_text(level_cuts, objectives_of=None):
    """<mod>/cott/cutscenes.txt for the runtime: [(level, cutscene)]. Tab separated:
        cutscene  <level>  <id>  <number of points>  <fade seconds>
        point     x y z  dx dy dz  travel seconds  hold seconds
        attack    <id> <n> x y z <input event> <titan> [target x y z]   (steer titan attacks, cotlib/steer.py)
        sfx       <id> <n> <sound group> <entry> <volume>"""
    lines = ["# custom cutscenes: cutscene <level> <id> <points>; point x y z dx dy dz travel hold"]
    for level, cut in level_cuts:
        pts = cut.get("points") or []
        if not pts:
            continue
        lines.append("\t".join(["cutscene", level, cut_id(cut), str(len(pts)), f"{fade_of(cut):.3f}"]))
        for p in pts:
            d = direction(p.get("rotation") or [0, 0, 0])
            vals = list(p["position"]) + d + [max(0.0, float(p.get("travel", 2.0))), max(0.0, float(p.get("hold", 0.0)))]
            lines.append("\t".join(["point"] + [f"{float(v):.4f}" for v in vals]))
        lines += steermod.runtime_lines(cut, cut_id(cut), (objectives_of or {}).get(level, ()))
        for n, ev in sfx_events(cut):
            if ev.get("group") and ev.get("entry"):
                lines.append("\t".join(["sfx", cut_id(cut), str(n), ev["group"], ev["entry"],
                                        f"{min(1.0, max(0.0, float(ev.get('volume', 1.0)))):.3f}"]))
    return "\n".join(lines) + "\n"
