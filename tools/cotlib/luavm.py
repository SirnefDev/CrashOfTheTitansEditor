"""A small interpreter for Crash of the Titans' Lua bytecode variant (see luabc.py).

Purpose: *execute* level scripts (spawn_normal, props_normal, ...) against recording stubs so the editor sees
exactly the objects the game would create, and know which instruction produced every value
(provenance), so edits can be written back as minimal bytecode patches.

Every register holds a value; a parallel array holds its origin: ("k", proto_id, pc, const_index) for values
loaded by LOADK, or None.  Host functions receive (vm, args, origins).
"""
import math

from . import luabc as L

OP = L.OP


class LuaError(Exception):
    pass


class Table:
    __slots__ = ("hash", "meta", "origin")

    def __init__(self):
        self.hash = {}
        self.meta = None
        self.origin = {}   # key -> origin of the stored value

    def get(self, k):
        return self.hash.get(_key(k))

    def set(self, k, v, origin=None):
        k = _key(k)
        if v is None:
            self.hash.pop(k, None)
        else:
            self.hash[k] = v
            if origin is not None:
                self.origin[k] = origin

    def length(self):
        n = 0
        while (n + 1.0) in self.hash:
            n += 1
        return n


def _key(k):
    if isinstance(k, int) and not isinstance(k, bool):
        return float(k)
    return k


class Closure:
    __slots__ = ("proto", "upvals", "pid")

    def __init__(self, proto, upvals, pid):
        self.proto = proto
        self.upvals = upvals
        self.pid = pid


class UpVal:
    __slots__ = ("frame", "idx", "value", "open")

    def __init__(self, frame, idx):
        self.frame, self.idx, self.open, self.value = frame, idx, True, None

    def get(self):
        return self.frame[self.idx] if self.open else self.value

    def set(self, v):
        if self.open:
            self.frame[self.idx] = v
        else:
            self.value = v


class HostFn:
    """Python function callable from Lua: fn(vm, args, origins) -> list of results."""
    __slots__ = ("fn", "name")

    def __init__(self, fn, name=""):
        self.fn, self.name = fn, name

    def __repr__(self):
        return f"<host {self.name}>"


