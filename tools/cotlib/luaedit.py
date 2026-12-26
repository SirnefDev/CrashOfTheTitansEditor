"""Structural edits to Crash of the Titans level scripts at the bytecode level (no recompiler needed).

Level-script main chunks are straight-line code (verified: zero jump instructions in spawn_normal,
props_normal, objectives...), so instructions can be inserted anywhere as long as line info and local
variable ranges are shifted. New code only uses the Lua idioms the game's own generator produces.

Operations
  retarget_const(proto, pid, pc, value)     point one LOADK at another constant (strings or numbers)
  append_prop(proto, ...)                   InstantiateActorFromTemplate(...) + SetColour, at end of chunk
  append_locator(proto, ...)                Managers.WorldManager:AddWorldLocator(name, pos, rot)
  insert_after(proto, pc, instructions)     raw insertion with bookkeeping
"""
import struct

from . import luabc as L

OP = L.OP
RK_LIMIT = L.MAXSTACK  # constants with index < 250 can be used directly as RK operands


def dfs(p, out=None):
    out = [] if out is None else out
    out.append(p)
    for s in p.protos:
        dfs(s, out)
    return out


def const(proto, value):
    """Index of `value` in the constant table, appending it if needed (floats compared as float32)."""
    if isinstance(value, bool):
        raise TypeError("booleans are not constants (use LOADBOOL)")
    if isinstance(value, (int, float)):
        want = struct.pack("<f", float(value))
        for i, k in enumerate(proto.consts):
            if isinstance(k, float) and struct.pack("<f", k) == want:
                return i
        proto.consts.append(float(struct.unpack("<f", want)[0]))
    else:
        for i, k in enumerate(proto.consts):
            if isinstance(k, str) and k == value:
                return i
        proto.consts.append(value)
    if len(proto.consts) - 1 > 0x3FFFF:
        raise ValueError("constant table overflow")
    return len(proto.consts) - 1


def retarget_const(proto, pc, value):
    op, a, b, c, bx, sbx = L.decode(proto.code[pc])
    if op != OP["LOADK"]:
        raise ValueError(f"pc {pc} is {L.OPNAMES[op]}, not LOADK")
    proto.code[pc] = L.abx(OP["LOADK"], a, const(proto, value))


class Emitter:
    """Builds an instruction list for one proto. Registers are allocated from `base` upward."""

    def __init__(self, proto, base=0):
        self.p = proto
        self.code = []
        self.top = base
        self.max = base

    def reg(self):
        r = self.top
        self.top += 1
        self.max = max(self.max, self.top)
        return r

    def free_to(self, r):
        self.top = r

    def rk(self, value, scratch):
        """RK operand for a constant: direct if its index < 250, otherwise LOADK into `scratch`."""
        k = const(self.p, value)
        if k < RK_LIMIT:
            return k + RK_LIMIT
        self.code.append(L.abx(OP["LOADK"], scratch, k))
        self.max = max(self.max, scratch + 1)
        return scratch

    def loadk(self, r, value):
        self.code.append(L.abx(OP["LOADK"], r, const(self.p, value)))

    def getglobal(self, r, name):
        self.code.append(L.abx(OP["GETGLOBAL"], r, const(self.p, name)))

    def call(self, fn_reg, nargs, nresults):
        self.code.append(L.abc(OP["CALL"], fn_reg, nargs + 1, nresults + 1))

    def vector(self, vals):
        """r = tovector(x, y, z) -> returns r"""
        r = self.reg()
        self.getglobal(r, "tovector")
        for i, v in enumerate(vals):
            self.loadk(r + 1 + i, float(v))
        self.max = max(self.max, r + 4)
        self.call(r, 3, 1)
        return r

    def method(self, obj_reg, name, arg_regs_or_consts, nresults=0):
        """obj:name(args...) using a fresh call frame at the top of the register stack."""
        f = self.top
        self.max = max(self.max, f + 2 + len(arg_regs_or_consts) + 1)
        # SELF does R(A+1) := obj before reading RK(C), so the name scratch must not be f+1; f+2 is
        # free until the arguments are loaded after the SELF.
        c = self.rk(name, f + 2)
        self.code.append(L.abc(OP["SELF"], f, obj_reg, c))
        for i, a in enumerate(arg_regs_or_consts):
            dst = f + 2 + i
            if isinstance(a, tuple) and a[0] == "reg":
                self.code.append(L.abc(OP["MOVE"], dst, a[1], 0))
            elif isinstance(a, bool):
                self.code.append(L.abc(OP["LOADBOOL"], dst, int(a), 0))
            elif a is None:
                self.code.append(L.abc(OP["LOADNIL"], dst, dst, 0))
            elif isinstance(a, tuple) and a[0] == "global":
                self.getglobal(dst, a[1])
            else:
                self.loadk(dst, a)
        self.call(f, 1 + len(arg_regs_or_consts), nresults)
        return f

    def release(self, r):
        self.method(r, "release", [])


