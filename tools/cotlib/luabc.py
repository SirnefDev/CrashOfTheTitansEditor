"""Radical's Lua bytecode variant used by Crash of the Titans (Xbox 360).

Reverse engineered from default.rcf scripts (verified: every chunk parses to EOF and re-dumps byte-identical).

Header (14 bytes): 1B 'Lua' 51 | 01 little-endian | 04 int | 04 size_t | 04 instr | 04 number
                   | f32 check 0x4BEFAF3B (= 3.1415926e7)
Function body follows the *Lua 5.0* layout, not 5.1:
    string source (u32 len incl NUL, 0 = inherit)
    i32 lineDefined
    u8 nups, u8 numparams, u8 is_vararg, u8 maxstacksize
    i32 n, u16 lineinfo[n]                       (u16 instead of int)
    i32 n, {string name, i32 startpc, i32 endpc}[n]
    i32 n, string upvalue[n]
    i32 n, {u8 type; 0 nil | 3 f32 | 4 string}[n]
    i32 n, Function protos[n]
    i32 n, u32 code[n]
Instructions use the Lua 5.0 encoding: OP bits 0-5, C 6-14, B 15-23, A 24-31, Bx = bits 6-23,
sBx = Bx - 131071. RK operands >= 250 (MAXSTACK) address constants.
"""
import struct
from dataclasses import dataclass, field

HEADER = b"\x1bLuaQ\x01\x04\x04\x04\x04"
CHECK = struct.pack("<f", 31415926.0)

OPNAMES = [
    "MOVE", "LOADK", "LOADBOOL", "LOADNIL", "GETUPVAL", "GETGLOBAL", "GETTABLE", "SETGLOBAL",
    "SETUPVAL", "SETTABLE", "NEWTABLE", "SELF", "ADD", "SUB", "MUL", "DIV", "POW", "UNM", "NOT",
    "CONCAT", "JMP", "EQ", "LT", "LE", "TEST", "CALL", "TAILCALL", "RETURN", "FORLOOP",
    "FORPREP", "TFORLOOP", "TFORPREP", "SETLIST", "SETLISTO", "CLOSE", "CLOSURE",
]
# Numbering verified from control flow in stock scripts: 0-28 = Lua 5.0, then a 5.1-style FORPREP
# (R(A) -= R(A+2); pc += sBx) inserted at 29; CLOSURE is followed by 5.0-style MOVE/GETUPVAL pseudo-ops.
OP = {n: i for i, n in enumerate(OPNAMES)}
MAXSTACK = 250
MAXARG_sBx = ((1 << 18) - 1) >> 1
FIELDS_PER_FLUSH = 32

_ABX = {OP["LOADK"], OP["GETGLOBAL"], OP["SETGLOBAL"], OP["CLOSURE"], OP["SETLIST"], OP["SETLISTO"]}
_ASBX = {OP["JMP"], OP["FORLOOP"], OP["FORPREP"], OP["TFORPREP"]}


def decode(ins):
    op = ins & 0x3F
    c = (ins >> 6) & 0x1FF
    b = (ins >> 15) & 0x1FF
    a = (ins >> 24) & 0xFF
    bx = (ins >> 6) & 0x3FFFF
    return op, a, b, c, bx, bx - MAXARG_sBx


def abc(op, a, b, c):
    return (op & 0x3F) | ((c & 0x1FF) << 6) | ((b & 0x1FF) << 15) | ((a & 0xFF) << 24)


def abx(op, a, bx):
    return (op & 0x3F) | ((bx & 0x3FFFF) << 6) | ((a & 0xFF) << 24)


def asbx(op, a, sbx):
    return abx(op, a, sbx + MAXARG_sBx)


@dataclass
class Proto:
    source: str = None
    linedefined: int = 0
    nups: int = 0
    numparams: int = 0
    is_vararg: int = 0
    maxstacksize: int = 2
    lineinfo: list = field(default_factory=list)
    locvars: list = field(default_factory=list)  # (name, startpc, endpc)
    upvalues: list = field(default_factory=list)
    consts: list = field(default_factory=list)   # None | float | str
    protos: list = field(default_factory=list)
    code: list = field(default_factory=list)


class _R:
    def __init__(self, data):
        self.d = data
        self.p = 0

    def _u(self, fmt, n):
        v = struct.unpack_from(fmt, self.d, self.p)[0]
        self.p += n
        return v

    def u8(self):
        return self._u("<B", 1)

    def u16(self):
        return self._u("<H", 2)

    def i32(self):
        return self._u("<i", 4)

    def u32(self):
        return self._u("<I", 4)

    def f32(self):
        return self._u("<f", 4)

    def string(self):
        n = self.u32()
        if n == 0:
            return None
        s = self.d[self.p:self.p + n - 1].decode("latin-1")
        self.p += n
        return s


