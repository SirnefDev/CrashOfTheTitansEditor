"""Custom objectives: an editor-friendly description compiled into the game's own objective scripts.

The game runs every objective of a level in parallel from level load; each one executes its steps in
order (WAIT_* blocks until true, DO_* acts). A custom objective becomes:

  <name>            main:   start trigger -> preload -> flag <name>_Active on -> ON START actions ->
                            completion wait -> flag off -> remove leftover wave enemies -> ON FINISH actions
  <name>__During    helper: wait for <name>_Active -> DURING actions -> wait (wave cleared | N seconds) ->
                            restart (so it repeats for as long as the objective is active: infinite spawns)
  <name>__Count*    helpers that count kills / broken objects when the game has no direct wait for it

Data (project ledits["objectives"], list of):
  {"uid", "name",
   "start":    {"type": "level"} | {"type": "objective", "name"} | {"type": "volume", "name", "by"}
               | {"type": "flag", "name", "value"} | {"type": "jacking"} | {"type": "jack", "group"},
   "max_attack_power": 2000,   (ATTACK_POWER)
   "on_start":  [action...],
   "during":    {"actions": [action...], "repeat": "cleared" | "seconds", "seconds": 10},
   "complete":  {"type": "defeat", "group", "count"}      count 0 = all of them
              | {"type": "destroy", "props": [actor names], "count", "state": "broken"}
              | {"type": "time", "seconds"} | {"type": "none"},
   "on_finish": [action...],
   "clear_on_finish": true,      remove the DURING enemies still alive when the objective completes
   "repeat": false}
Actions:
  {"type": "spawn", "species", "group", "locator", "position", "rotation", "actor_name", "opening",
                    "strength": 20, "attacking": true, "ai": true,
                    "sight": 20,                               this enemy's own sight (SIGHT below); none = its species'
                    "radii": {species: {node id: radius}}}     a behavior graph's radiuses for this enemy (behavior.py)
  {"type": "collectable", "template", "group", "locator", "position"}   e.g. Collectables:c_freeJack (free-jack mask)
  {"type": "ai", "actor", "enabled", "locator"}            switch an enemy's AI on/off
  {"type": "prop_message", "prop", "message"}              OPEN / CLOSE / ENABLE / DISABLE / BREAK / DESTROY
  {"type": "music", "cue", "track"(default <level>_music), "interrupt": false}
  {"type": "announce", "text", "seconds"}                  big centre text (localisation key)
  {"type": "message", "text", "seconds"}                   message bar (localisation key)
  {"type": "wait", "seconds"} | {"type": "flag", "name", "value"} | {"type": "clear_group", "group"}
  {"type": "restart_objective", "name"}
"""

TRIGGERED_BY = {"either": "ETriggeredBy_EITHER_PLAYER", "both": "ETriggeredBy_BOTH_PLAYERS",
                "mid": "ETriggeredBy_MID_POINT_OF_ALL_ACTIVE_PLAYERS"}
PROP_MESSAGES = ["OPEN", "CLOSE", "ENABLE", "DISABLE", "BREAK", "DESTROY", "AT_REST"]
ANNOUNCEMENTS = ["InGame_Announcement_Go", "InGame_Announcement_Alright", "InGame_Announcement_TryAgain",
                 "InGame_Announcement_Minion", "InGame_Announcement_Combo", "Char_1", "Char_2", "Char_3"]
# Kills are counted with the game's per-species death statistics (EStatInt_<X>Deaths). Objects and kills of
# mixed species are summed into a statistic no level, fight tree or menu of the game uses (only its *increase* while the
# objective runs is checked). Not EStatInt_SpecialProps, which the game's "break 3 special props" objectives count in:
# the results screen shows it as the spybots destroyed.
COUNTER_STAT = "EStatInt_IntroIdolCount"
STAT_SPECIES = {"UkaUkaBoss": "UkaUka"}
# AI off = what the game's mojo rooms do with the titan the player is meant to jack: spawn it not attacking
# and make it guard its own spot with a tiny radius.
AI_OFF_RADIUS = 0.1
# A single enemy's sight = the area DO_AI_SetGuardInfo(actor, on, place, place, near, far) gives it, what the game's
# own levels do 271 times. While it has one its species' sight counts for nothing: it goes for Crash while he is within
# `near` of the place, all around, and walks back once he isn't. Up to `far` it is "alert", which only shows in its
# awareness state (docs/RESEARCH.md 66); the game's levels have it 10 or more above `near`.
SIGHT, SIGHT_ALERT = 20.0, 10.0
SIGHT_LIMITS = (0.5, 300.0)


