"""Distinct Strong subtypes. Keep indices aligned with the two compiled DE selectors."""
import re
import struct
from . import bfig, passive

TREE = "fighttrees/strong.bfig"
SUBTYPE = "m_FightTreeBehaviour.sub_type_text"
REACTIONS = {
    "Light hit": (861,866,871,933,934,935,1017,1018,1019),
    "Heavy hit": (749,773,823,836,841,846,920,921,922,994,995,996),
    "Knockback / death": (759,767,807,892,901,942),
    "Stunned": (786,),
    "Knockback recovery": (816,951),
}
TURN_NODES = (23,24,25,26)
BOUNCE_NODES = (801,908)
STUN_END = (789,912,925,938)
STUN_RECOVERY = 20000  # second private pose under Getup, maps back to native 816
REACTION_PARENT = {753:749,763:759,780:773,811:807,827:823,840:836,845:841,850:846,
                   865:861,870:866,875:871,896:892,946:942}
SHARED = {i for ids in REACTIONS.values() for i in ids} - set(REACTION_PARENT.values())
SHARED.update(TURN_NODES,BOUNCE_NODES)
# Blocks every Strong titan shares: an attack its guard stopped (nobody riding; ridden: titan by strength of the hit, Crash) and
# using a lever or door (titan, Crash). A custom titan's package doesn't have the game's clips they name: the titan had no animation
# and Crash sat where Spike's back is. Near the sea a death volume below the ground then killed the ridden titan (RESEARCH 68).
BLOCKED = (145,146,147)
RIDDEN_BLOCKED, RIDDEN_USE = (397,398,399,401), (712,713)
# Crash on a titan that is hit (left, right, straight): with the titan's medium hit (994..996) and its light one (1017..1019).
RIDER_HIT = {**dict.fromkeys((998,999,1000),"Heavy hit"), **dict.fromkeys((1021,1022,1023),"Light hit")}
SHARED.update(BLOCKED,RIDDEN_BLOCKED,RIDDEN_USE,RIDER_HIT)


BEAM_PHASE = 21000  # second StrongSpike / ExitWhenDone / CrashSpike triplet
COMBO_BASE = 30000  # paired titan/rider IDs. Native selector sees nodes 509/510.
# Guard attack (Scorporilla's jab out of a block). Jacked: a private copy of exit 611 -> node 612
# (HeavyAttackNormal: titan block 613, rider 614, exits 615..618) under JackedBlock 317; the runtime
# takes the copied exit when West is pressed while blocking and keeps the actor on the copy until it
# leaves. AI: Strong's own AttackShove (133, out of a block) plays the Guard timeline in block 137.
GUARD = 22000
GUARD_FIRST, GUARD_LAST = 611, 618
GUARD_PARENT = 317
GUARD_AI = 137
GUARD_NATIVE = {GUARD_FIRST+2: 86, GUARD_AI: 65}   # native clip frames of the two guard attack blocks


# Guard walk (Battler's walking block): a private copy of Battler's exit 323 -> node 324 (JackedBattlerBlock:
# walk/idle blend 325, rider 326, exits 327..330) under JackedBlock 317. The runtime sends the titan there when
# the block's intro ends (377 / 406 -> 379 JackedBlockIdle otherwise).
GUARD_WALK = 23000
WALK_FIRST, WALK_LAST = 323, 330
# Forced roll on slide floors: another private copy of exit 611 -> node 612, under JackedGround 301. The runtime
# sends the titan there while the floor slides (Roller's ExitSlidyFloor) and back through 618 once it is off it;
# until then only getting hit (615) and unjacking (616) leave it, so 617 / 618 never open by themselves.
ROLL = 24000
ROLL_PARENT = 301
ROLL_SHUT = (617, 618)
# Behavior graphs (cotlib/behavior.py): each combo step as an attack of its own when nobody rides the titan. A private copy
# of Ground's exit 29 -> node 30 (AttackLight: titan block 75, SingleAttack 76, exits 77 and 83) per step, code base
# STEP + STEP_SPAN*step. Step 1 (0) is the game's own 75. The game's AI combo (78 -> 80) stops after two steps.
STEP = 25000
STEP_SPAN = 100
STEP_FIRST, STEP_LAST = 29, 83
STEP_KEEP = {29,30,75,76,77,83}
STEP_MAX = 49
GROUND = 12
# ... and the way out of a guard: the game only leaves Block (118) by a shove. A private copy of exit 29 that leads back to
# Ground. The runtime takes it when the Guard node's time is over.
GUARD_LEAVE = 29990
BLOCK_NODE = 118
# The stars over a stunned titan: HLStunnedEffects, a node of its own under Root that scripts start by name. Each titan gets
# a private copy with its size and height (customtitan._stars).
STARS = 1093


