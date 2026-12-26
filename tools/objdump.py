"""Print a level's objectives as readable step lists.  usage: python tools/objdump.py L1_E1 [filter]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cotlib import level, rcf  # noqa: E402
from cotlib.recorder import fmt  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def objectives(data):
    _p, rec = level.record(data)
    out, cur = [], None
    for e in rec.events:
        m = e.path.split(":")[-1]
        if e.path == "NewObjective":
            cur = {"name": e.args[0], "args": [fmt(a) for a in e.args[1:]], "steps": [], "pc": e.pc}
            out.append(cur)
        elif cur is not None and e.path.startswith("NewObjective()"):
            cur["steps"].append((m, [fmt(a) for a in e.args], e.pc))
    return out


def main():
    lvl = sys.argv[1]
    flt = sys.argv[2].lower() if len(sys.argv) > 2 else None
    R = rcf.Rcf(os.path.join(ROOT, "Data", "Original", "default.rcf"))
    for i, o in enumerate(objectives(R.read(f"levels/{lvl}/objectives.lua"))):
        text = o["name"] + " " + " ".join(s[0] + " " + " ".join(s[1]) for s in o["steps"])
        if flt and flt not in text.lower():
            continue
        print(f"[{i}] {o['name']} {' '.join(o['args'])}")
        for m, a, pc in o["steps"]:
            print(f"      {m}({', '.join(a)})")


if __name__ == "__main__":
    main()