def music_source(a):
    """Chapter a music action takes its cue from (None = the level's own music)."""
    if a.get("from"):
        return a["from"]
    t = a.get("track") or ""
    return t[:-len("_music")] if t.endswith("_music") else None


def music_import_name(src_level, cue):
    return f"{cue}__{src_level}"


def music_imports(objs, level):
    """{(source level, cue)} that must be copied into `level`'s music set for these objectives."""
    out = set()
    for o in objs:
        for a in all_actions(o):
            if a.get("type") == "music":
                src = music_source(a)
                if src and src != level:
                    out.add((src, a["cue"]))
    return out


def stat_for(species):
    n = species.split(":")[-1]
    return f"EStatInt_{STAT_SPECIES.get(n, n)}Deaths"


def G(name):
    return ("global", name)


# DO_SetMaxAttackPower: the budget the battle's enemies attack from. With too little, big titans can't afford an
# attack: they keep a distance from Crash and never attack, even when he walks right up to them (verified in game
# 2026-12-03: Shellephant at 200 backed off to 12.6 m and stayed; at 2000 it knocked Crash down within seconds).
# The game uses 100-500 for its first Spike fights, 800-2000 for the bigger titans, 15000 for bosses.
ATTACK_POWER = 2000.0
OLD_ATTACK_POWER = 200.0      # the editor's default before 2026-12-03


def migrate_project(project):
    """Battles saved with the editor's old default attack power (200: most titans never attacked) get the new
    default, once per project (marker "attack_power_v2"). Returns how many changed."""
    if project.get("attack_power_v2"):
        return 0
    n = 0
    for ledits in (project.get("levels") or {}).values():
        for obj in ledits.get("objectives") or []:
            if float(obj.get("max_attack_power", OLD_ATTACK_POWER)) == OLD_ATTACK_POWER and spawns(obj):
                obj["max_attack_power"] = ATTACK_POWER
                n += 1
    project["attack_power_v2"] = True
    return n


def all_actions(obj):
    return list(obj.get("on_start", [])) + list((obj.get("during") or {}).get("actions", [])) + \
        list(obj.get("on_finish", []))


def spawns(obj):
    return [a for a in all_actions(obj) if a.get("type") == "spawn"]


def placed(obj):
    """Actions with a position in the level (enemies and collectables): each gets its own locator."""
    return [a for a in all_actions(obj) if a.get("type") in ("spawn", "collectable")]


def sight(a):
    """(near, far) of a spawned enemy's own sight, or None."""
    if not a.get("sight"):
        return None
    lo, hi = SIGHT_LIMITS
    near = min(hi, max(lo, float(a["sight"])))
    return near, near+SIGHT_ALERT


def actor_name(obj, a, i):
    """Enemies whose AI is off or that have their own sight need a name (DO_AI_* address actors by name)."""
    if a.get("actor_name"):
        return a["actor_name"]
    if a.get("ai", True) is False or sight(a) or a.get("species") in obj.get("patrols",{}):
        return f"{obj['name']}_E{i}"
    return ""


def locators(obj):
    """[(name, position, rotation)] the objective's spawns need (added to spawn_normal)."""
    return [(a["locator"], a["position"], a.get("rotation", [0, 0, 0])) for a in placed(obj)
            if a.get("position") is not None]


# "Move object" action -> the platform message (verified in game 2026-12-02: PAUSE holds a platform where it is,
# CONTINUE sets it going again)
MOVE_MESSAGES = {"start": "CONTINUE", "stop": "PAUSE"}