def insert(proto, at, code, line=None):
    """Insert instructions before index `at`, keeping lineinfo and local variable ranges consistent."""
    n = len(code)
    if n == 0:
        return
    if line is None:
        line = proto.lineinfo[at - 1] if at > 0 and proto.lineinfo else 0
    proto.code[at:at] = code
    if proto.lineinfo:
        proto.lineinfo[at:at] = [line] * n
    locs = []
    for name, s, e in proto.locvars:
        if s >= at:
            s += n
        if e >= at:
            e += n
        locs.append((name, s, e))
    proto.locvars = locs


def delete(proto, start, end):
    """Remove instructions [start, end), keeping lineinfo and local variable ranges consistent.
    Locals that live entirely inside the removed range are dropped."""
    n = end - start
    if n <= 0:
        return
    del proto.code[start:end]
    if proto.lineinfo:
        del proto.lineinfo[start:end]
    locs = []
    for name, s, e in proto.locvars:
        if s >= start and e <= end:
            continue

        def fix(x):
            return x - n if x >= end else (start if x > start else x)
        locs.append((name, fix(s), fix(e)))
    proto.locvars = locs


PROP_BLOCK_GLOBALS = {"tovector", "InstantiateActorFromTemplate"}


def prop_block(proto, call_pc):
    """[start, end) of the statements that create one prop in a props script:
        pos/rot/scale = tovector(...) ; actor = InstantiateActorFromTemplate('.:', name, tpl, pos, rot, scale)
        <release vectors> ; actor:SetColour(tovector(r, g, b)) ; <release>
    Blocks reuse the same base register, so the block ends where the next tovector into it begins.
    Raises ValueError unless the range holds only those statements (never removes unrelated code)."""
    op, fa, *_ = L.decode(proto.code[call_pc])
    if op != OP["CALL"]:
        raise ValueError("not a CALL")
    # the position vector is moved into fa+4 from the block's base register
    o, a, b, *_ = L.decode(proto.code[call_pc - 3])
    if o != OP["MOVE"] or a != fa + 4:
        raise ValueError("unexpected prop call layout")
    base = b

    def is_vec_start(pc):
        o, a, _b, _c, bx, _ = L.decode(proto.code[pc])
        return o == OP["GETGLOBAL"] and a == base and proto.consts[bx] == "tovector"
    start = call_pc - 1
    while start >= 0 and not is_vec_start(start):
        start -= 1
    if start < 0:
        raise ValueError("prop block start not found")
    end = call_pc + 1
    last = end_of_main(proto)
    while end < last and not is_vec_start(end):
        o, a, _b, _c, bx, _ = L.decode(proto.code[end])
        if o not in (OP["GETGLOBAL"], OP["LOADK"], OP["CALL"], OP["MOVE"], OP["SELF"]) or \
                (o == OP["GETGLOBAL"] and (a == base or proto.consts[bx] not in PROP_BLOCK_GLOBALS)):
            break                                   # other code follows the prop
        end += 1
    for pc in range(start, end):
        o, a, _b, _c, bx, _ = L.decode(proto.code[pc])
        if o in (OP["GETGLOBAL"], OP["SETGLOBAL"]) and proto.consts[bx] not in PROP_BLOCK_GLOBALS:
            raise ValueError(f"prop block contains other code ({proto.consts[bx]})")
        if o not in (OP["GETGLOBAL"], OP["LOADK"], OP["CALL"], OP["MOVE"], OP["SELF"], OP["LOADNIL"],
                     OP["LOADBOOL"]):
            raise ValueError(f"prop block contains {L.OPNAMES[o]}")
    for name, s, e in proto.locvars:   # a local made here and used after the block -> later code needs it
        if start <= s < end and e > end:
            raise ValueError(f"local {name} of the prop block is used later")
    return start, end


