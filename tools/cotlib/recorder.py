"""Execute a level script against recording stubs and return a structured event log.

Every global the script touches that we don't define becomes a Stub. Calling a stub (or a method on it)
appends an Event(path, args, origins, pid, pc) and returns a fresh Stub representing the result.
Closures passed as arguments (actor init functions, e.g. SetBehaviourData) are invoked once with a
recording 'actor' stub so their property writes are captured too.
"""
from dataclasses import dataclass, field

from . import luabc as L
from .luavm import VM, Table, HostFn, Closure, LuaError


@dataclass
class Vec:
    x: float
    y: float
    z: float
    origins: tuple = (None, None, None)   # provenance per component

    def lua_index(self, vm, key):
        if key in ("x", "y", "z"):
            return getattr(self, key)
        if key == "release":
            return HostFn(lambda vm, a, o: [], "release")
        return None

    def lua_arith(self, op, other, swapped=False):
        o = other if isinstance(other, Vec) else Vec(other, other, other)
        f = {L.OP["ADD"]: lambda a, b: a + b, L.OP["SUB"]: lambda a, b: a - b,
             L.OP["MUL"]: lambda a, b: a * b, L.OP["DIV"]: lambda a, b: a / b if b else 0.0}[op]
        if swapped:
            return Vec(f(o.x, self.x), f(o.y, self.y), f(o.z, self.z))
        return Vec(f(self.x, o.x), f(self.y, o.y), f(self.z, o.z))

    def lua_unm(self):
        return Vec(-self.x, -self.y, -self.z)

    def tolist(self):
        return [self.x, self.y, self.z]


@dataclass
class Event:
    path: str                 # e.g. "newActor", "Managers.WorldManager:AddWorldLocator"
    args: list
    origins: list
    pid: int
    pc: int
    context: object = None    # enclosing actor event for events inside init closures
    self_obj: object = None   # receiver for method calls (obj:method())
    result: object = None
    writes: list = field(default_factory=list)  # (stub_path, key, value, origin) on the result


class Stub:
    def __init__(self, rec, path, event=None):
        self.rec, self.path, self.event = rec, path, event
        self.fields = {}

    def lua_index(self, vm, key):
        if key in self.fields:
            return self.fields[key]
        if key == "release":
            return HostFn(lambda vm, a, o: [], "release")
        child = Stub(self.rec, f"{self.path}.{key}", self.event)
        child.method_name = key
        self.fields[key] = child
        return child

    def lua_newindex(self, vm, key, val, origin=None):
        self.fields[key] = val
        owner = self.rec.owner_of.get(id(self))
        tgt = owner if owner is not None else self.event
        if tgt is not None:
            tgt.writes.append((self.path, key, val, origin))

    def lua_call(self, vm, args, origins):
        path = self.path
        receiver = None
        # method call: first arg is the object the method was looked up on
        if args and isinstance(args[0], Stub) and path.startswith(args[0].path + "."):
            receiver = args[0]
            path = args[0].path + ":" + path[len(args[0].path) + 1:]
            args, origins = args[1:], origins[1:]
        return self.rec.record(path, args, origins, self, receiver)

    def lua_unm(self):
        return self

    def lua_arith(self, op, other, swapped=False):
        return self

    def __repr__(self):
        return f"<{self.path}>"


class Recorder:
    def __init__(self):
        self.events = []
        self.vm = VM()
        self.cur_pid = None
        self.cur_pc = None
        self.context = None
        self.owner_of = {}
        self.vm.call_hook = self._hook
        G = self.vm.G
        G.set("tovector", HostFn(self._tovector, "tovector"))
        G.meta = Table()
        G.meta.set("__index", HostFn(self._global_index, "__index"))

    def _hook(self, fn, args, origins, pid, pc):
        self.cur_pid, self.cur_pc = pid, pc

    def _global_index(self, vm, args, origins):
        name = args[1]
        s = Stub(self, name)
        vm.G.set(name, s)
        return [s]

    def _tovector(self, vm, args, origins):
        vals = [float(a) if isinstance(a, (int, float)) else 0.0 for a in (list(args) + [0, 0, 0])[:3]]
        return [Vec(*vals, tuple((list(origins) + [None] * 3)[:3]))]

    def record(self, path, args, origins, stub, receiver=None):
        ev = Event(path, list(args), list(origins), self.cur_pid, self.cur_pc, self.context, self_obj=receiver)
        self.events.append(ev)
        result = Stub(self, f"{path}()", ev)
        self.owner_of[id(result)] = ev
        ev.result = result
        # run init closures passed as arguments with the result as 'self'
        for a in args:
            if isinstance(a, Closure):
                prev = self.context
                self.context = ev
                try:
                    self.vm.call(a, [result])
                except LuaError as e:
                    ev.writes.append(("<error>", "init", str(e), None))
                finally:
                    self.context = prev
        return [result]

    def run(self, proto):
        self.vm.run_main(proto)
        return self.events


def record_file(path_or_bytes):
    data = path_or_bytes if isinstance(path_or_bytes, bytes) else open(path_or_bytes, "rb").read()
    proto = L.load(data)
    rec = Recorder()
    rec.run(proto)
    return proto, rec


def fmt(v):
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, Vec):
        return f"({v.x:g},{v.y:g},{v.z:g})"
    if isinstance(v, Closure):
        return f"<fn#{v.pid}>"
    if isinstance(v, Table):
        return "{" + ", ".join(f"{k}={fmt(x)}" for k, x in list(v.hash.items())[:8]) + "}"
    return repr(v)
