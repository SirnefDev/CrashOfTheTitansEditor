"""Ground Radius: the game's own RadialFloorEffect track, as Spike's special and Uka Uka's heavy use it.

Fight-tree record 0xced7d4fe (type = Java hashCode of the factory name "RadialFloorEffect") is a
`CRadialFloorEffectTrack` (RESEARCH section 44). The engine lays rings of pieces ("spikes") around a centre on
the ground: ring k has numberOfSpikes + k*spikeIncreasePerRing pieces between minRadius and maxRadius from the
centre, rings distanceBetweenRings apart, each piece playing appear -> hold -> disappear and doing the track's
own damage. effectTarget picks the centre: the titan itself (Spike, 4) or its target (Uka Uka, see TARGET).

Field order = serialization order: the radial track's own params (registration sub_820D0130), then the same base
FloorEffect params as groundtrail (frameBegin onward).
"""
import math
import struct

import numpy as np

from . import groundtrail

TYPE = 0xCED7D4FE
OWN = (
    ("disappearEffect", "S"), ("ambientEffect", "S"), ("timeToRemain", "F"), ("numRings", "I"),
    ("distanceBetweenRings", "F"), ("spikeIncreasePerRing", "I"), ("minRadius", "F"), ("maxRadius", "F"),
    ("numberOfSpikes", "I"), ("maxStepUp", "F"), ("maxStepDown", "F"), ("rotateWithLand", "I"),
)
BASE = groundtrail.FIELDS[[n for n, _ in groundtrail.FIELDS].index("frameBegin"):]
FIELDS = OWN + BASE


def parse(data, at):
    if struct.unpack_from(">I", data, at)[0] != TYPE:
        raise ValueError("Not a RadialFloorEffect record")
    return _fields(data, at + 4)


def _fields(data, o):
    out = {}
    for name, kind in FIELDS:
        if kind == "S":
            n = struct.unpack_from(">I", data, o)[0]
            if n > 256:
                raise ValueError("bad string")
            out[name] = bytes(data[o + 4:o + 4 + n]).split(b"\0", 1)[0].decode("ascii")
            o += 4 + n + (-n) % 4
        elif kind == "V":
            out[name] = list(struct.unpack_from(">3f", data, o))
            o += 12
        else:
            out[name] = struct.unpack_from(">" + ("I" if kind == "I" else "f"), data, o)[0]
            o += 4
    return out, o


def pack(fields):
    out = [struct.pack(">I", TYPE)]
    for name, kind in FIELDS:
        v = fields[name]
        if kind == "S":
            out.append(groundtrail._string(v))
        elif kind == "V":
            out.append(struct.pack(">3f", *v))
        elif kind == "I":
            out.append(struct.pack(">I", int(v)))
        else:
            out.append(struct.pack(">f", float(v)))
    return b"".join(out)


def find(section):
    word, at, found = struct.pack(">I", TYPE), 0, []
    while True:
        at = section.find(word, at)
        if at < 0:
            return found
        try:
            parse(section, at)
            found.append(at)
        except (ValueError, struct.error, UnicodeDecodeError):
            pass
        at += 4


# effectTarget: where the rings are centred (stock values; RESEARCH 44).
AROUND_SELF, AT_TARGET = 4, 5
# The stock pieces: Spike's special node (AI 187 / jacked 669) in Strong.bfig, its second (damaging) record.
SOURCE = (187, 669)
SPIKE_FX = "cha_fx_spike_special_segment_total"
EFFECT_FIELDS = ("disappearEffect", "ambientEffect", "appearEffectName", "holdEffectName")
DEFAULTS = dict(effect=SPIKE_FX, spikes=7, radius=2.5, width=.5, rings=3, ring_gap=1., extra=1, linger=1.,
                at_enemy=False, centre_piece=False)
HIT_FRAMES = 6
# Stock Uka Uka (at the enemy) puts the centre 7 units ahead when there is no target.
FALLBACK_AHEAD = 7.


def templates(bank, records, mapping):
    """(AI fields, jacked fields) of Spike's damaging ring record."""
    from . import bfig
    pair = []
    for node in SOURCE:
        rec = records[mapping[node] - 1]
        _, a, b = next(s for s in rec.sections if s[0] == bfig.ANIM)
        section = bank[a:b]
        pair.append(parse(section, find(section)[-1])[0])
    return tuple(pair)


def upgrade(e):
    for k, v in DEFAULTS.items():
        e.setdefault(k, v)
    e["rotation"] = [0., 0., 0.]
    e["center"] = [float(e["center"][0]), 0., float(e["center"][2])]
    e["volume"]["statuses"] = [s for s in e["volume"]["statuses"] if s != "Poison"]


