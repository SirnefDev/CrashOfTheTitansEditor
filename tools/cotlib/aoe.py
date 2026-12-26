"""Growing AoE and Flamethrower attack keys (RESEARCH section 44).

Growing AoE = the game's own growing explosion, as Yuktopus's bagpipes heavy (Boss.bfig 79 / 348) and
Shellephant / Scorporilla's slams use it: a Lua call in the attack node,
    self.m_DamagerBehaviour:CreateExplosion( [[joint]], minR, maxR, strength, damage, damage2, power, grow s, hold s
                                              [, [[damage name]]] )
    self.m_DamagerBehaviour:CreateExplosionAtOffset( {x,y,z}, ... same ... )   (Scorporilla's jab: {0,0,-5})
The damage sphere grows from minR to maxR over `grow` seconds and stays `hold` seconds (native sub_82115898 ->
sub_82114CA0 with the 8 floats in that order). Stock Yuktopus: 0.5 -> 16 over 2 s, hold 0.5, 70/76 (knocks over),
effect cha_fx_yuktopus_special on Motion_Root.

Flamethrower = Shellephant's special loop (Captain.bfig 64 / 318): cha_fx_shellephant_special on Nose_4 with a long
attack volume held while it plays; the jacked titan may turn (AllowOrientationRequests ALL + SetMaxTurnRate 180),
the AI turns toward its target (TARGETING + SetMaxTargetingTurnRate 60). Here the volume is a cone of spheres
(customtitan.special_plan), the effect follows its bone.
"""
import math

YUKTOPUS_FX = "cha_fx_yuktopus_special"
FLAME_FX = "cha_fx_shellephant_special"
STOCK_RADIUS = 16.      # Yuktopus's explosion reaches 16 units with its effect at scale 1
# Strong victims: strength > 69 knocks over, > 24 stumbles back (RESEARCH 38).
NEUTRAL, STUMBLE, KNOCKOVER = 20, 40, 76
MAX_CONE = 48


def aoe_defaults():
    return dict(start_radius=.5, end_radius=8., grow=1., hold=.3, effect=YUKTOPUS_FX, effect_scale=.5)


# In game (exported like a VFX key, its emitters aligned to the item's -Z) the flame leaves along the cone with
# the key's own rotation (verified 2026-12-20: 0 = forward onto the target, 180 = backward). The studio preview
# keeps the effect's own emitter turn (Shellephant's flame comes out along +X: stock event Nose_4, offset
# (2,0,0), scale 3), so only the preview turns it this much about Y to match the game.
PREVIEW_TURN = 90.


def flame_defaults():
    return dict(effect=FLAME_FX, effect_scale=3., length=8., end_radius=2., turn=True)


def flame_rotation(e, preview=False):
    """The flame effect's rotation: the key's rotation (the preview adds Shellephant's emitter turn)."""
    x, y, z = e["rotation"]
    return [x, y + (PREVIEW_TURN if preview and e["effect"] == FLAME_FX else 0.), z]


def frames(e):
    """How long a Growing AoE's damage lasts on the timeline (grow + hold)."""
    return max(1, round((float(e["grow"]) + float(e["hold"])) * 30))


def _lua(v):
    return f"{float(v):g}"


def explosion(e, jacked):
    """The Lua call for a Growing AoE key (with the Launch settings first, as on trails)."""
    volume = e["volume"]
    statuses = set(volume["statuses"])
    from .customtitan import REACTIONS, LAUNCH
    reaction = next((s for s in REACTIONS if s in statuses), None)
    strength = power = NEUTRAL
    if reaction in ("Launch", "Knockover"):
        strength = power = KNOCKOVER
    elif reaction == "Stumble":
        strength = power = STUMBLE
    name = {"Freeze": "[[RatcicleSpecialAttack]]", "Stun": "[[JackedBearSpecial]]" if jacked else
            "[[GrizzlySpecialAttack]]", "Launch": "[[UkaLightAttack]]"}.get(reaction, "nil")
    damage = int(volume["damage"])
    x, y, z = (float(v) for v in volume["center"])
    where = (f"{{{_lua(x)},{_lua(y)},{_lua(z)}}}" if volume["joint"] == "Motion_Root"
             else f"[[{volume['joint']}]]")
    call = ("self.m_DamagerBehaviour:CreateExplosion" + ("AtOffset" if volume["joint"] == "Motion_Root" else "") +
            f"({where},{_lua(e['start_radius'])},{_lua(e['end_radius'])},{strength},{damage},{damage},{power},"
            f"{_lua(max(.01, float(e['grow'])))},{_lua(e['hold'])}" +
            # No named reaction: leave the name out like the stock AI calls (an explicit nil crashed the game).
            ("" if name == "nil" else "," + name) + ")")
    if reaction == "Launch":
        launch = {**LAUNCH, **volume.get("launch", {})}
        call = (f"CottLaunchers[self.m_Actor]={{p={launch['power']:g},a={launch['angle']:g},u={launch['up']:g}}}\n"
                + call)
    return call.encode()


def radius_at(e, age):
    """Preview: the explosion's radius `age` frames after its key."""
    grow = max(1., float(e["grow"]) * 30)
    t = min(1., max(0., age / grow))
    return float(e["start_radius"]) + (float(e["end_radius"]) - float(e["start_radius"])) * t


def cone(e):
    """Flamethrower hit spheres along local -Z from the volume's offset: [(distance, radius)], the radius
    growing from the volume radius at the nozzle to end_radius at the far end, spheres overlapping."""
    r0, r1, length = float(e["volume"]["radius"]), float(e["end_radius"]), max(.1, float(e["length"]))
    at = lambda d: r0 + (r1 - r0) * min(1., d / length)
    out, d = [], r0 * .5
    while d < length:
        out.append((d, at(d)))
        d += max(.05, at(d) * .8)
        if len(out) > MAX_CONE:
            raise ValueError("Use a larger start radius or a shorter flame to keep its hitboxes connected.")
    if not out or out[-1][0] < length - r1 * .4:
        out.append((length, r1))
    return out


def turning(e, jacked):
    """(on, off) Lua: turning while the flame burns (Shellephant's special loop)."""
    if not e.get("turn", True):
        return b"", b""
    if jacked:
        return (b"self:AllowOrientationRequests(EOrientationRequest_ALL,true)\n"
                b"self.m_ControllerGroundBehaviour:SetMaxTurnRate(180)\n",
                b"\nself:AllowOrientationRequests(EOrientationRequest_ALL,false)"
                b"\nself.m_ControllerGroundBehaviour:SetMaxTurnRate(-1)")
    return (b"self:AllowOrientationRequests(EOrientationRequest_TARGETING,true)\n"
            b"self.m_TargetingBehaviour:SetMaxTargetingTurnRate(60)\n",
            b"\nself:AllowOrientationRequests(EOrientationRequest_TARGETING,false)"
            b"\nself.m_TargetingBehaviour:SetMaxTargetingTurnRate(-1)")


def ring(radius, n=24):
    """Preview outline points of a circle on the ground."""
    return [(radius * math.sin(2 * math.pi * i / n), 0., -radius * math.cos(2 * math.pi * i / n)) for i in range(n)]