def _read_proto(r, parent_source):
    p = Proto()
    src = r.string()
    p.source = src if src is not None else parent_source
    p._own_source = src is not None
    p.linedefined = r.i32()
    p.nups, p.numparams, p.is_vararg, p.maxstacksize = r.u8(), r.u8(), r.u8(), r.u8()
    p.lineinfo = [r.u16() for _ in range(r.i32())]
    p.locvars = [(r.string(), r.i32(), r.i32()) for _ in range(r.i32())]
    p.upvalues = [r.string() for _ in range(r.i32())]
    for _ in range(r.i32()):
        t = r.u8()
        if t == 0:
            p.consts.append(None)
        elif t == 3:
            p.consts.append(r.f32())
        elif t == 4:
            p.consts.append(r.string())
        else:
            raise ValueError(f"bad constant type {t} at 0x{r.p - 1:X}")
    p.protos = [_read_proto(r, p.source) for _ in range(r.i32())]
    p.code = [r.u32() for _ in range(r.i32())]
    return p


def load(data):
    if not data.startswith(HEADER):
        raise ValueError("not a CotT Lua chunk")
    if data[10:14] != CHECK:
        raise ValueError("unexpected number-format check value")
    r = _R(data)
    r.p = 14
    p = _read_proto(r, None)
    if r.p != len(data):
        raise ValueError(f"trailing bytes: parsed {r.p} of {len(data)}")
    return p


def _wstring(b, s):
    if s is None:
        b += struct.pack("<I", 0)
        return
    raw = s.encode("latin-1") + b"\0"
    b += struct.pack("<I", len(raw)) + raw


def _write_proto(b, p, is_main):
    own = getattr(p, "_own_source", is_main)
    _wstring(b, p.source if own else None)
    b += struct.pack("<iBBBB", p.linedefined, p.nups, p.numparams, p.is_vararg, p.maxstacksize)
    b += struct.pack("<i", len(p.lineinfo)) + struct.pack(f"<{len(p.lineinfo)}H", *p.lineinfo)
    b += struct.pack("<i", len(p.locvars))
    for name, s, e in p.locvars:
        _wstring(b, name)
        b += struct.pack("<ii", s, e)
    b += struct.pack("<i", len(p.upvalues))
    for u in p.upvalues:
        _wstring(b, u)
    b += struct.pack("<i", len(p.consts))
    for k in p.consts:
        if k is None:
            b.append(0)
        elif isinstance(k, (int, float)) and not isinstance(k, bool):
            b.append(3)
            b += struct.pack("<f", float(k))
        else:
            b.append(4)
            _wstring(b, k)
    b += struct.pack("<i", len(p.protos))
    for sp in p.protos:
        _write_proto(b, sp, False)
    b += struct.pack("<i", len(p.code)) + struct.pack(f"<{len(p.code)}I", *p.code)


def dump(p):
    b = bytearray(HEADER + CHECK)
    _write_proto(b, p, True)
    return bytes(b)


def rk(p, x):
    return repr(p.consts[x - MAXSTACK]) if x >= MAXSTACK else f"R{x}"


def disasm(p, indent=""):
    out = [f"{indent}; function <{p.source}:{p.linedefined}> params={p.numparams} "
           f"upv={p.nups} stack={p.maxstacksize} consts={len(p.consts)} protos={len(p.protos)}"]
    for pc, ins in enumerate(p.code):
        op, a, b, c, bx, sbx = decode(ins)
        name = OPNAMES[op] if op < len(OPNAMES) else f"OP{op}"
        line = p.lineinfo[pc] if pc < len(p.lineinfo) else 0
        if op in (OP["LOADK"], OP["GETGLOBAL"], OP["SETGLOBAL"]):
            arg = f"{a} {bx}   ; {p.consts[bx]!r}"
        elif op in _ABX:
            arg = f"{a} {bx}"
        elif op in _ASBX:
            arg = f"{a} {sbx}   ; to {pc + 1 + sbx}"
        elif op in (OP["GETTABLE"], OP["SELF"]):
            arg = f"{a} {b} {c}   ; R{b}[{rk(p, c)}]"
        elif op in (OP["SETTABLE"], OP["ADD"], OP["SUB"], OP["MUL"], OP["DIV"], OP["POW"],
                    OP["EQ"], OP["LT"], OP["LE"]):
            arg = f"{a} {b} {c}   ; {rk(p, b)} {rk(p, c)}"
        else:
            arg = f"{a} {b} {c}"
        out.append(f"{indent}{pc:5d} [{line:4d}] {name:10s} {arg}")
    for sp in p.protos:
        out.append(disasm(sp, indent + "    "))
    return "\n".join(out)


if __name__ == "__main__":
    import sys
    data = open(sys.argv[1], "rb").read()
    proto = load(data)
    assert dump(proto) == data, "round-trip mismatch"
    print(disasm(proto))