def end_of_main(proto):
    """Insertion point: just before the final RETURN of a straight-line chunk."""
    last = len(proto.code) - 1
    op = L.decode(proto.code[last])[0]
    if op != OP["RETURN"]:
        raise ValueError("chunk does not end with RETURN")
    return last


def append_prop(proto, name, template, position, rotation, scale, colour=(255, 255, 255)):
    e = Emitter(proto, 0)
    rp, rr, rs = e.vector(position), e.vector(rotation), e.vector(scale)
    ra = e.reg()
    e.max = max(e.max, ra + 8)
    e.getglobal(ra, "InstantiateActorFromTemplate")
    e.loadk(ra + 1, ".:")
    e.loadk(ra + 2, name)
    e.loadk(ra + 3, template)
    for i, src in enumerate((rp, rr, rs)):
        e.code.append(L.abc(OP["MOVE"], ra + 4 + i, src, 0))
    e.call(ra, 6, 1)                       # ra = actor
    e.free_to(ra + 1)
    rc = e.vector(colour)
    e.method(ra, "SetColour", [("reg", rc)])
    for r in (rp, rr, rs, rc):
        e.release(r)
    _emit(proto, e, end_of_main(proto))


def append_path(proto, path_name, points, path_type=0, speed=2.0, rot_type=0):
    """A platform's path, as the story levels' props_normal makes them (L1_E3 prp_pusherlarge1, L2_E1 elevators):
        Managers.WorldManager:CreatePath('.:<actor>:<path>')
        :SetPathType(t)  :SetPathSpeed(0, speed)  :SetPathRotType(r)
        per point i: :AddPathPoint(path, i, {x, y, z}) :SetPathPointDuration(d) :SetPathPointWaitType(w)
                     :SetPathPointAdditionalSpeed(0) :CompletePoint()
    points: [(position xyz, duration, wait type)]. The path belongs to the actor named in it."""
    e = Emitter(proto, 0)
    rm = e.reg()
    e.getglobal(rm, "Managers")
    c = e.rk("WorldManager", rm + 1)
    e.code.append(L.abc(OP["GETTABLE"], rm, rm, c))
    e.method(rm, "CreatePath", [path_name])
    e.method(rm, "SetPathType", [float(path_type)])
    e.method(rm, "SetPathSpeed", [0.0, float(speed)])
    e.method(rm, "SetPathRotType", [float(rot_type)])
    for i, (pos, duration, wait) in enumerate(points):
        rt = e.reg()
        e.max = max(e.max, rt + 4)
        e.code.append(L.abc(OP["NEWTABLE"], rt, 3, 0))
        for k in range(3):
            e.loadk(rt + 1 + k, float(pos[k]))
        e.code.append(L.abx(OP["SETLIST"], rt, 2))         # rt[1..3] = rt+1..rt+3 (Lua 5.0 SETLIST)
        e.method(rm, "AddPathPoint", [path_name, float(i), ("reg", rt)])
        e.free_to(rt)
        e.method(rm, "SetPathPointDuration", [float(duration)])
        e.method(rm, "SetPathPointWaitType", [float(wait)])
        e.method(rm, "SetPathPointAdditionalSpeed", [0.0])
        e.method(rm, "CompletePoint", [])
    e.free_to(rm)
    _emit(proto, e, end_of_main(proto))


