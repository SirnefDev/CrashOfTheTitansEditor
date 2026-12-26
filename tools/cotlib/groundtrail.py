"""Ground trails: the game's own FloorEffect track, as Ratcicle's and Magmadon's specials use it.

Fight-tree record 0xdd39a2f4 is a `CFloorEffectTrack` (RESEARCH section 41). The engine runs the whole trail
from it: one or more lines ("beams") of sections that walk along the ground (step up/down limits), may turn
toward the target a little per section, each section playing appear -> hold -> disappear effects, with the
track's own damage sphere per section. Ratcicle (node 645, jacked) and Magmadon/Shurtle (649) differ only in
their values, so a custom trail is a copy of one of those records with the key's values written in.

Field order is the serialization order: the derived track's params first, then the base FloorEffect params
(names from the game's param registration, sub_820CEF90 + sub_820C4560).
"""
import math
import struct

import numpy as np

TYPE = 0xDD39A2F4
FIELDS = (
    ("disappearEffect", "S"), ("ambientEffect", "S"), ("lastPieceEffect", "S"), ("disappearLastPiece", "S"),
    ("numberOfBeams", "I"), ("angleBetweenBeams", "F"), ("launchAngle", "F"), ("maxCurveAngle", "F"),
    ("timeAmidSections", "F"), ("distAmidSections", "F"), ("numberOfSections", "I"), ("sectionRotateAng", "I"),
    ("maxStepUp", "F"), ("maxStepDown", "F"), ("timeToRemain", "F"), ("proximityLight", "V"), ("rotateWithLand", "I"),
    ("frameBegin", "F"), ("frameEnd", "F"), ("appearEffectName", "S"), ("holdEffectName", "S"),
    ("effectTarget", "I"), ("offsetFromMyself", "V"), ("causesDamage", "I"), ("damageName", "S"),
    ("damageFrameBegin", "F"), ("damageTimeSecs", "F"), ("damageMinRadius", "F"), ("damageMaxRadius", "F"),
    ("damageGrowTime", "F"), ("damageStrength", "F"), ("damageDamage", "F"), ("damageDamage2", "F"),
    ("damagePower", "F"), ("damageFlag", "I"), ("damageCapsuleHeight", "F"), ("end", "I"),
)
EFFECT_FIELDS = ("disappearEffect", "ambientEffect", "lastPieceEffect", "disappearLastPiece",
                 "appearEffectName", "holdEffectName")
# Stock specials holding a trail record: (AI node, jacked node) in Strong.bfig.
SOURCES = {"Ice": (175, 645), "Fire": (177, 649)}
STYLE_OF = {"cha_fx_ratsicle_special_segment_middle": "Ice", "cha_fx_shurtle_special_segment_1_start": "Fire"}
DEFAULTS = dict(beams=1, spread=30., turn=15., linger=None)
HIT_FRAMES = 6
# Every effect a style's record plays (from the stock records), for texture listing and private copies.
STYLE_EFFECTS = {
    "Ice": dict(disappearEffect="cha_fx_ratsicle_special_segment_middle_exit",
                ambientEffect="cha_fx_ratsicle_special_snowflake_idle",
                lastPieceEffect="cha_fx_shurtle_special_segment_end_fx",
                disappearLastPiece="cha_fx_ratsicle_special_segment_end_exit",
                appearEffectName="cha_fx_ratsicle_special_segment_middle",
                holdEffectName="cha_fx_ratsicle_special_segment_middle_hold"),
    "Fire": dict(disappearEffect="cha_fx_shurtle_special_segment_1_exit",
                 ambientEffect="cha_fx_shurtle_special_segment_idle",
                 lastPieceEffect="cha_fx_shurtle_special_segment_end_fx",
                 disappearLastPiece="",
                 appearEffectName="cha_fx_shurtle_special_segment_1_start",
                 holdEffectName="cha_fx_shurtle_special_segment_1_hold"),
}


def effect_names(e):
    """The effects this key's trail plays, appear effect first."""
    pieces = STYLE_EFFECTS.get(style(e))
    if pieces is None:
        return [e["effect"]]
    order = ("appearEffectName", "holdEffectName", "disappearEffect", "lastPieceEffect", "disappearLastPiece",
             "ambientEffect")
    return [pieces[k] for k in order if pieces[k]]


def restyled(e):
    """Texture replacements and tint only belong to the effect they were made for."""
    return bool(e.get("textures") or e.get("colour"))
