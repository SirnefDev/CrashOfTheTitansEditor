"""Rolling (Rhinoroller's special and his forced roll on slide floors) for custom titans. RESEARCH section 55.

Stock Roller (Bear.bfig 436 -> 449 -> 459): the jacked roll is the game's ground-roll controller
(CControllerGroundRollBehaviour), switched on by NPCBase.EnterStateGroundRoll, with an attack volume held while it
lasts. Only the actor class `Roller` carries that behaviour, so a custom titan that rolls is spawned as a private
class: Strong (or Battler, when the titan has a projectile launcher) plus the behaviour.

Forced roll: Roller's exit 109 (ExitSlidyFloor) sends the jacked titan into the same roll whenever the floor is a
slide (the mask-grind sections). Custom titans get a private copy of a heavy attack node (species.ROLL), taken by the
runtime (cott/species.cpp) while the floor slides.
"""
import numpy as np
from . import rig, titans

ACTION = "Forced Roll"
CLIP = "Roll"
FREE = "roll"                       # _animation: no Motion_Root track, the roll controller moves the titan
LENGTH = 31                         # the forced roll timeline's first length
KINDS = ("VFX", "Hitbox", "Sound")  # the keys it takes
FRAMES = 13                         # one turn, first pose = last pose (Roller: 11)
VOLUME = dict(name="Roll", radius=1.3, damage=20, statuses=["Knockover"])
# Roller's own effects while he rolls: (effect, bone). The horn and spike ones are cut to his shape.
EFFECTS = (("cha_fx_roller_special_blur", "Pelvis"), ("cha_fx_roller_special_grnd_fx", "Motion_Root"),
           ("cha_fx_roller_special_fire", "Pelvis"))
# Roller's own attack record while he rolls (Bear.bfig 450); each Hitbox key's volume goes into it.
ATTACK = "self:Attack( true, [[AttackingShape]], 55, 20, 30, [[JackedRollerSpecial]], 80 )"
SOUNDS = ("roller_attack_heavy", "burst")

# Behaviour counts of the parents (bc_classes: NPCBase 32, NPCBaseJackable +3, Strong +1, Battler +2).
CLASSES = {"Strong": ("CottRollStrong", 36), "Battler": ("CottRollBattler", 38)}

HELPERS = titans.NOTES + """
local function make(name,parent,count)
  if not isclass(name) then objectManager:createScriptedClass(name,parent) end
  getfenv(0)[name].Initialize = function(self,a)
    self:SetNumBehaviours(count)
    parent.Initialize(self,a)
    self:AddBehaviour(new(CControllerGroundRollBehaviour,self),'m_ControllerGroundRollBehaviour')
    self:SetDefaultActive()
  end
end
""" + "".join(f"make('{name}',{parent},{count + 1})\n" for parent, (name, count) in CLASSES.items()) + """
local rolling = CottNotes()
-- The game applies SetDesiredActive only when a fight-tree node changes; a key starts in the middle of one.
local function control(s,on)
  s.m_ControllerGroundBehaviour:SetDesiredActive(not on)
  s.m_ControllerGroundBehaviour:SetActive(not on)
  s.m_ControllerGroundRollBehaviour:SetActive(on)
end
function CottRollOn(s,jacked)
  if rolling[s] then return end
  rolling[s] = true
  s.m_PhysicsBehaviour:EnableEllipsoidReflection(true)  -- off (attacks turn it off) he sticks to creases of the floor
  s:EnterStateGroundRoll()
  control(s,true)
  if jacked then
    s:AllowOrientationRequests(EOrientationRequest_ALL,true)
    s.m_DamageableBehaviour:SetBlockThreshold(20)
    s.m_CollectorBehaviour:SetAutoCollecting(true)
  end
end
function CottRollOff(s,jacked,stop)
  if not rolling[s] then return end
  -- the forced roll's node starts again (the runtime, see rounds): he keeps rolling
  if jacked and s.m_Actor:GetTransformRow(79).y > .5 then return end
  rolling[s] = nil
  s:ExitStateGroundRoll()
  control(s,false)
  if stop then s:ClearVelocityXZ() end   -- Roller stands still at once; the roll's speed would carry him on
  if jacked then
    s:AllowOrientationRequests(EOrientationRequest_ALL,false)
    s.m_DamageableBehaviour:SetBlockThreshold(0)
    s.m_CollectorBehaviour:SetAutoCollecting(false)
  end
end
"""


def helpers(blocks):
    """blocks: a titan has its own block values (blocking.py), so the roll's go through CottBlock too."""
    return HELPERS.replace("s.m_DamageableBehaviour:SetBlockThreshold(", "CottBlock(s,") if blocks else HELPERS


def keys(cfg):
    return [e for e in cfg.get("special_events", ()) if e["mode"] == "Roll"]