def pieces(e):
    """{field: effect} this key plays: a trail style (ice / fire) brings its hold and disappear effects."""
    style = groundtrail.STYLE_EFFECTS.get(groundtrail.STYLE_OF.get(e["effect"]))
    if style is None:
        return dict(appearEffectName=e["effect"], holdEffectName="", disappearEffect="", ambientEffect="")
    return {k: style[k] for k in EFFECT_FIELDS}


def effect_names(e):
    p = pieces(e)
    return [p[k] for k in ("appearEffectName", "holdEffectName", "disappearEffect", "ambientEffect") if p[k]]


def exit_effects(e):
    return [n for n in (pieces(e)["disappearEffect"],) if n]


def rings(e):
    """[(radius, spikes)] per ring, the engine's layout: ring k at the middle of [min, max] + k * gap,
    numberOfSpikes + k * increase pieces."""
    middle = float(e["radius"]) + float(e["width"]) * .5
    return [(middle + k * float(e["ring_gap"]), max(1, int(e["spikes"]) + k * int(e["extra"])))
            for k in range(max(1, int(e["rings"])))]


def record(e, templates_, jacked):
    """The RadialFloorEffect records for a Ground Radius key -> ([record bytes], effect names it plays). With a
    centre piece, a first record puts one undamaging piece in the middle (like Uka Uka's). Each record is one
    animation event."""
    out, names = [], set()
    copies = e.get("_effects") or {}
    for centre in ((True, False) if e.get("centre_piece") else (False,)):
        tmpl = dict(templates_[1 if jacked else 0])
        tmpl.update(pieces(e))
        if centre:
            tmpl.update(numRings=1, distanceBetweenRings=0., spikeIncreasePerRing=0, minRadius=0., maxRadius=0.,
                        numberOfSpikes=1)
        else:
            tmpl.update(numRings=max(1, int(e["rings"])), distanceBetweenRings=float(e["ring_gap"]),
                        spikeIncreasePerRing=int(e["extra"]), minRadius=float(e["radius"]),
                        maxRadius=float(e["radius"]) + float(e["width"]), numberOfSpikes=max(1, int(e["spikes"])))
        x, z = float(e["center"][0]), float(e["center"][2])
        if e.get("at_enemy") and not (x or z):
            z = -FALLBACK_AHEAD
        tmpl.update(timeToRemain=float(e["linger"]), frameBegin=float(e["frame"]), frameEnd=-1.,
                    effectTarget=AT_TARGET if e.get("at_enemy") else AROUND_SELF, offsetFromMyself=[x, float(e.get("_lock_mark", 0.)), z])
        groundtrail.damage(tmpl, e["volume"], jacked, "nil")
        if centre:
            tmpl["causesDamage"] = 0
        names.update(tmpl[k] for k in EFFECT_FIELDS if tmpl[k])
        for k in EFFECT_FIELDS:
            tmpl[k] = copies.get(tmpl[k], tmpl[k])
        out.append(pack(tmpl))
    return out, sorted(names)


def layout(e, ahead=None):
    """Preview: [(local position, heading °)] of every piece in titan space (model forward -Z, right -X).
    At the enemy the preview centres it `ahead` units in front (the target isn't known in the studio)."""
    x, z = float(e["center"][0]), float(e["center"][2])
    if e.get("at_enemy"):
        z = -(ahead if ahead is not None else FALLBACK_AHEAD) if not (x or z) else z
    centre = np.array([x, 0., z])
    out = [(centre, 0.)] if e.get("centre_piece") else []
    for radius, n in rings(e):
        for i in range(n):
            a = 2 * math.pi * i / n
            out.append((centre + radius * np.array([math.sin(a), 0., -math.cos(a)]), math.degrees(a)))
    return out


def span(e, exit_frames=0):
    return round(float(e["linger"]) * 30) + int(exit_frames)


def lua_window(e, jacked):
    """Before the rings: a jacked titan picks its target (Uka Uka's heavy: AcquireTarget(35,75)), so 'at the
    enemy' has one; and the Launch reaction's settings (CottLaunchers, as on trails)."""
    # Uka Uka holds its target from the node's start to its end; here: a second before until just after the
    # rings spawn (the track reads the target when it starts).
    start, end = max(0., e["frame"] - 30.), e["frame"] + 3.
    on, off = b" ", b" "
    if e.get("at_enemy") and jacked:
        on = b"self.m_TargetingBehaviour:AcquireTarget(35,75)"
        off = b"self.m_TargetingBehaviour:UnAcquireTarget()"
    statuses = e["volume"]["statuses"]
    if "Launch" in statuses and not any(s in statuses for s in ("Freeze", "Stun")):
        launch = e["volume"].get("launch", {})
        p, a, u = launch.get("power", 30.), launch.get("angle", 0.), launch.get("up", 45.)
        on += f"\nCottLaunchers[self.m_Actor]={{p={p:g},a={a:g},u={u:g}}}".encode()
    return start, end, on, off