# Hit reactions the trail's own damage can carry (one damage name + strength per trail).
REACTIONS = ("Freeze", "Stun", "Launch", "Knockover", "Stumble")


def _string(s):
    # Same as the stock records: the length excludes the padding zeros.
    raw = s.encode("ascii")
    return struct.pack(">I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def parse(data, at):
    """The record at `at` (its type word) -> (fields, end offset)."""
    if struct.unpack_from(">I", data, at)[0] != TYPE:
        raise ValueError("Not a FloorEffect record")
    out, o = {}, at + 4
    for name, kind in FIELDS:
        if kind == "S":
            n = struct.unpack_from(">I", data, o)[0]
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
            out.append(_string(v))
        elif kind == "V":
            out.append(struct.pack(">3f", *v))
        elif kind == "I":
            out.append(struct.pack(">I", int(v)))
        else:
            out.append(struct.pack(">f", float(v)))
    return b"".join(out)


def find(section):
    """Offsets of the FloorEffect records in an animation section."""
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


def templates(bank, records, mapping):
    """{style: (AI fields, jacked fields)} from the stock Ratcicle and Magmadon specials."""
    from . import bfig
    out = {}
    for style, nodes in SOURCES.items():
        pair = []
        for node in nodes:
            rec = records[mapping[node] - 1]
            _, a, b = next(s for s in rec.sections if s[0] == bfig.ANIM)
            section = bank[a:b]
            pair.append(parse(section, find(section)[0])[0])
        out[style] = tuple(pair)
    return out


def style(e):
    return STYLE_OF.get(e["effect"], "Custom")


def upgrade(e):
    """Fill the native trail's fields on a Ground Trail key (older keys emulated it with attached effects)."""
    for k, v in DEFAULTS.items():
        e.setdefault(k, v)
    e.pop("legacy_ice", None)
    # Only the heading applies on the ground; the trail follows the terrain itself.
    e["rotation"] = [0., float(e.get("rotation", [0, 0, 0])[1]), 0.]
    e["center"] = [float(e["center"][0]), 0., float(e["center"][2])]
    e["volume"]["statuses"] = [s for s in e["volume"]["statuses"] if s != "Poison"]


def linger(e, tmpl=None):
    """Seconds each section stays before its disappear effect (the style's own value by default)."""
    if e.get("linger") is not None:
        return float(e["linger"])
    return {"Ice": 1.75, "Fire": .75}.get(style(e), .75) if tmpl is None else tmpl["timeToRemain"]


def headings(e):
    """Each line's heading in degrees, the editor's convention: 0 = straight ahead, + = the titan's right."""
    n = max(1, int(e.get("beams", 1)))
    spread = float(e.get("spread", 0.)) if n > 1 else 0.
    first = e["rotation"][1] - spread * (n - 1) / 2
    return [first + i * spread for i in range(n)]


# The game's launchAngle and angleBetweenBeams turn the same way as the editor's heading: + = the titan's
# right (verified in game 2026-12-20: launchAngle -60 put the trail on the titan's left). RESEARCH 41.
LAUNCH_SIGN = 1.


def record(e, templates_, jacked, launch=None):
    """The FloorEffect record for a Ground Trail key -> (bytes, effect names it plays)."""
    s = style(e)
    tmpl = dict(templates_["Fire" if s == "Custom" else s][1 if jacked else 0])
    if s == "Custom":
        # Only the chosen effect: no hold / exit / ambient pieces from another titan.
        for k in EFFECT_FIELDS:
            tmpl[k] = ""
        tmpl["appearEffectName"] = e["effect"]
    n = max(1, int(e.get("beams", 1)))
    heads = headings(e)
    tmpl.update(
        numberOfBeams=n,
        angleBetweenBeams=float(e.get("spread", 0.)) if n > 1 else 0.,
        launchAngle=LAUNCH_SIGN * heads[0],
        maxCurveAngle=float(e.get("turn", 15.)) if e["follow"] else 0.,
        timeAmidSections=e["interval"] / 30.,
        distAmidSections=float(e["spacing"]),
        numberOfSections=int(e["count"]),
        timeToRemain=linger(e, tmpl),
        frameBegin=float(e["frame"]),
        frameEnd=-1.,
        offsetFromMyself=[float(e["center"][0]), 0., float(e["center"][2])],
    )
    damage(tmpl, e["volume"], jacked, "ShurtleSpecialAttack" if s == "Fire" else "nil")
    names = sorted({tmpl[k] for k in EFFECT_FIELDS if tmpl[k]})
    # Private copies with the key's own textures (customtitan._trail_copies) replace the game's effects.
    copies = e.get("_effects") or {}
    for k in EFFECT_FIELDS:
        tmpl[k] = copies.get(tmpl[k], tmpl[k])
    return pack(tmpl), names


def damage(tmpl, volume, jacked, neutral):
    """Write a key's damage volume into a floor record's damage fields (one damage name + strength per record):
    Freeze -> Ratcicle's name, Stun -> the bear stun names, Launch -> UkaLightAttack (+ CottLaunchers in the Lua
    window), Knockover / Launch / Stumble -> strength. `neutral`: the name used without a named reaction."""
    statuses = set(volume["statuses"])
    reaction = next((r for r in REACTIONS if r in statuses), None)
    amount = float(int(volume["damage"]))
    strength = tmpl["damageStrength"]
    power = tmpl["damagePower"]
    name = {"Freeze": "RatcicleSpecialAttack", "Stun": "JackedBearSpecial" if jacked else "GrizzlySpecialAttack",
            "Launch": "UkaLightAttack"}.get(reaction, neutral)
    if reaction in ("Launch", "Knockover"):
        strength, power = max(strength, 76.), max(power, 76.)
    elif reaction == "Stumble":
        strength = power = 40.
    tmpl.update(damageName=name, damageStrength=strength, damageDamage=amount, damageDamage2=amount,
                damagePower=power, damageMinRadius=float(volume["radius"]), damageMaxRadius=float(volume["radius"]),
                causesDamage=1)


def layout(e):
    """Preview: [(spawn frame, line, section, local position)] in titan space (model forward -Z, right -X)."""
    out = []
    for line, heading in enumerate(headings(e)):
        a = math.radians(heading)
        d = np.array([-math.sin(a), 0., -math.cos(a)])
        start = np.array([e["center"][0], 0., e["center"][2]], dtype=float)
        for i in range(int(e["count"])):
            out.append((e["frame"] + i * e["interval"], line, i, start + d * e["spacing"] * (i + 1)))
    return out


def exit_effects(e):
    """The effects a section plays when it disappears (none for a custom single effect)."""
    pieces = STYLE_EFFECTS.get(style(e), {})
    return [n for n in (pieces.get("disappearEffect"), pieces.get("disappearLastPiece")) if n]


# Effects without their own animation (meshes + particles only): how long the game shows them. Ratcicle's
# middle exit shatters for ~0.8 s (measured in game 2026-12-20, screenshots every 0.1 s).
EXIT_FRAMES = 24
APPEAR_FRAMES = 16


def span(e, exit_frames=0):
    """Frames from the key until the last section has disappeared: the last section spawns, stays for the
    linger time, then plays its disappear effect (exit_frames: customtitan.trail_exit_frames)."""
    return (int(e["count"]) - 1) * int(e["interval"]) + round(linger(e) * 30) + int(exit_frames)


def lua_window(e, jacked):
    """The stock specials' windup before the trail starts: the player (or AI) can turn the titan, and a
    jacked titan picks the target the trail curves toward (Ratcicle 645: 0..34, trail at 35)."""
    start, end = max(0., e["frame"] - 35.), max(.5, e["frame"] - .5)
    if jacked:
        on = (b"self:AllowOrientationRequests(EOrientationRequest_CONTROL,true)\n"
              b"self.m_ControllerGroundBehaviour:SetMaxTurnRate(180)")
        off = (b"self:AllowOrientationRequests(EOrientationRequest_CONTROL,false)\n"
               b"self.m_ControllerGroundBehaviour:SetMaxTurnRate(-1)")
        if e["follow"]:
            on += b"\nself.m_TargetingBehaviour:AcquireTarget(20,75)"
            off += b"\nself.m_TargetingBehaviour:UnAcquireTarget()"
    else:
        on = b"self:AllowOrientationRequests(EOrientationRequest_ALL,true)"
        off = b"self:AllowOrientationRequests(EOrientationRequest_ALL,false)"
    if "Launch" in e["volume"]["statuses"] and not any(s in e["volume"]["statuses"] for s in ("Freeze", "Stun")):
        launch = e["volume"].get("launch", {})
        p, a, u = launch.get("power", 30.), launch.get("angle", 0.), launch.get("up", 45.)
        on += f"\nCottLaunchers[self.m_Actor]={{p={p:g},a={a:g},u={u:g}}}".encode()
    return start, end, on, off