def append_locator(proto, name, position, rotation):
    e = Emitter(proto, 0)
    rp, rr = e.vector(position), e.vector(rotation)
    rm = e.reg()
    e.getglobal(rm, "Managers")
    c = e.rk("WorldManager", rm + 1)
    e.code.append(L.abc(OP["GETTABLE"], rm, rm, c))
    e.method(rm, "AddWorldLocator", [name, ("reg", rp), ("reg", rr)])
    e.free_to(rm)
    e.release(rp)
    e.release(rr)
    _emit(proto, e, end_of_main(proto))


# -- trigger volumes ------------------------------------------------------------------------------
# spawn_normal creates each box as
#   fn = function(bc) local b = bc:GetBehaviourByName('m_TriggerVolumeBehaviour'); b.player_only_state = true
#                     b.trigger_box_size = tovector(sx, sy, sz) ... end
#   newActor(TriggerVolumeBox, '.:', name, pos, rot, size, fn, nil, false, true)
# The size is given twice (constructor and setup function); both must agree.


def volume_setup_proto(proto, call_pc):
    """Child proto of the setup function passed to the newActor call at call_pc."""
    op, fa, *_ = L.decode(proto.code[call_pc])
    fn_reg = fa + 7
    src = None
    for pc in range(call_pc - 1, -1, -1):
        o, a, b, c, bx, _ = L.decode(proto.code[pc])
        if src is None and o == OP["MOVE"] and a == fn_reg:
            src = b
        elif src is not None and o == OP["CLOSURE"] and a == src:
            return proto.protos[bx]
    return None


def set_setup_box_size(child, size):
    """Retarget the three tovector() constants feeding trigger_box_size in a volume setup function."""
    code = child.code
    for pc, ins in enumerate(code):
        o, a, b, c, bx, _ = L.decode(ins)
        if o == OP["GETGLOBAL"] and child.consts[bx] == "tovector" and pc + 3 < len(code):
            for i in range(3):
                retarget_const(child, pc + 1 + i, float(size[i]))
            return True
    return False


def volume_setup_model(proto):
    """The setup function of a trigger box in this chunk (to copy for new boxes), or None."""
    return next((p for p in proto.protos if "trigger_box_size" in p.consts), None)


def append_volume(proto, name, position, rotation, size, cls="TriggerVolumeBox", model=None):
    """Append a trigger box exactly like the level's own (setup function copied from an existing box; a chunk
    without any, like a custom level's empty scripts, uses `model` from another level). cls TriggerVolumeBox or
    DeathTriggerVolumeBox (kills the player: pits)."""
    import copy
    model = volume_setup_model(proto) or model
    if model is None:
        raise ValueError("no trigger volume in this script to copy the setup function from")
    child = copy.deepcopy(model)
    if not set_setup_box_size(child, size):
        raise ValueError("unexpected trigger volume setup function")
    proto.protos.append(child)
    e = Emitter(proto, 0)
    rf = e.reg()
    e.code.append(L.abx(OP["CLOSURE"], rf, len(proto.protos) - 1))
    rp, rr, rs = e.vector(position), e.vector(rotation), e.vector(size)
    ra = e.reg()
    e.max = max(e.max, ra + 12)
    e.getglobal(ra, "newActor")
    e.getglobal(ra + 1, cls)
    e.loadk(ra + 2, ".:")
    e.loadk(ra + 3, name)
    for i, src in enumerate((rp, rr, rs, rf)):
        e.code.append(L.abc(OP["MOVE"], ra + 4 + i, src, 0))
    e.code.append(L.abc(OP["LOADNIL"], ra + 8, ra + 8, 0))
    e.code.append(L.abc(OP["LOADBOOL"], ra + 9, 0, 0))
    e.code.append(L.abc(OP["LOADBOOL"], ra + 10, 1, 0))
    e.call(ra, 10, 2)
    e.free_to(ra)
    for r in (rp, rr, rs):
        e.release(r)
    _emit(proto, e, end_of_main(proto))