def _action_steps(obj, acts, level, counter, warnings):
    steps = []
    power_set = False
    for a in acts:
        t = a.get("type")
        if t == "spawn":
            if not power_set:
                steps.append(("DO_SetMaxAttackPower", [float(obj.get("max_attack_power", ATTACK_POWER))]))
                power_set = True
            counter[0] += 1
            name = actor_name(obj, a, counter[0])
            ai = a.get("ai", True)
            steps.append(("DO_SpawnEnemy", [a["group"], name, a["species"], a["locator"], a.get("opening", ""),
                                            float(a.get("strength", 20)), bool(a.get("attacking", True)) and ai]))
            if not ai:
                steps.append(("DO_AI_SetGuardInfo", [name, True, a["locator"], a["locator"],
                                                     AI_OFF_RADIUS, AI_OFF_RADIUS]))
            elif sight(a):
                steps.append(("DO_AI_SetGuardInfo", [name, True, a["locator"], a["locator"], *sight(a)]))
            elif a["species"] in obj.get("patrols",{}):
                radius = float(obj["patrols"][a["species"]])
                steps.append(("DO_AI_SetGuardInfo",[name,True,a["locator"],a["locator"],radius,radius]))
        elif t == "raw":                       # any objective command, for experiments
            steps.append((a["method"], [tuple(x) if isinstance(x, list) else x for x in a.get("args", [])]))
        elif t == "collectable":
            steps.append(("DO_SpawnCollectable", [a.get("group") or f"{obj['name']}_Pickups", "",
                                                  a.get("template", "Collectables:c_freeJack"), a["locator"], 0.0]))
        elif t == "ai":
            loc = a.get("locator") or ""
            if a.get("enabled", True):
                steps.append(("DO_AI_SetGuardInfo", [a["actor"], False, loc, loc, AI_OFF_RADIUS, AI_OFF_RADIUS]))
                steps.append(("DO_AI_SetAwarenessState", [a["actor"], G("ENPCAwarenessState_AWARE")]))
            else:
                steps.append(("DO_AI_SetGuardInfo", [a["actor"], True, loc, loc, AI_OFF_RADIUS, AI_OFF_RADIUS]))
        elif t == "prop_message":
            steps.append(("DO_StatePropMessage", [a["prop"], a.get("message", "OPEN")]))
        elif t == "play_cutscene":              # a custom cutscene (cotlib.cutscenes): play it, wait for its end
            steps.append(("DO_SetNamedFlag", [f"CottPlay_{a['cutscene']}", True]))
            if a.get("wait", True):
                steps.append(("WAIT_CheckNamedFlag", [f"CottPlay_{a['cutscene']}", False]))
        elif t == "move_object":                # a moving model prop (or any platform): start / stop it on its path
            steps.append(("DO_PlatformMessage", [a["object"], MOVE_MESSAGES.get(a.get("do", "start"), "CONTINUE")]))
        elif t == "music":
            # A level only plays its own music set (verified 2026-10-07 by recording the game's audio), so music
            # from another chapter is copied into it at export (cotlib.music) under the name below.
            track = f"{level}_music"
            src = music_source(a)
            cue = a["cue"] if src in (None, level) else music_import_name(src, a["cue"])
            if a.get("interrupt"):
                steps.append(("DO_InterruptMusic", [track, cue]))
            else:
                steps.append(("DO_StartMusic", [track, cue, bool(a.get("flag", False))]))
        elif t == "resume_music":
            steps.append(("DO_ResumeInterruptedMusic", []))
        elif t == "announce":
            steps.append(("DO_DisplayAnnouncement", [a["text"], float(a.get("seconds", 3))]))
        elif t == "message":
            steps.append(("DO_DisplayMessageBar", [a["text"], float(a.get("seconds", 3))]))
        elif t == "wait":
            steps.append(("WAIT_Time", [max(0.1, float(a.get("seconds", 1)))]))
        elif t == "flag":
            steps.append(("DO_SetNamedFlag", [a["name"], bool(a.get("value", True))]))
        elif t == "clear_group":
            steps.append(("DO_ClearSpawnGroup", [a["group"]]))
        elif t == "restart_objective":
            steps.append(("DO_RestartObjectiveByName", [a["name"]]))
        else:
            warnings.append(f"{obj['name']}: unknown action {t!r} skipped")
    return steps