class VM:
    def __init__(self, globals_table=None, step_limit=5_000_000):
        self.G = globals_table or Table()
        self.steps = 0
        self.step_limit = step_limit
        self.proto_ids = {}
        self.call_hook = None  # optional fn(callee, args, origins, pid, pc)

    def pid_of(self, proto):
        return self.proto_ids.setdefault(id(proto), len(self.proto_ids))

    # -- metatable-aware access -----------------------------------------------------------------
    def index(self, obj, key):
        if isinstance(obj, Table):
            v = obj.get(key)
            if v is not None or obj.meta is None:
                return v
            h = obj.meta.get("__index")
            if h is None:
                return None
            if isinstance(h, Table):
                return self.index(h, key)
            return self.call(h, [obj, key])[0] if True else None
        if hasattr(obj, "lua_index"):
            return obj.lua_index(self, key)
        raise LuaError(f"attempt to index {type(obj).__name__} with {key!r}")

    def setindex(self, obj, key, val, origin=None):
        if isinstance(obj, Table):
            if obj.meta is not None and obj.get(key) is None:
                h = obj.meta.get("__newindex")
                if h is not None:
                    if isinstance(h, Table):
                        return self.setindex(h, key, val, origin)
                    self.call(h, [obj, key, val])
                    return
            obj.set(key, val, origin)
            return
        if hasattr(obj, "lua_newindex"):
            return obj.lua_newindex(self, key, val, origin)
        raise LuaError(f"attempt to index-assign {type(obj).__name__}")

    # -- calls ----------------------------------------------------------------------------------
    def call(self, fn, args, origins=None):
        origins = origins or [None] * len(args)
        if isinstance(fn, HostFn):
            r = fn.fn(self, args, origins)
            return list(r) if r is not None else []
        if isinstance(fn, Closure):
            return self._run(fn, args, origins)
        if hasattr(fn, "lua_call"):
            r = fn.lua_call(self, args, origins)
            return list(r) if r is not None else []
        if isinstance(fn, Table) and fn.meta is not None and fn.meta.get("__call") is not None:
            return self.call(fn.meta.get("__call"), [fn] + list(args), [None] + list(origins))
        raise LuaError(f"attempt to call {fn!r}")

    def run_main(self, proto):
        return self._run(Closure(proto, [], self.pid_of(proto)), [], [])

    def _arith(self, op, a, b):
        if not isinstance(a, (int, float)) or not isinstance(b, (int, float)) or isinstance(a, bool) or isinstance(b, bool):
            if hasattr(a, "lua_arith"):
                return a.lua_arith(op, b)
            if hasattr(b, "lua_arith"):
                return b.lua_arith(op, a, swapped=True)
            raise LuaError(f"arithmetic on {a!r} {b!r}")
        if op == OP["ADD"]:
            return a + b
        if op == OP["SUB"]:
            return a - b
        if op == OP["MUL"]:
            return a * b
        if op == OP["DIV"]:
            return a / b if b else math.copysign(math.inf, a) if a else math.nan
        if op == OP["POW"]:
            return a ** b
        raise LuaError("bad arith")

    def _run(self, cl, args, arg_origins):
        p = cl.proto
        pid = cl.pid
        K = p.consts
        R = [None] * max(p.maxstacksize + 8, len(args) + 8)
        O = [None] * len(R)
        for i in range(min(p.numparams, len(args))):
            R[i] = args[i]
            O[i] = arg_origins[i] if i < len(arg_origins) else None
        varargs = list(args[p.numparams:]) if p.is_vararg else []
        if p.is_vararg:  # 5.0 'arg' table
            t = Table()
            for i, v in enumerate(varargs):
                t.set(float(i + 1), v)
            t.set("n", float(len(varargs)))
            R[p.numparams] = t
        open_upvals = {}
        top = 0
        pc = 0
        code = p.code

        def ensure(n):
            if n >= len(R):
                R.extend([None] * (n - len(R) + 8))
                O.extend([None] * (n - len(O) + 8))

        def RK(x):
            return K[x - L.MAXSTACK] if x >= L.MAXSTACK else R[x]

        def RKo(x):
            return ("k", pid, pc - 1, x - L.MAXSTACK) if x >= L.MAXSTACK else O[x]

        def close(level):
            for idx in [i for i in open_upvals if i >= level]:
                uv = open_upvals.pop(idx)
                uv.value = R[idx]
                uv.open = False

        while True:
            self.steps += 1
            if self.steps > self.step_limit:
                raise LuaError("step limit exceeded")
            ins = code[pc]
            pc += 1
            op, a, b, c, bx, sbx = L.decode(ins)
            if op == OP["MOVE"]:
                R[a] = R[b]; O[a] = O[b]
            elif op == OP["LOADK"]:
                R[a] = K[bx]; O[a] = ("k", pid, pc - 1, bx)
            elif op == OP["LOADBOOL"]:
                R[a] = bool(b); O[a] = ("b", pid, pc - 1)
                if c:
                    pc += 1
            elif op == OP["LOADNIL"]:
                for i in range(a, b + 1):
                    R[i] = None; O[i] = None
            elif op == OP["GETUPVAL"]:
                R[a] = cl.upvals[b].get(); O[a] = None
            elif op == OP["GETGLOBAL"]:
                R[a] = self.index(self.G, K[bx]); O[a] = ("g", K[bx])
            elif op == OP["GETTABLE"]:
                R[a] = self.index(R[b], RK(c)); O[a] = None
            elif op == OP["SETGLOBAL"]:
                self.setindex(self.G, K[bx], R[a], O[a])
            elif op == OP["SETUPVAL"]:
                cl.upvals[b].set(R[a])
            elif op == OP["SETTABLE"]:
                self.setindex(R[a], RK(b), RK(c), RKo(c))
            elif op == OP["NEWTABLE"]:
                R[a] = Table(); O[a] = ("t", pid, pc - 1)
            elif op == OP["SELF"]:
                obj = R[b]
                R[a + 1] = obj; O[a + 1] = O[b]
                R[a] = self.index(obj, RK(c)); O[a] = None
            elif op in (OP["ADD"], OP["SUB"], OP["MUL"], OP["DIV"], OP["POW"]):
                R[a] = self._arith(op, RK(b), RK(c)); O[a] = None
            elif op == OP["UNM"]:
                v = R[b]
                R[a] = -v if isinstance(v, (int, float)) else v.lua_unm(); O[a] = None
            elif op == OP["NOT"]:
                R[a] = R[b] is None or R[b] is False; O[a] = None
            elif op == OP["CONCAT"]:
                R[a] = "".join(_tostr(R[i]) for i in range(b, c + 1)); O[a] = None
            elif op == OP["JMP"]:
                pc += sbx
            elif op in (OP["EQ"], OP["LT"], OP["LE"]):
                x, y = RK(b), RK(c)
                if op == OP["EQ"]:
                    r = x == y if type(x) == type(y) or (isinstance(x, (int, float)) and isinstance(y, (int, float))) else False
                elif op == OP["LT"]:
                    r = x < y
                else:
                    r = x <= y
                if r != bool(a):
                    pc += 1
            elif op == OP["TEST"]:
                v = R[b]
                truthy = not (v is None or v is False)
                if truthy == bool(c):
                    R[a] = v; O[a] = O[b]
                else:
                    pc += 1
            elif op in (OP["CALL"], OP["TAILCALL"]):
                fn = R[a]
                nargs = (b - 1) if b else (top - a - 1)
                cargs = R[a + 1: a + 1 + nargs]
                corig = O[a + 1: a + 1 + nargs]
                if self.call_hook:
                    self.call_hook(fn, cargs, corig, pid, pc - 1)
                res = self.call(fn, cargs, corig)
                if op == OP["TAILCALL"]:
                    close(0)
                    return res
                if c == 0:
                    ensure(a + len(res) + 1)
                    for i, v in enumerate(res):
                        R[a + i] = v; O[a + i] = None
                    top = a + len(res)
                else:
                    for i in range(c - 1):
                        R[a + i] = res[i] if i < len(res) else None; O[a + i] = None
            elif op == OP["RETURN"]:
                n = (b - 1) if b else (top - a)
                close(0)
                return R[a: a + n]
            elif op == OP["FORLOOP"]:
                R[a] += R[a + 2]
                step = R[a + 2]
                if (step > 0 and R[a] <= R[a + 1]) or (step <= 0 and R[a] >= R[a + 1]):
                    pc += sbx
            elif op == OP["FORPREP"]:
                R[a] -= R[a + 2]
                pc += sbx
            elif op == OP["TFORLOOP"]:
                res = self.call(R[a], [R[a + 1], R[a + 2]])
                for i in range(c + 1):
                    R[a + 2 + i] = res[i] if i < len(res) else None
                if R[a + 2] is None:
                    pc += 1
            elif op == OP["TFORPREP"]:
                if isinstance(R[a], Table):  # 5.0: iterate a table directly with next
                    R[a + 1] = R[a]
                    R[a] = HostFn(_next, "next")
                pc += sbx
            elif op in (OP["SETLIST"], OP["SETLISTO"]):
                t = R[a]
                n = (bx % L.FIELDS_PER_FLUSH) + 1 if op == OP["SETLIST"] else top - a - 1
                base = bx - (bx % L.FIELDS_PER_FLUSH)
                for i in range(1, n + 1):
                    t.set(float(base + i), R[a + i], O[a + i])
            elif op == OP["CLOSE"]:
                close(a)
            elif op == OP["CLOSURE"]:
                np = p.protos[bx]
                ups = []
                for _ in range(np.nups):
                    pop, pa, pb, pc_, pbx, _s = L.decode(code[pc])
                    pc += 1
                    if pop == OP["GETUPVAL"]:
                        ups.append(cl.upvals[pb])
                    else:  # MOVE
                        uv = open_upvals.get(pb)
                        if uv is None:
                            uv = open_upvals[pb] = UpVal(R, pb)
                        ups.append(uv)
                R[a] = Closure(np, ups, self.pid_of(np)); O[a] = ("c", pid, pc - 1 - np.nups, bx)
            else:
                raise LuaError(f"unimplemented opcode {op}")


def _next(vm, args, origins):
    t, k = args[0], args[1] if len(args) > 1 else None
    keys = list(t.hash.keys())
    if k is None:
        i = 0
    else:
        i = keys.index(_key(k)) + 1
    if i >= len(keys):
        return [None]
    return [keys[i], t.hash[keys[i]]]


def _tostr(v):
    if isinstance(v, float):
        return str(int(v)) if v == int(v) else repr(v)
    return str(v)