def forced(cfg):
    return bool(cfg.get("forced_roll")) and bool(cfg.get("animation_keys", {}).get(ACTION))


def migrate(cfg, model=None):
    """The forced roll's settings and its timeline (kept while it is off): VFX, Hitbox and Sound keys over a clip
    that repeats for as long as the floor slides."""
    from .actiontracks import BANKS
    cfg.setdefault("forced_roll", False)
    cfg.setdefault("forced_roll_speed", 1.)
    for action in ("Special", ACTION):
        riders = cfg.setdefault("roll_rider", {})
        full = rider(cfg, action)
        if not isinstance(riders.get(action), dict):
            riders[action] = {}
        part = riders[action]           # kept: the Studio's controls hold on to it
        part.update(full)
        if model is not None and part["joint"] not in model.names:
            part["joint"] = ""
    if model is not None and cfg.get("forced_roll_clip") not in model.clips:
        cfg["forced_roll_clip"] = clip(model) or cfg["actions"]["Idle"]
    for bank in BANKS:
        cfg.setdefault(bank, {}).setdefault(ACTION, {"timeline_frames": LENGTH, "timeline_rows": 3}.get(bank) or [])
    fit(cfg, model)


def fit(cfg, model):
    """One looping animation key over the whole timeline, its speed adjusted to whole turns: the end meets the start."""
    if model is None or cfg.get("forced_roll_clip") not in model.clips:
        return
    name, frames = cfg["forced_roll_clip"], int(cfg["timeline_frames"][ACTION])
    length = float(max(1 / 30, model.duration(name))) * 30
    turns = max(1, round((frames - 1) * cfg["forced_roll_speed"] / length))
    cfg["animation_keys"][ACTION] = [dict(frame=0, active=frames, clip=name, loop=True, row=0, timed=True,
                                          speed=turns * length / max(1, frames - 1))]
    cfg["actions"][ACTION] = name


def lay(cfg, key, name):
    """The rolling clip `name` loops under the Special's Roll key: clips in its way are cut short around it."""
    bank = cfg["animation_keys"]["Special"]
    a, b = key["frame"], key["frame"] + key["active"]
    keep = []
    for k in bank:
        if k.get("roll"):
            continue
        start, end = k["frame"], k["frame"] + k["active"]
        if start < b and end > a:
            if start < a:
                end = a
            elif end > b:
                start = b
            else:
                continue
            k.update(frame=start, active=end - start, timed=True)
        keep.append(k)
    bank[:] = sorted(keep + [dict(frame=a, active=b - a, clip=name, loop=True, row=0, timed=True, roll=True)],
                     key=lambda k: k["frame"])


def follow(cfg, key):
    """The Roll key was moved or resized: its clip goes along while no other clip is in the way."""
    from .actiontracks import free
    bank = cfg["animation_keys"]["Special"]
    for k in bank:
        if k.get("roll") and free(bank, k, key["frame"], key["active"]):
            k.update(frame=key["frame"], active=key["active"])


def effects(model, frame, active):
    """Roller's own effects as VFX keys (the caller recentres them)."""
    names = model.names
    return [dict(name=name, joint=joint if joint in names else names[0], center=[0., 0., 0.], rotation=[0., 0., 0.],
                 scale=1., frame=frame, active=active, row=2) for name, joint in EFFECTS]


# The game's clock of a looping clip runs on and every event fires once, so the timeline's keys are written out for
# several rounds, as many as an animation's events allow (customtitan.MAX_EVENTS); then the runtime starts the node
# again (roll.txt). Keys that fill the timeline go on for the whole roll and are written once.
FOREVER = 108000                    # frames of a hitbox that goes on (an hour)
MAX_ROUNDS = 40


def whole(key, frames):
    """A key over the whole forced roll timeline: it doesn't stop between rounds."""
    return "active" in key and key["frame"] <= 0 and key["active"] >= frames