def stars_name(key):
    return "HLStars_"+key[5:]


# One private copy per feature: (code base, first stock record, last stock record).
COPIES = ((GUARD, GUARD_FIRST, GUARD_LAST), (GUARD_WALK, WALK_FIRST, WALK_LAST), (ROLL, GUARD_FIRST, GUARD_LAST))


def guard_source(src):
    """A guard attack copy's stock record index, or None."""
    return src-GUARD+GUARD_FIRST if GUARD<=src<=GUARD+GUARD_LAST-GUARD_FIRST else None


def walk_source(src):
    """A guard walk copy's stock record index, or None."""
    return src-GUARD_WALK+WALK_FIRST if GUARD_WALK<=src<=GUARD_WALK+WALK_LAST-WALK_FIRST else None


def roll_source(src):
    """A forced roll copy's stock record index, or None."""
    return src-ROLL+GUARD_FIRST if ROLL<=src<=ROLL+GUARD_LAST-GUARD_FIRST else None


def step_source(src):
    """(place in the combo, stock record index) of a behavior graph's combo step copy, or None. 1 = the second step."""
    if not STEP<=src<STEP+STEP_SPAN*(STEP_MAX+1) or (src-STEP)%STEP_SPAN>STEP_LAST-STEP_FIRST:
        return None
    return (src-STEP)//STEP_SPAN, (src-STEP)%STEP_SPAN+STEP_FIRST