def _start_steps(start):
    t = (start or {}).get("type", "level")
    if t == "objective":
        return [("WAIT_ObjectiveComplete", [start["name"]])]
    if t == "volume":
        return [("WAIT_TriggerVolume", [start["name"], G(TRIGGERED_BY[start.get("by", "mid")])])]
    if t == "flag":
        return [("WAIT_CheckNamedFlag", [start["name"], bool(start.get("value", True))])]
    if t == "jacking":
        return [("WAIT_Jacking", [])]
    if t == "jack":
        return [("WAIT_Jack", [start["group"]])]
    if t == "cutscene":                                  # a cutscene's "trigger" event starts it
        return [("WAIT_CheckNamedFlag", [f"CottTrigger_{start.get('objective_name', '')}", True])]
    return [("WAIT_ObjectiveComplete", ["SpawnPlayer"])]   # level start (the player exists)


def without_sight(obj, species):
    """The objective with no own sight for enemies of these species: titans with a behavior graph have its radiuses."""
    for a in spawns(obj):
        if a.get("species") in species:
            a.pop("sight", None)
    return obj


def never_finishes(obj, enemy_groups, groups=None):
    """Why this objective can never finish, or None. enemy_groups: the groups that enemies of the level are in (this
    objective's own spawns are looked up here); groups: the project's object groups (ledits["groups"])."""
    comp = obj.get("complete") or {}
    if comp.get("type") == "defeat":
        group = comp.get("group") or ""
        if group not in enemy_groups and not any(a.get("group") == group for a in spawns(obj)):
            return (f"No enemy is in the group {group}, so this battle never finishes. Add enemies to it with + Enemy, "
                    "or delete the battle.")
    elif comp.get("type") == "destroy":
        if not resolve_groups(obj, groups or {})["complete"].get("props"):
            return "No objects are chosen to destroy, so this objective never finishes. Add some, or delete it."
    return None


def resolve_groups(obj, groups):
    """Expand object groups (project ledits["groups"] = {name: {"props": [actor names]}}) used by an objective:
    a destroy condition on a group and object messages sent to a group become per-object entries."""
    import copy
    o = copy.deepcopy(obj)
    comp = o.get("complete") or {}
    if comp.get("type") == "destroy" and comp.get("group"):
        members = (groups.get(comp["group"]) or {}).get("props", [])
        comp["props"] = list(dict.fromkeys(list(comp.get("props") or []) + members))

    def expand(acts):
        out = []
        for a in acts:
            if a.get("type") == "prop_message" and a.get("group"):
                out += [dict(a, prop=m, group=None) for m in (groups.get(a["group"]) or {}).get("props", [])]
            else:
                out.append(a)
        return out
    for k in ("on_start", "on_finish"):
        o[k] = expand(o.get(k, []))
    if o.get("during"):
        o["during"]["actions"] = expand(o["during"].get("actions", []))
    return o