def _emit(proto, e, at):
    insert(proto, at, e.code)
    proto.maxstacksize = max(proto.maxstacksize, min(250, e.max + 2))


def append_objective(proto, name, level, steps):
    """Append  local o = NewObjective(name, level); o:Step(args)...  to an objectives main chunk.
    steps: [(method, [args])]; args are str/float/bool/None or ("global", "EEnum_VALUE")."""
    e = Emitter(proto, 0)
    ro = e.reg()
    e.getglobal(ro, "NewObjective")
    e.loadk(ro + 1, name)
    e.loadk(ro + 2, level)
    e.max = max(e.max, ro + 3)
    e.call(ro, 2, 1)
    for method, args in steps:
        f = e.top
        e.max = max(e.max, f + 2 + len(args) + 1)
        c = e.rk(method, f + 2)
        e.code.append(L.abc(OP["SELF"], f, ro, c))
        for i, a in enumerate(args):
            dst = f + 2 + i
            if isinstance(a, tuple) and a[0] == "global":
                e.getglobal(dst, a[1])
            elif isinstance(a, bool):
                e.code.append(L.abc(OP["LOADBOOL"], dst, int(a), 0))
            elif a is None:
                e.code.append(L.abc(OP["LOADNIL"], dst, dst, 0))
            elif isinstance(a, (int, float)):
                e.loadk(dst, float(a))
            else:
                e.loadk(dst, a)
        e.call(f, 1 + len(args), 0)
    _emit(proto, e, end_of_main(proto))


# -- per-level prop templates ---------------------------------------------------------------------
# levels/<L>/NonSpawnableTemplateActor.blua only defines the prop templates that level uses; instantiating
# any other template hangs the level load (verified in game 2026-10-05). Main chunk layout:
#   CLOSURE r,Bx ; SETGLOBAL r,'SetBehaviourDataX'                      helper functions
#   LOADK 0,name ; GETGLOBAL 1,'NonSpawnableTemplateActorFunctions' ;
#   CLOSURE 2,Bx ; MOVE 0,0 (upvalue templateName) ; SETTABLE 1,0,2 ; CLOSE 0      one per template
TEMPLATE_TABLE = "NonSpawnableTemplateActorFunctions"


def template_index(proto):
    """{template name: proto index} and {helper global: proto index} defined by a template script."""
    templates, helpers = {}, {}
    code = proto.code
    for pc, ins in enumerate(code):
        op, a, b, c, bx, _ = L.decode(ins)
        if op == OP["CLOSURE"] and pc + 1 < len(code):
            nxt = L.decode(code[pc + 1 + proto.protos[bx].nups])
            if nxt[0] == OP["SETGLOBAL"] and nxt[1] == a:
                helpers[proto.consts[nxt[4]]] = bx
        if op == OP["GETGLOBAL"] and proto.consts[bx] == TEMPLATE_TABLE and pc >= 1 and pc + 2 < len(code):
            lop, la, _b, _c, lbx, _ = L.decode(code[pc - 1])
            cop, ca, _b2, _c2, cbx, _ = L.decode(code[pc + 1])
            if lop == OP["LOADK"] and cop == OP["CLOSURE"]:
                templates[proto.consts[lbx]] = cbx
    return templates, helpers


def _globals_used(p, out=None):
    out = set() if out is None else out
    for ins in p.code:
        op, a, b, c, bx, _ = L.decode(ins)
        if op == OP["GETGLOBAL"]:
            out.add(p.consts[bx])
    for s in p.protos:
        _globals_used(s, out)
    return out