def rounds(cfg):
    """How many rounds of the forced roll's timeline one run of its node holds, or 0: it never has to start again."""
    from .customtitan import MAX_EVENTS
    frames = int(cfg["timeline_frames"][ACTION])
    effects = [e for e in cfg["effects"].get(ACTION, []) if e.get("mode") != "Roll"]
    hits = cfg["attack_events"].get(ACTION, [])
    each = sum(not whole(e, frames) for e in effects) + len(cfg.get("sound_keys", {}).get(ACTION, []))
    once = 3 + sum(whole(e, frames) for e in effects)          # the clip, Crash's ride and the rolling controller
    if any(not whole(e, frames) for e in hits):
        cuts = sorted({0, frames} | {min(frames, t) for e in hits for t in (e["frame"], e["frame"] + e["active"])})
        each += sum(any(e["frame"] <= a < e["frame"] + e["active"] for e in hits) for a in cuts[:-1])
    else:
        once += bool(hits)
    return max(1, min(MAX_ROUNDS, (MAX_EVENTS - once) // each)) if each else 0


def runtime_text(project, name):
    """<mod>/cott/roll.txt: '<species> <seconds until the rolling node starts again, 0: never>' per forced roll titan."""
    return "".join(f"{name(t)} {rounds(t['custom_rig']) * int(t['custom_rig']['timeline_frames'][ACTION]) / 30:.4f}\n"
                   for t in project.get("titans", []) if t.get("custom_rig") and forced(t["custom_rig"]))


def rolls(cfg):
    """Whether the titan needs the ground-roll controller."""
    return bool(keys(cfg)) or forced(cfg)


def classes(cfg):
    """titans.clone's class swap: {stock actor class: the one with the ground-roll controller}, or None."""
    return {parent: name for parent, (name, _count) in CLASSES.items()} if rolls(cfg) else None


def script(jacked, stop=False):
    """(on, off) Lua of a rolling window; `stop`: he stands still when it ends (the Special)."""
    flag = "true" if jacked else "false"
    return f"CottRollOn(self,{flag})\n".encode(), f"\nCottRollOff(self,{flag}{',true' if stop else ''})".encode()


# -- a rolling animation for models without one ---------------------------------------------------
def clip(model):
    """The model's own rolling clip ("Roll", "PTRN_x_roll_loop", ...), or None."""
    if model is None:
        return None
    flat = lambda name: "".join(c for c in name.casefold() if c.isalnum())
    names = [c for c in model.clips if not c.startswith("@")]
    for wanted in ("roll", "rollloop", "rolling", "forcedroll", "rollspecial", "attackspecialloop"):
        found = next((c for c in names if flat(c).endswith(wanted)), None)
        if found:
            return found
    return None


# Bends tried for each joint group (degrees about the titan's left-right axis, negative = forward).
BENDS = ((("Spine_1",), (-20, -35, -50, -65)), (("Head",), (0, -20, -40, -60)),
         (("Hip_L", "Hip_R"), (50, 75, 100, 125)), (("Knee_L", "Knee_R"), (0, -40, -80, -120, -150)),
         (("Shoulder_L", "Shoulder_R"), (-120, -90, -60, -30, 0, 30)),
         (("Elbow_L", "Elbow_R"), (-90, -60, -30, 0, 30, 60, 90)))


def _bent(model, pose, bend):
    """World pose with every named joint bent about the titan's left-right axis."""
    turn, out = [np.eye(4)] * len(model.names), pose.copy()
    for i, name in enumerate(model.names):
        p = model.parents[i]
        if p < 0:
            continue
        carried, about = turn[p], np.eye(4)
        out[i] = carried @ pose[i]
        if bend.get(name):
            at = out[i][:3, 3].copy()
            about = rig.axis(0, bend[name])
            about[:3, 3] = at - about[:3, :3] @ at
            out[i] = about @ out[i]
        turn[i] = about @ carried
    return out


def _ball(points):
    """(centre, radius) of the body seen from its side."""
    lo, hi = np.percentile(points, 2, axis=0), np.percentile(points, 98, axis=0)
    centre = (lo + hi) / 2
    return centre, float(np.percentile(np.hypot(points[:, 1] - centre[1], points[:, 2] - centre[2]), 97))


def _curl(model, idle):
    """World pose of the titan rolled up as tightly as its joints allow, from its idle pose."""
    pose = model.pose(idle, 0)
    bend = {n: angles[len(angles) // 2] for names, angles in BENDS for n in names}
    best = _ball(_skinned(model, _bent(model, pose, bend)))[1]
    for _ in range(2):
        for names, angles in BENDS:
            for angle in angles:
                trial = {**bend, **dict.fromkeys(names, angle)}
                size = _ball(_skinned(model, _bent(model, pose, trial)))[1]
                if size < best - .005:
                    best, bend = size, trial
    return _bent(model, pose, bend)


def _skinned(model, pose):
    m = (pose @ model.inverse)[model.joints]
    blended = np.einsum("ni,nijk->njk", model.weights, m)
    return np.einsum("nij,nj->ni", blended[:, :3, :3], model.positions) + blended[:, :3, 3]


def generate(model, idle):
    """Add CLIP: the titan curled up and turning forward about the middle of its body, touching the floor."""
    pose = _curl(model, idle)
    centre, radius = _ball(_skinned(model, pose))
    times = np.arange(FRAMES) / 30
    tracks = {}
    local = []
    for f in range(FRAMES):
        spin = rig.axis(0, -360. * f / (FRAMES - 1))
        spin[:3, 3] = np.array([0., radius, 0.]) - spin[:3, :3] @ np.array([0., centre[1], centre[2]])
        world = np.array([m if p < 0 else spin @ m for m, p in zip(pose, model.parents)])
        world[[i for i, p in enumerate(model.parents) if p < 0]] = model.pose(idle, 0)[
            [i for i, p in enumerate(model.parents) if p < 0]]
        local.append([m if p < 0 else np.linalg.inv(world[p]) @ m for m, p in zip(world, model.parents)])
    local = np.array(local)
    for i, p in enumerate(model.parents):
        if p < 0:
            continue
        moving = model.parents[p] < 0           # the bones right under the root carry the turn
        for path in ("rotation", "translation"):
            values = [rig.quaternion(m[i]) if path == "rotation" else m[i][:3, 3] for m in local]
            if path == "rotation":
                for a, b in zip(values, values[1:]):
                    if a @ b < 0:
                        b *= -1
            tracks[i, path] = ((times, np.array(values)) if moving else (times[:1], np.array(values[:1])))
    model.clips[CLIP] = tracks
    return CLIP


# -- Crash on a rolling titan ---------------------------------------------------------------------
RIDE = "PTRN_crash_jack_roller_attack_special_loop"     # he runs on top, his feet at the clip's own floor
MAX_CYCLE = 12                      # rounds a long clip of his may take
BLEND = 4


def rider(cfg, action):
    """How Crash rides this roll: his clip ("" = RIDE), the bone he is attached to ("" = none: he stays on top of the body),
    whether he turns with that bone, his place (offset: right, up, forward from the automatic spot; center: from the
    bone, as in cfg["rider"]) and rotation."""
    part = dict(clip="", joint="", turn=True, offset=[0., 0., 0.], center=[0., 0., 0.], rotation=[0., 0., 0.])
    own = cfg.get("roll_rider", {}).get(action, {})
    part.update(own if isinstance(own, dict) else dict(offset=list(own)))       # first version: only the offset
    return part


def ride(cfg, model, action, frames):
    """(weight per timeline frame, Crash's place, rounds of a looping roll or None) for titanparts. The place is
    rider() plus "spot": above the titan's root at the height of the rolling body, moved by the user's own offset (the
    model's forward is -Z, its right -X)."""
    from . import actiontracks
    w = weights(cfg, action, frames)
    rolling = np.flatnonzero(w >= 1)
    if not len(rolling):
        return w, None, None
    key = [(k["frame"], k["active"], k["clip"], k["loop"], k.get("speed")) for k in cfg["animation_keys"][action]]
    key = (action, frames, tuple(key), int(rolling[0]), int(rolling[-1]))
    cache = model.__dict__.setdefault("_roll_tops", {})
    if key not in cache:
        poses = {actiontracks.pose_at(cfg, model, action, int(f))
                 for f in rolling[np.linspace(0, len(rolling) - 1, min(9, len(rolling))).astype(int)]}
        cache.clear()
        cache[key] = float(np.median([np.percentile(model.skin(c, t)[0][:, 1], 99) for c, t in poses]))
    place = rider(cfg, action)
    right, up, forward = place["offset"]
    place.update(clip=place["clip"] or RIDE, spot=np.array([-right, cache[key] + up, -forward]))
    if place["joint"] not in model.names:
        place["joint"] = ""
    return w, place, rounds(cfg) if action == ACTION else None


def cycle(length, frames, n):
    """(rounds, plays): over how many rounds of the forced roll's timeline a clip of `length` seconds is laid, and how
    often it plays in them, so that its end meets its start at about its own speed. The node starts again after `n`
    rounds (0: never), so a number that divides them is taken when it comes close."""
    turn = max(1, frames - 1) / 30
    length = max(1 / 30, length)
    found = []
    for k in range(1, max(1, min(n or MAX_CYCLE, MAX_CYCLE, 400 // frames)) + 1):
        plays = max(1, round(k * turn / length))
        off = abs(np.log(plays * length / (k * turn)))
        found.append((off > .2, bool(n and n % k), off > .06, k, plays))
    return min(found)[3:]


def weights(cfg, action, frames):
    """How much Crash runs on top instead of sitting, per timeline frame (0..1)."""
    if action == ACTION:
        return np.ones(frames)
    out = np.zeros(frames)
    if action == "Special":
        at = np.arange(frames)
        for e in keys(cfg):
            a, b = e["frame"], e["frame"] + e["active"]
            out = np.maximum(out, np.clip(np.minimum(at - a + BLEND, b - at + BLEND - 1) / BLEND, 0, 1))
    return out


def blend(a, b, w):
    """Between two bone transforms."""
    if w <= 0:
        return a
    if w >= 1:
        return b
    return rig.matrix(a[:3, 3] * (1 - w) + b[:3, 3] * w,
                      rig.sample(([0, 1], [rig.quaternion(a), rig.quaternion(b)]), w))