def compile_objective(obj, level, native_species=()):
    """-> ([(objective name, steps)], warnings). The main objective comes first."""
    warnings = []
    name = obj["name"]
    active = f"{name}_Active"
    during = obj.get("during") or {}
    d_acts = during.get("actions") or []
    d_spawns = [a for a in d_acts if a.get("type") == "spawn"]
    s_spawns = [a for a in obj.get("on_start", []) if a.get("type") == "spawn"]
    counter = [0]
    out = []

    main = _start_steps(dict(obj.get("start") or {"type": "level"}, objective_name=name))
    # Preload every species after the trigger, the way the game's own levels do. Preloading while the
    # level-intro cinematic plays crashes the game (verified in L1_E1), so level-start objectives should
    # start after the intro objective instead.
    for sp in sorted({a["species"] for a in spawns(obj)}):
        main.append(("DO_PreSpawnActor", [sp]))
    main.append(("DO_SetNamedFlag", [active, True]))
    main += _action_steps(obj, obj.get("on_start", []), level, counter, warnings)

    helpers = []
    comp = obj.get("complete") or {"type": "none"}
    ct = comp.get("type", "none")
    if ct == "defeat":
        group = comp.get("group") or ""
        x = int(comp.get("count") or 0)
        infinite = any(a["group"] == group for a in d_spawns)
        if not infinite:
            total = sum(1 for a in s_spawns if a["group"] == group)
            if total == 0:
                warnings.append(f"{name}: none of its enemies is in group {group!r}; if nothing else in the level is, it "
                                "never finishes")
            remaining = 0 if x <= 0 else max(0, total - x)
            main.append(("WAIT_NumActorsInGroup", [group, float(remaining)]))
        else:
            if x <= 0:
                warnings.append(f"{name}: group {group!r} respawns forever, so 'all' can never happen; using 10")
                x = 10
            species = sorted({a["species"] for a in d_spawns + s_spawns if a["group"] == group})
            if len(species) == 1:
                main.append(("WAIT_StatIntDelta", [G("EStatClass_Current"), G(stat_for(species[0])), float(x),
                                                   G("ECompareType_GREATER_THAN_EQUALS")]))
            else:
                # one counter helper per species adds each kill to the shared counter
                for sp in species:
                    helpers.append((f"{name}__Count{sp.split(':')[-1]}", [
                        ("WAIT_CheckNamedFlag", [active, True]),
                        ("WAIT_StatIntDelta", [G("EStatClass_Current"), G(stat_for(sp)), 1.0,
                                               G("ECompareType_GREATER_THAN_EQUALS")]),
                        ("DO_StatSetIntDelta", [G("EStatClass_Current"), G(COUNTER_STAT), 1.0]),
                        ("DO_RestartCurrentObjective", []), ("Done", [])]))
                main.append(("WAIT_StatIntDelta", [G("EStatClass_Current"), G(COUNTER_STAT), float(x),
                                                   G("ECompareType_GREATER_THAN_EQUALS")]))
    elif ct == "destroy":
        props = [p for p in comp.get("props") or [] if p]
        state = comp.get("state") or "broken"
        x = int(comp.get("count") or 0)
        if not props:
            warnings.append(f"{name}: no objects chosen to destroy")
        elif x <= 0 or x >= len(props):
            for p in props:                         # states persist, so waiting in order = all broken
                main.append(("WAIT_StatePropInState", [p, state]))
        else:
            for i, p in enumerate(props):
                helpers.append((f"{name}__Count{i}", [
                    ("WAIT_CheckNamedFlag", [active, True]),
                    ("WAIT_StatePropInState", [p, state]),
                    ("DO_StatSetIntDelta", [G("EStatClass_Current"), G(COUNTER_STAT), 1.0]),
                    ("Done", [])]))
            main.append(("WAIT_StatIntDelta", [G("EStatClass_Current"), G(COUNTER_STAT), float(x),
                                               G("ECompareType_GREATER_THAN_EQUALS")]))
    elif ct == "time":
        main.append(("WAIT_Time", [max(0.1, float(comp.get("seconds", 10)))]))

    main.append(("DO_SetNamedFlag", [active, False]))
    if obj.get("clear_on_finish", True):
        for g in sorted({a["group"] for a in d_spawns}):
            main.append(("DO_ClearSpawnGroup", [g]))
    main += _action_steps(obj, obj.get("on_finish", []), level, counter, warnings)
    if obj.get("repeat"):
        main.append(("DO_RestartCurrentObjective", []))
    main.append(("Done", []))
    out.append((name, main))

    if d_acts:
        steps = [("WAIT_CheckNamedFlag", [active, True])]
        steps += _action_steps(obj, d_acts, level, counter, warnings)
        if during.get("repeat", "cleared") == "seconds" or not d_spawns:
            steps.append(("WAIT_Time", [max(1.0, float(during.get("seconds", 10)))]))
        else:
            for g in sorted({a["group"] for a in d_spawns}):
                steps.append(("WAIT_NumActorsInGroup", [g, 0.0]))
            steps.append(("WAIT_Time", [max(0.5, float(during.get("seconds", 2)))]))
        steps += [("DO_RestartCurrentObjective", []), ("Done", [])]
        out.append((f"{name}__During", steps))
    out += helpers
    return out, warnings
