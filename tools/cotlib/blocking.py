"""What a fully custom titan blocks (RESEARCH section 65).

Every hit in the game carries a strength (the first number of `self:Attack( true, [[shape]], strength, ...)`), and whoever
is hit has a block threshold, which the fight tree sets with `SetBlockThreshold( n )`. A hit whose strength is at or below
the threshold is blocked: no damage, no stun, the blocked clank (native sub_82110228). A titan of Spike's kind has 0 while
it stands and walks, 65 while it guards, and 24 to 84 during its own attacks.

passive_block replaces the 0, guard_block the 65. During attacks, the stun and the like the game's own number stays,
unless the passive block is higher.
"""
import re

from . import titans

PASSIVE, GUARD = 0, 65          # the game's Spike
TOP_GUARD = 85                  # Nina and Uka Uka, the game's highest
PUNCH_PROOF = 4                 # Scorporilla, Shellephant and Yuktopus: what the old "basic punches" setting used
LIMIT = 1000                    # the game's own "blocks everything", while a titan is being jacked
SHIELD = "m_DamageableBehaviour.current_shieldpoints_max_number"

# (strength, who, attack), from the fight trees of the game
ATTACKS = (
    (1, "small", "hits"),
    (2, "crash", "punches, spin and slide"),
    (4, "crash", "combo-ending kick and slide kick"),
    (5, "crash", "quick heavy attacks and spin jump"),
    (5, "small", "special attacks"),
    (6, "crash", "power spin"),
    (10, "crash", "charged and combo heavy attacks"),
    (15, "titan", "roll (Rhinoroller)"),
    (20, "titan", "combos and shots"),
    (25, "titan", "heavy attacks"),
    (30, "titan", "charged heavy attacks and specials"),
    (40, "custom", "Stumble hits"),
    (55, "titan", "roll with Crash riding (Rhinoroller)"),
    (60, "big", "combos"),
    (70, "big", "heavy attacks"),
    (76, "custom", "Knockover and Launch hits"),
    (80, "big", "charged heavy attacks and specials"),
    (90, "big", "strongest special (Nina's)"),
)
CRASH = max(s for s, who, _ in ATTACKS if who == "crash")
WHO = {"small": "small enemies'", "crash": "Crash's", "titan": "titans'", "custom": "custom titans'",
       "big": "big titans' and bosses'"}
ALL = {"small": "everything from small enemies", "crash": "everything Crash does on foot",
       "titan": "everything from ordinary titans", "custom": "custom titans' Stumble, Knockover and Launch hits", "big": "everything from big titans and bosses"}


def values(cfg):
    """(passive block, guard block value), also of a titan saved before these settings: its check box "Takes damage from
    Crash's basic punches" becomes a passive block."""
    old = PASSIVE if cfg.get("basic_punches", True) else PUNCH_PROOF
    return int(cfg.get("passive_block", old)), int(cfg.get("guard_block", GUARD))


def defaults(cfg):
    cfg["passive_block"], cfg["guard_block"] = values(cfg)
    cfg.pop("basic_punches", None)


def changed(cfg):
    return values(cfg) != (PASSIVE, GUARD)


def describe(value):
    """(what is blocked, the weakest attacks that get through) in words."""
    blocked = []
    for who in WHO:
        own = [(s, name) for s, w, name in ATTACKS if w == who]
        names = [name for s, name in own if s <= value]
        if len(names) == len(own):
            blocked.append(ALL[who])
        elif names:
            blocked.append(f"{WHO[who]} {', '.join(names)}")
    weakest = min((s for s, _, _ in ATTACKS if s > value), default=None)
    through = [f"{WHO[w]} {name} ({s})" for s, w, name in ATTACKS if s == weakest]
    return "; ".join(blocked), " and ".join(through)


def table():
    return "\n".join(f"{s}   {WHO[w]} {name}" for s, w, name in ATTACKS)


# -- export -------------------------------------------------------------------------------------------
HELPERS = titans.NOTES + """
local blocks = CottNotes()
function CottBlockStart(s,passive,guard)
  blocks[s] = {passive,guard}
  s.m_DamageableBehaviour:SetBlockThreshold(passive)
end
function CottBlock(s,value,guarding)
  local own = blocks[s]
  if own then
    if guarding then value = own[2] end
    if value < own[1] then value = own[1] end
  end
  s.m_DamageableBehaviour:SetBlockThreshold(value)
end
function CottBlockEnd(s)
  blocks[s] = nil
end
"""
_CALL = re.compile(rb"self\.m_DamageableBehaviour:SetBlockThreshold\( ?(\d+) ?\)")


def start(cfg):
    return b"CottBlockStart(self,%d,%d)" % values(cfg)


def rewrite(code, guards):
    """The game's threshold calls as calls of CottBlock, padded to the same length (record offsets don't move). guards: a 65
    in this code is the guard's (it is also used by the dodges)."""
    def call(m):
        new = b"CottBlock(self,%s%s)" % (m[1], b",1" if guards and int(m[1]) == GUARD else b"")
        return new.ljust(len(m[0]))
    return _CALL.sub(call, code)