def expand(data, names, chains=None, phased=(), guards=(), walks=(), rolls=(), steps=None, leaves=(), constant=()):
    """Insert siblings under the original node. An appended top-level block cannot be selected.
    steps: {name: combo steps (1 = the second) that get an attack of their own}; leaves: names with a Guard node;
    constant: names with passive effects."""
    root = bfig.parse(data)
    original = list(root.walk())
    indices = {r: i for i, r in enumerate(original, 1)}
    if len(set(names)) != len(names):
        raise ValueError("Duplicate custom species")
    for name in names:
        if not re.fullmatch(r"Cott_[A-Za-z0-9_]{1,40}", name):
            raise ValueError(f"Invalid species identifier {name!r}")
    rows, mapping = [], {key: {} for key in [None, *names]}
    chains = chains or {}
    guard_rows = {}     # row -> (code base, first stock record, last) of the private copy it belongs to

    def clone_guard(r, parent, key, copy=COPIES[0]):
        base, first, _last = copy
        pos = len(rows) + 1
        mapping[key][base + indices[r] - first] = pos
        guard_rows[pos] = copy
        row = [r, parent, key, 0]
        rows.append(row)
        for child in r.children:
            if copy[0]>=STEP and indices[child] not in STEP_KEEP:
                continue
            clone_guard(child, pos, key, copy)
            row[3] += 1

    def emit(r, parent, species):
        idx = len(rows) + 1
        mapping[species][indices[r]] = idx
        row = [r, parent, species, 0]
        rows.append(row)
        for child in r.children:
            emit(child, idx, species)
            row[3] += 1
            if not species and indices[child]==STARS:
                for key in names:
                    emit(child, idx, key)
                    row[3] += 1
            if species in chains and indices[child] in (509,510):
                length,loop = chains[species]
                stages = ([0] if loop else []) + list(range(2,length))
                for stage in stages:
                    code = COMBO_BASE+2*stage+indices[child]-509
                    mapping[species][code] = len(rows)+1
                    rows.append([child,idx,species,0])
                    row[3] += 1
            if not species and ((indices[r] not in SHARED and bfig.subtype_block(child, "Spike", "Strong")) or
                                indices[child] in SHARED or indices[child] in STUN_END):
                for key in names:
                    emit(child, idx, key)
                    row[3] += 1
                    if indices[child]==816:
                        mapping[key][STUN_RECOVERY] = len(rows)+1
                        rows.append([child,idx,key,0])
                        row[3] += 1

        if not species and indices[r]==639:
            for key in phased:
                for offset in range(3):
                    mapping[key][BEAM_PHASE+offset] = len(rows)+1
                    rows.append([original[668+offset],len(rows) if offset==1 else idx,key,int(offset==0)])
                row[3] += 2
        if not species and indices[r]==GUARD_PARENT:
            for key in guards:
                clone_guard(original[GUARD_FIRST-1], idx, key)
                row[3] += 1
            for key in walks:
                clone_guard(original[WALK_FIRST-1], idx, key, COPIES[1])
                row[3] += 1
        if not species and indices[r]==ROLL_PARENT:
            for key in rolls:
                clone_guard(original[GUARD_FIRST-1], idx, key, COPIES[2])
                row[3] += 1

        if not species and indices[r]==GROUND:
            for key, wanted in (steps or {}).items():
                for step in wanted:
                    if not 0<step<=STEP_MAX:
                        raise ValueError("Too many combo steps for a behavior graph")
                    clone_guard(original[STEP_FIRST-1], idx, key, (STEP+STEP_SPAN*step,STEP_FIRST,STEP_LAST))
                    row[3] += 1
        if not species and indices[r]==passive.NODE:
            for key in constant:
                emit(original[passive.STOCK-1], idx, key)
                row[3] += 1
        if not species and indices[r]==BLOCK_NODE:
            for key in leaves:
                mapping[key][GUARD_LEAVE] = len(rows)+1
                rows.append([original[STEP_FIRST-1],idx,key,0])
                row[3] += 1

    emit(root, 0, None)
    if len(rows) >= 32768:
        raise ValueError("Too many Strong fight tree records")
    out = bytearray(b"fig0")
    for pos,(r, parent, key, count) in enumerate(rows,1):
        label = r.name
        if key in phased and 669<=indices[r]<=671 and mapping[key][indices[r]]!=pos:
            label = key+str(pos)
        elif key in chains and indices[r] in (509,510) and mapping[key][indices[r]]!=pos:
            label = key+str(pos)
        elif key and bfig.subtype_block(r, "Spike", "Strong"):
            label = label[:-5] + key
        elif key and indices[r]==STARS:
            label = stars_name(key)
        elif key and indices[r]==passive.STOCK:
            label = key
        elif key and (indices[r] in SHARED or indices[r] in STUN_END or
                      indices[r]==STEP_FIRST):      # a Spike block has no such record: only the copies under Ground / Block
            label = key+str(pos)
        out += bfig._header(r, label, parent, count)
        body = bytearray(data[r.header_end:r.body_end])
        if r.type not in bfig.BODY_TYPES:
            target = struct.unpack_from(">I", body, 16)[0]
            if key in phased and indices[r]==670 and mapping[key][670]==pos:
                target = 639
            if key in chains and indices[r]==515:
                # The middle attack has another input exit. Re-enter it with
                # the next private leaf instead of falling into the finisher.
                target = 508
            if pos in guard_rows and indices[r]==GUARD_FIRST:
                struct.pack_into(">f", body, 8, 0.)     # switch at once (611 waits for the windup's frame 14)
            copy = guard_rows.get(pos)
            if copy and copy[0]==ROLL and indices[r] in ROLL_SHUT:
                struct.pack_into(">f", body, 0, 1e6)    # earliest frame
            if copy and copy[0]>=STEP and indices[r]==STEP_FIRST:
                struct.pack_into(">f", body, 12, .2)    # blend as the game's AI combo does (exit 79)
            if key and mapping[key].get(GUARD_LEAVE)==pos:
                target = GROUND
            if copy and copy[1]<=target<=copy[2]:
                new = mapping[key][copy[0] + target - copy[1]]
                struct.pack_into(">I", body, 16, new)
            elif target != bfig.NO_TARGET:
                new = mapping[key].get(target, mapping[None].get(target, target))
                struct.pack_into(">I", body, 16, new)
        out += body
    return bytes(out), mapping


def runtime_text(mapping):
    return "".join(f"{key or '-'} {'Spike' if key else '-'} {i} {j}\n"
                   for key, table in mapping.items() for i, j in table.items() if key or i != j)
