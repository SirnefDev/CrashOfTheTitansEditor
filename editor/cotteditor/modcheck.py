"""Whether the enabled mods can be in the game together: what the mod launcher checks before it starts the game.

What two mods sharing a name does was tried in the game (L1_E1, docs/RESEARCH.md section 67). Two mods that change
the same object are no problem: the later one wins (launcher._conflicts only notes it)."""
from cotlib import customlevel, cutscenes, objectives as objmod


class CantLoad(Exception):
    """The game can't be started with these mods. reasons: one sentence each, for the player."""

    def __init__(self, reasons):
        super().__init__("\n".join(reasons))
        self.reasons = list(reasons)


# Lines of the build that mean a level won't load or an object of a mod won't be there.
BUILD_FAILURES = ("not found in any template script", "no model package for", "has no template script",
                  "the game only has room for")


def labels(infos, files):
    """The mods' names for the messages; the file is added where two mods have the same name."""
    names = [i["name"] for i in infos]
    return [n if names.count(n) == 1 else f"{n} ({f})" for n, f in zip(names, files)]


def short(template):
    return template.split(":")[-1]


def _strings(o):
    if isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from _strings(v)
    elif isinstance(o, str):
        yield o


def _parts(L):
    """[(what it is called for the player, kind, record)] of a level's battles, cutscenes and cameras."""
    return ([("battle", "encounters", e) for e in L.get("encounters", [])]
            + [("objective", "objectives", o) for o in L.get("objectives", [])]
            + [("cutscene", "cutscenes", c) for c in L.get("cutscenes", [])]
            + [("camera", "cameras", c) for c in L.get("cameras", [])])


def _names(kind, rec):
    """[(name space, name, what it is called)] a battle / cutscene puts into the level."""
    if kind == "encounters":
        return [("script", rec["name"], "a battle")] + [("place", e["locator"], "an enemy place")
                                                        for e in rec.get("enemies", []) if e.get("locator")]
    if kind == "objectives":
        return ([("script", rec["name"], "an objective")]
                + [("actor", a["actor_name"], "an enemy") for a in objmod.spawns(rec) if a.get("actor_name")]
                + [("place", loc, "an enemy place") for loc, _p, _r in objmod.locators(rec)])
    if kind == "cutscenes":
        return [("script", cutscenes.objective_name(rec), "a cutscene")]
    return []


# What the game does with the second one of two things with the same name.
LOSES = {"script": "The game would only run one of them.", "actor": "The game would only spawn one of them.",
         "place": "The enemies would all appear in the same spot."}


def _spawned(L):
    """[(species, what spawns it)]"""
    for obj in L.get("objectives", []):
        for a in objmod.spawns(obj):
            yield a["species"], obj["name"]
    for enc in L.get("encounters", []):
        for e in enc.get("enemies", []):
            yield e["species"], enc["name"]
    for key, rep in L.get("replace", {}).items():
        if rep.get("template", "").startswith("Characters:"):
            yield rep["template"], key.split("|")[-1]


def problems(projects, names, spawnable):
    """Reasons why the game can't load these mods together ([] = it can). projects: the enabled mods' edits in load
    order, names: what to call them, spawnable: the templates the game itself can spawn."""
    out = []

    def say(text):
        if text not in out:
            out.append(text)

    titans, levels = {}, {}
    for pr, mod in zip(projects, names):
        for t in pr.get("titans", []):
            other, have = titans.setdefault(t["name"].lower(), (mod, t))
            if other != mod and have != t:
                what = "projectile" if t["name"].startswith("Weapons:") else "titan"
                say(f"“{other}” and “{mod}” both have a {what} called {short(t['name'])}, but not the same one. "
                    "The game can only have one of them.")
        for c in pr.get("custom_levels", []):
            other, have = levels.setdefault(c["level"].lower(), (mod, c))
            if other != mod and have != c:
                say(f"“{other}” and “{mod}” both have a custom level called {c['name']}, but not the same one. "
                    "The game can only have one of them.")
    if len(levels) > customlevel.MAX_LEVELS:
        say(f"These mods have {len(levels)} custom levels together. The game has room for {customlevel.MAX_LEVELS}.")

    records, used, deleted = {}, {}, {}
    for pr, mod in zip(projects, names):
        for lvl, L in pr.get("levels", {}).items():
            for key in L.get("delete", []):
                deleted.setdefault((lvl, key), mod)
            for what, kind, rec in _parts(L):
                other, have = records.setdefault((lvl, kind, rec["uid"]), (mod, rec))
                if other != mod:
                    if have != rec:
                        say(f"“{other}” and “{mod}” have different versions of the {what} {rec['name']} in {lvl}. "
                            "They look like two versions of the same mod: only one of them can be on.")
                    continue                    # the same one in both mods: it goes into the game once
                for space, name, called in _names(kind, rec):
                    first, uid, was = used.setdefault((lvl, space, name), (mod, rec["uid"], called))
                    if first != mod and uid != rec["uid"]:
                        shown = rec["name"] if space == "script" else name
                        both = f"both have {called}" if was == called else f"have {was} and {called}"
                        say(f"“{first}” and “{mod}” {both} called {shown} in {lvl}. {LOSES[space]}")

    known = set(spawnable) | {t["name"] for pr in projects for t in pr.get("titans", [])}
    for pr, mod in zip(projects, names):
        for t in pr.get("titans", []):
            if t.get("source", t["name"]) not in known:
                say(f"The titan {short(t['name'])} of “{mod}” is a copy of {short(t['source'])}, which the game doesn't have.")
        for lvl, L in pr.get("levels", {}).items():
            for species, where in _spawned(L):
                if species not in known:
                    say(f"{where} in {lvl} (“{mod}”) needs the titan {short(species)}, which none of the enabled mods has. "
                        "The game would crash while loading the level.")
            gone = {key.split("|")[-1]: (key, by) for (at, key), by in deleted.items()
                    if at == lvl and by != mod and key not in L.get("delete", [])}
            if gone:
                for what, _kind, rec in _parts(L):
                    for s in _strings(rec):
                        name = s.split("|")[-1]
                        if name in gone and ("|" not in s or s == gone[name][0]):
                            say(f"“{gone[name][1]}” removes {name} from {lvl}, but the {what} {rec['name']} of “{mod}” needs it.")
    return out