def transplant_templates(target, sources, names, available=()):
    """Copy template definitions (and the helper functions they call) from source template scripts into
    `target` (all luabc protos). Returns (added template names, names not found anywhere)."""
    import copy as _copy

    t_templates, t_helpers = template_index(target)
    src_idx = [(s, *template_index(s)) for s in sources]
    at = end_of_main(target)
    code, added, missing, new_locs = [], [], [], []

    def add_proto(p):
        q = _copy.deepcopy(p)
        q._own_source = False
        target.protos.append(q)
        return len(target.protos) - 1

    def ensure_helper(name):
        if name in t_helpers or name in available:   # available: defined by always-loaded global scripts
            return True
        for s, _tpl, hel in src_idx:
            if name in hel:
                p = s.protos[hel[name]]
                for g in _globals_used(p):
                    if g.startswith("SetBehaviourData"):
                        ensure_helper(g)
                bx = add_proto(p)
                code.extend([L.abx(OP["CLOSURE"], 0, bx), L.abx(OP["SETGLOBAL"], 0, const(target, name))])
                t_helpers[name] = bx
                return True
        return False

    for name in names:
        if name in t_templates:
            continue
        src = next(((s, tpl[name]) for s, tpl, _h in src_idx if name in tpl), None)
        if src is None:
            missing.append(name)
            continue
        s, bx = src
        p = s.protos[bx]
        for g in sorted(_globals_used(p)):
            if g.startswith("SetBehaviourData") and not ensure_helper(g):
                missing.append(f"{name} (helper {g})")
        nb = add_proto(p)
        start = len(code)
        code.extend([L.abx(OP["LOADK"], 0, const(target, name)),
                     L.abx(OP["GETGLOBAL"], 1, const(target, TEMPLATE_TABLE)),
                     L.abx(OP["CLOSURE"], 2, nb),
                     L.abc(OP["MOVE"], 0, 0, 0),
                     L.abc(OP["SETTABLE"], 1, 0, 2),
                     L.abc(OP["CLOSE"], 0, 0, 0)])
        new_locs.append(("templateName", start + 1, start + 5))
        t_templates[name] = nb
        added.append(name)
    if code:
        insert(target, at, code)
        target.locvars.extend((n, at + s0, at + e0) for n, s0, e0 in new_locs)
        target.maxstacksize = max(target.maxstacksize, 3)
    return added, missing


def call_span(proto, call_pc):
    """[start, call_pc] of a method-call statement `obj:m(args)`: walks back to the SELF that set up the call."""
    op, a, *_ = L.decode(proto.code[call_pc])
    if op != OP["CALL"]:
        raise ValueError("not a CALL")
    pc = call_pc - 1
    while pc >= 0:
        o, aa, b, c, bx, sbx = L.decode(proto.code[pc])
        if o == OP["SELF"] and aa == a:
            return pc, call_pc
        pc -= 1
    raise ValueError("SELF for call not found")


def duplicate_call_after(proto, call_pc, arg_overrides):
    """Copy the method call ending at call_pc and insert the copy right after it.
    arg_overrides: {arg index (0-based, excluding self): new constant value} applied to LOADK args."""
    start, end = call_span(proto, call_pc)
    block = list(proto.code[start:end + 1])
    op, fa, *_ = L.decode(block[-1])
    # argument i lives in register fa + 2 + i
    for i, ins in enumerate(block):
        o, a, b, c, bx, sbx = L.decode(ins)
        if o == OP["LOADK"] and a - fa - 2 in arg_overrides:
            block[i] = L.abx(OP["LOADK"], a, const(proto, arg_overrides[a - fa - 2]))
    line = proto.lineinfo[end] if proto.lineinfo else None
    insert(proto, end + 1, block, line)
    return end + 1, end + len(block)
