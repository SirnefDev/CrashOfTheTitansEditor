"""GLB to Pure3D. A new Strong subtype owns its geometry, animation tracks and attack volumes."""
import base64
import copy
import hashlib
import re
import struct
import numpy as np
from . import actiontracks, aoe, beams, behavior, bfig, blocking, fighttree, geom, groundradius, groundtrail, p3d, rig, roll, species, tattoo, titans, titansfx, titansize, fx, passive, titanparts, titanvoice

P = p3d.pack_pstr
S = struct.pack
BASE = "Characters:Spike"
STATUSES = ("Stun","Freeze","Poison","Stumble","Knockover","Launch")
# One hit reaction per hit (the game reads one attack name and strength);
# the first selected one wins. Poison combines with any of them.
REACTIONS = ("Freeze","Stun","Launch","Knockover","Stumble")
KNOCKOVER,STUMBLE = 76,40
# Uka Uka's primary: FlyAwayFromAttackingActor(30), straight away, 45 degrees up.
LAUNCH = dict(power=30.,angle=0.,up=45.)
SPECIAL_MODES = ("Hitbox","Ground Trail","Ground Radius","Growing AoE","Flamethrower","Beam","Roll")
# Modes run by a native floor record (their effects can get private textures / tint).
FLOOR_MODES = ("Ground Trail","Ground Radius")
BEAM_FX = "cha_fx_ninaspiderbot_laser_beam"
TRAIL_FX = {"Ratcicle · Ice spikes":"cha_fx_ratsicle_special_segment_middle",
            "Magmadon · Fire craters":"cha_fx_shurtle_special_segment_1_start",
            "Spike · Ground spikes":"cha_fx_spike_special_segment_1"}
REQUIRED = "Motion_Root Balance_Root Character_Root Pelvis Spine_1 Head Shoulder_L Shoulder_R Elbow_L Elbow_R Wrist_L Wrist_R Hip_L Hip_R Ankle_L Ankle_R Middle_Base_L Middle_Base_R".split()
DEFAULTS = {"Idle":"PTRN_tiny_idle", "Walk":"Walk", "Run":"Run", "Fall":"Fall",
            "Land":"Land", "Block":"Guard", "Jack":"Jack", "Jack roar":"JackRoar", "Turn around":"Turn", "Head bounce":"HeadBounce",
            "Heavy":"Heavy", "Special":"Roar",
            "Light hit":"LightHit", "Heavy hit":"HeavyHit", "Knockback / death":"Knockback",
            "Stunned":"Dazed", "Stun recovery":"StunRecover", "Knockback recovery":"GetUp"}
AI = {"Run and attack":"Spike", "Stay and attack":"Parafox", "Patrol":"Scorporilla", "Boss":"UkaUkaBoss"}
# Voices: titanvoice (the game's dialogue system). Old configs had per-node
# "voices"/"sounds" slots the runtime mixed in; upgrade() migrates them.


def upgrade(cfg,model):
    titansize.defaults(cfg)
    titanparts.defaults(cfg)
    for part in (cfg["rider"],cfg["mask"]):
        titanparts.upgrade_space(part,model)
    if "special_events" not in cfg:
        old = cfg.pop("special_move",{})
        cfg["special_events"] = [special_key(cfg,old.get("mode","Hitbox"),old)]
    cfg.setdefault("timeline_frames",{})
    # Older projects got the roar reaction from the Special animation. Migrate
    # once, so clearing the checkbox or reassigning the volume stays effective.
    for i,box in enumerate(cfg.get("boxes",[])):
        box.setdefault("statuses",["Stun"] if i==cfg["hits"].get("Special") else [])
    for action in actiontracks.actions(cfg):
        for e in actiontracks.attacks(cfg,action):
            if e["mode"]=="Hitbox" and "hit" in e:
                e["volume"] = copy.deepcopy(cfg["boxes"][e.pop("hit")])
            if e["mode"] in ("Ground Trail","Beam") and "hit" in e:
                # Legacy emitters used root-relative geometry regardless of
                # the borrowed hitbox's bone and local offset.
                box = cfg["boxes"][e.pop("hit")]
                height = min(.6,box["radius"]*.5) if e["mode"]=="Ground Trail" else 0.
                e["volume"] = dict(joint="Motion_Root",radius=box["radius"],damage=box["damage"],
                                   statuses=list(box["statuses"]),center=[0.,height,0.])
                if (e["mode"]=="Ground Trail" and e["follow"] and not any(e["center"]+e["rotation"]) and
                        groundtrail.style(e)=="Ice"):
                    # The old single-key special played Ratcicle's own freezing trail.
                    e["volume"]["statuses"] = ["Freeze"]
            if e["mode"]=="Ground Trail":
                groundtrail.upgrade(e)
            if e["mode"]=="Ground Radius":
                groundradius.upgrade(e)
    actions = cfg["actions"]
    old = actions.pop("Jump",None)
    if ("PTRN_tiny_idle" in model.clips and len(model.names)==32 and
            not {"Fall","Turn","HeadBounce"}.issubset(model.clips)):
        # Older Tiny examples keep all user edits. Only supply missing clips on the original rig.
        from . import tiny
        if [model.names[i] for i in (2,12,15,19,23,29)]==["Character_Root","Spine_1","Head","Jaw","Wrist_L","Wrist_R"]:
            for name,tracks in tiny.animate(copy.deepcopy(model)).clips.items():
                model.clips.setdefault(name,tracks)
            titansize.store(cfg,model)
            if cfg["tutorial"]["title"]=="TinyTitan":
                cfg["tutorial"]["title"] = "Tiny Tiger"
    for action,name in DEFAULTS.items():
        fallback = (old if action=="Fall" and old else
                    actions.get("Jack",actions["Idle"]) if action=="Jack roar" else actions["Idle"])
        actions.setdefault(action,name if name in model.clips else fallback)
    if "voice_lines" not in cfg:
        if "voices" not in cfg and "PTRN_tiny_idle" in model.clips:
            cfg["voice_lines"] = {**{n:[] for n,_l,_e in titanvoice.LINES},
                                  **{k:list(v) for k,v in titanvoice.TINY_LINES.items()}}
        else:
            cfg["voice_lines"] = titanvoice.lines(cfg)
    for old in ("voices","sounds","native_sounds"):
        cfg.pop(old,None)
    cfg.setdefault("effects",{})
    cfg.setdefault("ai","Run and attack")
    if "behavior" not in cfg:
        # Titans made before behavior graphs keep the game AI they had until their graph is turned on.
        start = cfg["ai"] if cfg["ai"] in behavior.STARTERS else "Run and attack"
        cfg.update(behavior=behavior.starter(start),behavior_on=False)
    else:
        cfg["behavior"] = behavior.clean(cfg["behavior"])
        cfg.setdefault("behavior_on",True)
    blocking.defaults(cfg)
    cfg.setdefault("slow_mo_jack",True)
    cfg.setdefault("unkillable",False)
    cfg.setdefault("guard_attack",False)
    cfg.setdefault("guard_walk",False)
    cfg.setdefault("guard_aim",False)
    cfg.setdefault("guard_walk_speed",GUARD_WALK_SPEED)
    if "guard_walk_clip" not in cfg or cfg["guard_walk_clip"] not in model.clips:
        cfg["guard_walk_clip"] = actiontracks.guard_walk_clip(model) or cfg["actions"]["Walk"]
    cfg["tutorial"].setdefault("special","Thunder Roar")


# Battler's walking block (JackedBattlerBlock 324): SetMaxSpeedForward( 6.0 ), walk clip at full rate at 6.0.
GUARD_WALK_SPEED = 6.
_BATTLER_MASK = "cha_fx_battler_perma_mask"


def _guard_walk(section,config,key,model,crash,seated,anims):
    """Guard walk (species.GUARD_WALK): the copied Battler walking block 325 / its rider 326. The idle and walk
    motions of the StrongJackedLoco blend become the titan's Block clip and its guard walk clip (and Crash's seated
    copies); the walk's reference speed and the max speed become the guard walk speed. Battler's mask event goes:
    a custom titan's mask is put on at the jack."""
    speed = float(config.get("guard_walk_speed",GUARD_WALK_SPEED))
    motions = {b"block_idle":config["actions"]["Block"],b"walk":config["guard_walk_clip"]}
    # Groups are read before any edit: a match on a bytearray reads the buffer as it is now.
    found = [(m.start(),m.end(),m.group().decode(),bool(m.group(1)),bytes(m.group(2)))
             for m in re.finditer(rb"PTRN_(crash_jack_)?battler_(block_idle|walk)\b",section)]
    for start,end,old,rider_clip,motion in found:
        clip = motions[motion]
        frames = max(2,round(model.duration(clip)*30)+1)
        name = "PTRN_"+hashlib.sha256(f"{key}/{old}/{clip}/guardwalk".encode()).hexdigest()[:len(old)-5]
        section[start:end] = name.encode()
        if rider_clip:
            if name not in seated:
                rider,pose = titanparts.seated_tracks(config["rider"],crash,model,clip,frames,None)
                seated[name] = _animation(rider,pose,name,frames)
        else:
            anims[name] = clip,frames,None,None
        if motion==b"walk":
            # [d6893967][u32 n][name][f32 speed at which the clip plays at its own rate]...
            size = struct.unpack_from(">I",section,start-4)[0]
            struct.pack_into(">f",section,start+size+(-size)%4,speed)
    text = f"SetMaxSpeedForward({speed:5.2f})".encode()
    for old in re.findall(rb"SetMaxSpeedForward\( [\d.]+ \)",bytes(section)):
        if len(text)>len(old):
            raise ValueError("Guard walk speed must be below 100.")
        at = section.find(old)
        section[at:at+len(old)] = text.ljust(len(old))
    at = section.find(_string(_BATTLER_MASK))
    if at>=0:
        pos = at-12
        assert section[pos:pos+4]==S(">I",0x2b4155fa)
        def after(p):
            size = struct.unpack_from(">I",section,p)[0]
            return p+4+size+(-size)%4
        stop = after(after(after(pos+12)+4)+36)+12
        del section[pos:stop]
        struct.pack_into(">If",section,4,len(section)-8,struct.unpack_from(">f",section,8)[0]-1)
    return section


def tutorial(info):
    line = info["text"].replace("[West]","\xb3").replace("[North]","\xb4")
    fields = [info["title"],line,info["name"],"\xb1",info.get("special","Thunder Roar")]
    encoded = [s.upper().encode("utf-16-be") for s in fields]
    if any(len(s)>254 for s in encoded):
        raise ValueError("Keep each tutorial field under 128 characters.")
    return b"".join(s.ljust(256,b"\0") for s in encoded)


def create(name, data, *, tiny_preset=False):
    model = rig.load(data)
    validate(model)
    first = next(iter(model.clips))
    def clip(s):
        # A prefixed clip (JackRoar) must never shadow the exact action (Roar).
        key = s.casefold()
        exact = next((c for c in model.clips if c.casefold()==key),None)
        return exact or next((c for c in model.clips if c.casefold().endswith(key)),first)
    boxes = [dict(name=n, joint=j, center=c, radius=r, damage=d)
             for n,j,c,r,d in [("Right paw","Wrist_R",[-.35,0,0],.72,7),("Left paw","Wrist_L",[.35,0,0],.72,8),
                               ("Finisher","Wrist_R",[-.35,0,0],1.,12),("Heavy","Spine_1",[0,0,0],1.7,16),
                               ("Roar","Motion_Root",[0,1.3,-1],5.,1)]]
    titan = dict(name="Characters:"+name, source=BASE, stats={}, textures={}, custom_rig=dict(
        glb=base64.b64encode(data).decode(), actions={k:clip(v) for k,v in DEFAULTS.items()
                                                      if k!="Jack roar" or any(c.lower().endswith("jackroar") for c in model.clips)},
        boxes=boxes, hits={"Heavy":3,"Special":4},
        combo=[dict(button="West",clip=clip(n),hit=i) for i,n in enumerate(("Swipe_R","Swipe_L","Swipe_Finish"))],
        tutorial=dict(title="Tiny Tiger" if "PTRN_tiny_idle" in model.clips else name,
                      name="Triple swipe", special="Thunder Roar", text="[West],[West],[West]")))
    cfg = titan["custom_rig"]
    titansize.defaults(cfg,fit=True)
    upgrade(cfg,model)
    cfg["behavior_on"] = True
    if tiny_preset:
        from . import tiny
        cfg["stride_samples"] = tiny.travel_samples()
        cfg["tutorial"]["name"] = "Slash and Shove"
        for i,step in enumerate(cfg["combo"],1):
            step["clip"] = tiny.ATTACK_TIMING[f"Swipe {i}"][0]
            if step["clip"] in cfg["stride_samples"]:
                step["forward"] = cfg["stride_samples"][step["clip"]][-1]
        for box,joint in zip(boxes,("Wrist_L","Wrist_R","Wrist_R","Wrist_R")):
            # Centre the contact on the hand. The shove covers both palms.
            box.update(joint=joint,center=[0.,0.,0.])
        boxes[0]["name"],boxes[1]["name"] = "Left paw","Right paw"
        boxes[2].update(name="Shove",radius=1.15)
        boxes[3].update(name="Charged punch",radius=.95)
        for action,(_,length,_,_) in tiny.ATTACK_TIMING.items():
            cfg["timeline_frames"][action] = length
        actiontracks.migrate(cfg)
        for action,(_,_,contact,active) in tiny.ATTACK_TIMING.items():
            actiontracks.attacks(cfg,action)[0].update(frame=contact,active=active)
    return titan


def validate(model):
    missing = [n for n in REQUIRED if n not in model.names]
    if missing:
        raise ValueError("The Strong rig requires these missing bones: "+", ".join(missing))
    if model.names[0]!="Motion_Root" or model.parents.count(-1)!=1:
        raise ValueError("Use one root named Motion_Root.")
    if not all(re.fullmatch(r"[a-zA-Z0-9_ .-]{1,60}",n) for n in model.names):
        raise ValueError("Use short ASCII bone names.")
    if len(model.positions)>65535 or len(np.unique(model.joints[model.weights>.0001]))>32:
        raise ValueError("Use at most 65535 vertices and 32 weighted bones.")
    if not model.image.startswith(b"\x89PNG"):
        raise ValueError("Embed the base colour as a PNG in the GLB.")


def identifier(t):
    return "Cott_"+hashlib.sha256(t["name"].encode()).hexdigest()[:10]


def launcher_ammo(cfg):
    """What the titan's launcher loads: its shots, or (lock-on with no Projectile keys) Parafox's, so the
    launcher and its targeting exist."""
    return shots(cfg) or (["Weapons:Projectile:ParafoxProjectile"] if lock_key(cfg) else [])


def shots(cfg):
    if "attack_events" in cfg:
        return list(dict.fromkeys(e["projectile"] for action in actiontracks.actions(cfg)
            for e in actiontracks.attacks(cfg,action) if e["mode"]=="Projectile" and e.get("projectile")))
    return list(dict.fromkeys(s["projectile"] for s in cfg["combo"] if s.get("projectile")))


AIM_FIELDS = ("cross_hair_texture_entity","lockon_target_texture_entity","soft_lock_texture_entity",
              "target_texture_entity","targeting_type_enumvalue","use_reticule_soft_lock_state",
              "reticule_control_speed_number","target_select_delay_number")


def launcher(t,gd,fields):
    # Battler has the Strong fight bank plus a native projectile launcher.
    # Preserve the ordinary base's other defaults (physics, drops, health).
    base = gd.species(t["source"])["behaviours"]
    defaults = {}
    for path,field in fields.items():
        value = base.get(field["behaviour"],{}).get(field["field"])
        if value is not None and value!=field["value"]:
            defaults[path] = value
    prefix = "m_ProjectileLauncherBehaviour."
    lock = lock_key(t["custom_rig"])
    if lock:
        defaults[prefix+"max_targets_number"] = float(lock_units(lock))
    if guard_aim(t["custom_rig"]) or lock:
        # Battler's launcher has no reticle and no world targeting: aim like Eelectric. Not Parafox: its WORLD
        # targeting makes one FireProjectile fire the whole pool (num_projectiles: Parafox's special burst), reusing
        # pooled shots of other projectiles (seen: 2 Eelectric + 3 tornado shots per guard attack).
        # Eelectric's type fires one shot - but at every lock while targeting is on, so lock-on turns it off first.
        eel = gd.species("Characters:Eelectric")["behaviours"]["m_ProjectileLauncherBehaviour"]
        for name in AIM_FIELDS:
            if prefix+name in fields:
                defaults[prefix+name] = eel[name]
    defaults.update({
        prefix+"projectile_gameobject":".:_Templates:Weapons:Projectile:"+identifier(t),
        prefix+"projectile_can_track_ground_state":False,
        prefix+"projectile_stop_on_deal_damage_state":True,
        # This is the live projectile pool, not the number fired by one event: room for every kind of projectile
        # the titan fires (the runtime reuses only those of the kind being fired).
        prefix+"num_projectiles_number":float(sum(live_shots(t["custom_rig"],n)
                                                  for n in shots(t["custom_rig"])) or POOL),
        # A held shot (Shot delay) must still be alive when it flies.
        prefix+"num_seconds_projectile_is_active_number":5.+max(
            [shot_settings(e)["delay"] for e in shot_events(t["custom_rig"])],default=0.),
    })
    return defaults


# Projectile keys' own launch settings (docs/RESEARCH.md §39, §48). Launcher: the game's own projectile types,
# set on the titan's launcher before each shot (runtime cott/projectiles.cpp): Straight = LINEAR (Parafox,
# Eelectric, Battler), Lob = LOB (Stinky: the game throws it on an arc that lands on the target). Follow ground =
# the launcher's projectile_can_track_ground (Battler's shots slide along the floor; off by default: the custom
# launcher always had it off, measured in game). lob_arc 0 = the game's own arc (0.5).
SHOT_DEFAULTS = dict(launch_custom=False,center=[0.,1.6,-1.2],rotation=[0.,0.,0.],auto_aim=True,
                     launcher="Straight",lob_arc=0.,follow_ground=False,speed=0.,delay=0.,
                     bouncy=None,no_slide=None,falls=None,statuses=[],
                     strength=0)
# The shot's own physics, overriding its projectile's (None = the projectile's own): is_bouncy, dont_slide_downhill,
# gravity_enabled, set on each fired shot through the game's template setters (runtime codes 5 / 6 / 7, §49).
SHOT_PHYSICS = {"bouncy":"pb","no_slide":"pn","falls":"pg"}
# Live projectiles a titan has of each kind, at least (the game's number for its ranged titans) and at most.
POOL = 5
MAX_POOL = 100
# How far / wide (degrees) an auto-aimed shot looks for an enemy (Uka Uka's heavy: AcquireTarget(35,75)).
AUTO_AIM = (35,75)
# Units / second a shot moves to and fro while it waits for its delay.
HOLD_SPEED = .5
PHYSICS_FIELDS = {"bouncy":"is_bouncy_state","no_slide":"dont_slide_downhill_state","falls":"gravity_enabled_state"}
LAUNCHERS = {"Straight":1,"Lob":0}      # EProjectileType values (LOB 0, LINEAR 1, DROP 2)
# Units / second of the game's own launch when a key leaves Speed at "Game default" after
# another key changed the launcher's speed (measured in game, RESEARCH §39).
GAME_SPEED = 16.
# The launcher's own lob arc (SetProjectileLaunchLobArc), put back when a key leaves Lob arc at "Game default"
# after another key changed it.
GAME_ARC = .5
# Launcher fields a custom projectile carries (set before each of its shots): stop when it deals damage,
# seconds it stays alive. Defaults: the custom launcher's (stop, 5 s).
SHOT_AMMO_DEFAULTS = dict(stop_on_damage=True,lifetime=5.)
_OLD_SHOT = ("gravity","gravity_strength","drag","arc")


def shot_settings(e):
    c = {k:copy.deepcopy(e.get(k,v)) for k,v in SHOT_DEFAULTS.items()}
    if "launcher" not in e and e.get("gravity"):
        c["launcher"] = "Lob"           # the editor's old per-key gravity became the game's lob
    return c


def migrate_shot(e):
    """Drop the old per-key gravity / drag / arc (the game's Lob launcher replaced them)."""
    if e.get("mode")=="Projectile" and any(k in e for k in _OLD_SHOT):
        e.setdefault("launcher","Lob" if e.get("gravity") else "Straight")
        for k in _OLD_SHOT:
            e.pop(k,None)


def ammo_settings(record):
    """Stop on damage / lifetime of a projectile (its project record, or None for a game projectile)."""
    out = dict(SHOT_AMMO_DEFAULTS)
    out.update({k:v for k,v in ((record or {}).get("launcher") or {}).items() if k in out})
    return out


def own_physics(gd,name,record=None):
    """A projectile's own values of the settings a key can override (record: its project record, if it is custom)."""
    base = ((gd.species((record or {}).get("source") or name) or {}).get("behaviours") or {}).get("m_PhysicsBehaviour") or {}
    stats = (record or {}).get("stats") or {}
    return {k:bool(stats.get("m_PhysicsBehaviour."+field,base.get(field))) for k,field in PHYSICS_FIELDS.items()}


def shot_direction(e):
    """The arrow: the key's Rotation turns the titan's forward (-Z)."""
    m = titanparts.matrix(dict(center=[0.,0.,0.],rotation=shot_settings(e)["rotation"]))
    d = m[:3,:3] @ [0.,0.,-1.]
    return (d/max(1e-9,np.linalg.norm(d))).tolist()


def driven(e):
    """Whether the key needs the editor's projectile steering (anything but the game's plain shot)."""
    c = shot_settings(e)
    if c["launcher"]=="Lob":
        return c["launch_custom"]       # a lob is the game's own arc; only a launch point moves it
    return c["launch_custom"] or not c["auto_aim"] or c["delay"]>0


def shot_events(cfg):
    """Projectile keys of the attack timelines, in a fixed order (their Fire numbers follow shots())."""
    if "attack_events" not in cfg:
        return []
    return [e for action in actiontracks.actions(cfg) for e in actiontracks.attacks(cfg,action)
            if e["mode"]=="Projectile" and e.get("projectile")]


def live_shots(cfg,name):
    """How many of this projectile the titan needs at once. The game takes the oldest one back for a shot that finds none
    left, even while it waits for its Shot delay or flies: so room for two rounds of the attack (the whole combo, or
    one other attack) that fires the most of them."""
    most = 0
    if "attack_events" in cfg:
        rounds = {}
        for action in actiontracks.actions(cfg):
            attack = "combo" if action.startswith("Swipe ") else action
            for e in actiontracks.attacks(cfg,action):
                if e["mode"]=="Projectile" and e.get("projectile")==name:
                    rounds[attack] = rounds.get(attack,0)+(lock_units(e) if e.get("lock_on") else 1)
        most = max(rounds.values(),default=0)
    else:
        most = sum(s.get("projectile")==name for s in cfg["combo"])
    return min(MAX_POOL,max(POOL,2*most))


def aimed_shot(cfg,e):
    """A Projectile key on the Guard timeline of a titan with Guard aim: it flies at the aiming reticle."""
    return guard_aim(cfg) and any(x is e for x in actiontracks.attacks(cfg,actiontracks.GUARD))


# What a shot hits with when nothing is chosen (Battler's special). A key's own strength (0 = automatic) decides what
# blocks the shot (blocking.py); how its victim reacts stays with the Knockback.
SHOT_STRENGTH = 20
MAX_SHOT_STRENGTH = 999


def shot_strength(e):
    """What blocks a Projectile key's shot: a block of this strength or more."""
    if e.get("strength"):
        return int(e["strength"])
    reaction = next((s for s in REACTIONS if s in e.get("statuses",())),None)
    return {"Launch":KNOCKOVER,"Knockover":KNOCKOVER,"Stumble":STUMBLE}.get(reaction,SHOT_STRENGTH)


def shot_hit(e):
    """What a Projectile key's On hit and Knockback add to its Fire entry, the same as a hitbox's (_volume_attack):
    hs = strength, hb = block breaker, hr = the reaction's strength if hs isn't it (1 to 3: SHOT_STRENGTH, STUMBLE,
    KNOCKOVER), hn = attack name (1 freeze, 2 stun, 3 launch), hp = poison, hl = the launch's
    power / direction / up angle."""
    statuses = set(e.get("statuses",()))
    if statuses.difference(STATUSES):
        raise ValueError("Unknown On hit or Knockback setting on a Projectile key")
    reaction = next((s for s in REACTIONS if s in statuses),None)
    out = []
    strength = {"Launch":KNOCKOVER,"Knockover":KNOCKOVER,"Stumble":STUMBLE}.get(reaction)
    own = int(e.get("strength") or 0)
    if not 0<=own<=MAX_SHOT_STRENGTH:
        raise ValueError(f"A Projectile key's Strength goes from 1 to {MAX_SHOT_STRENGTH}")
    if own and own!=(strength or SHOT_STRENGTH):
        out += [f"hs={own}",f"hb={own}",f"hr={(SHOT_STRENGTH,STUMBLE,KNOCKOVER).index(strength or SHOT_STRENGTH)+1}"]
    elif strength:
        out += [f"hs={strength}",f"hb={strength}"]
    if reaction in ("Freeze","Stun","Launch"):
        out.append(f"hn={('Freeze','Stun','Launch').index(reaction)+1}")
    if reaction=="Launch":
        launch = {**LAUNCH,**e.get("launch",{})}
        out.append(f"hl={{{launch['power']:g},{launch['angle']:g},{launch['up']:g}}}")
    if "Poison" in statuses:
        out.append("hp=1")
    return out


def _lua_shot(cfg,e,ammo=None,own=None):
    """One Fire entry: a = projectile, n = how many of it may be live, lt / tg / st / lf = launcher type, follow ground, stop on damage,
    lifetime (tenths) set before the shot, la = lob arc, sp = speed; dir / lp / aim / dl steer it (Straight);
    aim = at the enemy (never with the guard's reticle);
    lob = the game's arc with only a launch point; ga = guard aimed (the game's aimed shot, moved to lp).
    own: the projectile's own physics, for settings the key leaves alone (shot_script)."""
    c = shot_settings(e)
    c.update({k:v for k,v in (own or {}).items() if c[k] is None})
    a = ammo_settings((ammo or {}).get(e["projectile"]))
    fields = [f"a={shots(cfg).index(e['projectile'])+1}",f"n={live_shots(cfg,e['projectile'])}",f"lt={LAUNCHERS[c['launcher']]}",
              f"tg={int(bool(c['follow_ground']))}",f"st={int(bool(a['stop_on_damage']))}",
              f"lf={max(1,min(999,round((a['lifetime']+c['delay'])*10)))}"]
    fields += shot_hit(e)
    lob = c["launcher"]=="Lob"
    if (c["auto_aim"] or lob) and not aimed_shot(cfg,e):
        fields.append("aim=true")
    fields += [f"{code}={int(bool(c[k]))}" for k,code in SHOT_PHYSICS.items() if c[k] is not None]
    if lob and c["lob_arc"]>0:
        fields.append(f"la={c['lob_arc']:.4g}")
    if c["speed"]>0 and not lob:
        fields.append(f"sp={c['speed']:.4g}")
    lp = "lp={%s}" % ",".join(f"{v:.5g}" for v in c["center"])
    if aimed_shot(cfg,e) or lob:
        # The game's FireProjectile: aimed at the reticle (guard aim, FireInDirection ignores it) or at the
        # target; a lob is thrown on the game's arc. A launch point moves the shot there: a lob keeps its arc,
        # a straight aimed shot flies on parallel to the aimed line.
        if c["launch_custom"]:
            fields += ["ga=true" if not lob else "lob=true",lp]
        return "{"+",".join(fields)+"}"
    if driven(e):
        d = shot_direction(e)
        fields.append("dir={%s}" % ",".join(f"{v:.5g}" for v in d))
        if c["launch_custom"]:
            fields.append(lp)
        if c["delay"]>0:
            fields.append(f"dl={c['delay']:.4g}")
    return "{"+",".join(fields)+"}"


# Shared by every custom titan that shoots. CottShoot fires; CottShotStart steers the shot every script
# tick through the runtime's velocity command (cott/projectiles.cpp: Teleport(tovector(1e30,code,v))).
# The projectile's template function (shot_script's wrapper) hands over each NEW projectile, but the launcher
# only makes num_projectiles (5) of them per titan and then fires the oldest again without calling it: so the
# titan's projectiles are remembered (CottShotPools), and a shot that made none is the one that jumped back to
# the titan during the fire call (CottShotReused, docs/RESEARCH.md §39).
# Everything after the native fire call runs inside pcall: a Lua error there crashes the game.
SHOT_HELPERS = titans.NOTES+r"""
CottShotNext = nil
CottShotPool = nil
CottShotMade = false
CottShotPools = CottNotes()
CottShotSpeedSet = false
CottShotArcSet = false
COTT_SHOT_DT = 1 / 30
function CottShotVel(ph, v)
  local x, z = v[1], v[3]
  if x * x + z * z < 1e-8 then x = 1e-4 end
  ph:Teleport(tovector(1e30, 1, x))
  ph:Teleport(tovector(1e30, 2, v[2]))
  ph:Teleport(tovector(1e30, 3, z))
end
function CottValid(t)
  return t ~= nil and not string.find(tostring(t), "NULL")
end
-- The enemy of an auto-aimed shot. A ridden titan has a target only while the game looks for one, and its melee
-- attacks look no further than their reach: so look for the shot, and undo it at once (the titan doesn't turn).
function CottShotTarget(s, c)
  local T = s.m_TargetingBehaviour
  local t = T:GetTarget()
  if not c.aim or CottValid(t) then return t end
  T:AcquireTarget(COTT_AUTO_AIM)
  local found = T:GetTarget()
  T:UnAcquireTarget()
  if CottValid(found) then return found, true end
  return t
end
-- runtime command (cott/projectiles.cpp): code 1 type, 2 follow ground, 3 stop on damage, 4 lifetime (tenths),
-- 5 which of the titan's projectiles, 6 how many of it may be live
function CottLauncher(L, code, v)
  L:SetProjectileLinearLaunchSpeed(-(1000000 + code * 1000 + v))
end
function CottShotAim(c, from, sp)
  local t = c.target
  if not c.aim or t == nil or not t:exists() then return nil end
  local r = t:GetTransformRow(3)
  local dx, dy, dz = r.x - from[1], r.y + 1.0 - from[2], r.z - from[3]
  local n = math.sqrt(dx * dx + dy * dy + dz * dz)
  if n < 1e-3 then return nil end
  return { dx / n * sp, dy / n * sp, dz / n * sp }
end
-- a projectile the game just made (inside the fire call)
function CottShotNew(r1, r2)
  CottShotMade = true
  if r1 == nil or r2 == nil then return end
  local e = { a = r1, ph = r2:GetBehaviourByName("m_PhysicsBehaviour") }
  if CottShotPool ~= nil then table.insert(CottShotPool, e) end
  CottShotStart(e)
end
-- where the titan's projectiles are before a shot (those the game dropped are forgotten)
function CottShotsBefore(s)
  local pool = {}
  for _, e in ipairs(CottShotPools[s] or {}) do
    if e.a:exists() then
      local p = e.a:GetTransformRow(3)
      e.x, e.y, e.z = p.x, p.y, p.z
      table.insert(pool, e)
    end
  end
  CottShotPools[s] = pool
  CottShotPool = pool
end
-- no new projectile: the game fired one of these again, the one that moved
function CottShotReused(pool)
  local best, far = nil, 1e-6
  for _, e in ipairs(pool) do
    if e.a:exists() then
      local p = e.a:GetTransformRow(3)
      local x, y, z = p.x - e.x, p.y - e.y, p.z - e.z
      local d = x * x + y * y + z * z
      if d > far then best, far = e, d end
    end
  end
  if best == nil then return end
  CottShotStart(best)
end
function CottShotStart(e)
  local n = CottShotNext
  CottShotNext = nil
  -- whatever still steers this projectile from its last shot stops
  local st = { t = 0, tries = 0 }
  e.run = st
  if n == nil then return end
  local c, r1, ph = n.c, e.a, e.ph
  local p, a, b, f = n.p, n.r0, n.r1, n.r2
  local function W(v) return { v[1] * a.x + v[2] * b.x + v[3] * f.x, v[1] * a.y + v[2] * b.y + v[3] * f.y,
                               v[1] * a.z + v[2] * b.z + v[3] * f.z } end
  local D = c.dir and W(c.dir) or { f.x, f.y, f.z }
  local P = nil
  if c.lp ~= nil then local o = W(c.lp) P = { p.x + o[1], p.y + o[2], p.z + o[3] } end
  -- where the game launched the shot from (its spawn joint)
  local o = r1:GetTransformRow(3)
  local P0 = { o.x, o.y, o.z }
  -- the key's own physics for this shot (runtime codes 5 bouncy, 6 don't slide downhill, 7 gravity)
  local function physics()
    if c.pb ~= nil then ph:Teleport(tovector(1e30, 5, c.pb)) end
    if c.pn ~= nil then ph:Teleport(tovector(1e30, 6, c.pn)) end
    if c.pg ~= nil then ph:Teleport(tovector(1e30, 7, c.pg)) end
  end
  physics()
  local function step()
    if e.run ~= st or not r1:exists() then return end
    if st.t == 0 then physics() end
    if c.dir == nil and not c.ga and not c.lob then return end
    if c.lob then
      -- the game's lob: moved to the launch point once, keeping its own arc (shifted by the same offset)
      if P ~= nil then
        local q = r1:GetTransformRow(3)
        ph:Teleport(tovector(q.x + P[1] - P0[1], q.y + P[2] - P0[2], q.z + P[3] - P0[3]))
      end
      return
    end
    if c.ga and st.d == nil then
      -- guard aim: the game's aimed line, from the shot's first move
      local q = r1:GetTransformRow(3)
      local mx, my, mz = q.x - P0[1], q.y - P0[2], q.z - P0[3]
      local m = math.sqrt(mx * mx + my * my + mz * mz)
      if m < 1e-4 and st.tries < 3 then st.tries = st.tries + 1 schedule(0, step) return end
      if m >= 1e-4 then D = { mx / m, my / m, mz / m } end
      st.d = D
    end
    local q = r1:GetTransformRow(3)
    if st.t == 0 and P ~= nil then
      ph:Teleport(tovector(P[1], P[2], P[3]))
      q = { x = P[1], y = P[2], z = P[3] }
    end
    local hold = c.dl ~= nil and st.t < c.dl
    st.t = st.t + COTT_SHOT_DT
    if hold then
      -- to and fro, not still: the game puts a projectile that rests for about a second to sleep for good
      st.hold = -(st.hold or COTT_HOLD)
      CottShotVel(ph, { D[1] * st.hold, D[2] * st.hold, D[3] * st.hold })
      schedule(0, step)
      return
    end
    local v = nil
    if not c.ga then v = CottShotAim({ target = n.target, aim = c.aim }, { q.x, q.y, q.z }, n.sp) end
    CottShotVel(ph, v or { D[1] * n.sp, D[2] * n.sp, D[3] * n.sp })
  end
  -- the game sets the launch velocity after this template call: steer from the next tick
  schedule(0, step)
end
-- What a shot does to whoever it hits. The victim is told a strength and an attack name, nothing else of ours: so the
-- launch settings (a number in CottShotThrows), poison and the reaction of a shot with a Strength of its own travel as
-- strength less n/8192, n = 8 * number + 2 * reaction + poison. A hit is compared with whole numbers only, so it stays the
-- same hit. The runtime adds the poison and the reaction (cott/projectiles.cpp).
CottShotThrows = {}
function CottShotMark(c)
  local n = (c.hp or 0) + 2 * (c.hr or 0)
  if c.hl ~= nil then
    local at = nil
    for i, t in ipairs(CottShotThrows) do
      if t.p == c.hl[1] and t.a == c.hl[2] and t.u == c.hl[3] then at = i end
    end
    if at == nil and table.getn(CottShotThrows) < 500 then
      table.insert(CottShotThrows, { p = c.hl[1], a = c.hl[2], u = c.hl[3] })
      at = table.getn(CottShotThrows)
    end
    n = n + 8 * (at or 0)
  end
  c.hs = (c.hs or COTT_SHOT_STRENGTH) - n / 8192
end
-- the launch settings of the shot that hit this victim (CottFly), or nil
function CottShotThrown(s)
  local v = CDamageableBehaviour.GetDamageStrength(s.m_DamageableBehaviour)
  local n = math.floor((math.ceil(v) - v) * 8192 + 0.5)
  return CottShotThrows[math.floor(n / 8)]
end
function CottShoot(s, c, jacked)
  local L = s.m_ProjectileLauncherBehaviour
  if c.lt ~= nil then
    CottLauncher(L, 1, c.lt)
    CottLauncher(L, 2, c.tg)
    CottLauncher(L, 3, c.st)
    CottLauncher(L, 4, c.lf)
    CottLauncher(L, 5, c.a)
    CottLauncher(L, 6, c.n)
  end
  if c.la ~= nil then
    CottShotArcSet = true
    L:SetProjectileLaunchLobArc(c.la)
  elseif CottShotArcSet and c.lt == 0 then
    L:SetProjectileLaunchLobArc(COTT_GAME_ARC)
  end
  local sp = c.sp
  if sp ~= nil then
    CottShotSpeedSet = true
  elseif CottShotSpeedSet then
    sp = COTT_GAME_SPEED
  end
  if sp ~= nil then L:SetProjectileLinearLaunchSpeed(sp) end
  local target, found = CottShotTarget(s, c)
  local a = s.m_Actor
  CottShotMade = false
  CottShotPool = nil
  CottShotNext = nil
  pcall(CottShotsBefore, s)
  if c.dir ~= nil or c.ga or c.lob or c.pb ~= nil or c.pn ~= nil or c.pg ~= nil then
    CottShotNext = { c = c, target = CottValid(target) and target or nil, sp = sp or COTT_GAME_SPEED,
                     p = a:GetTransformRow(3), r0 = a:GetTransformRow(0), r1 = a:GetTransformRow(1),
                     r2 = a:GetTransformRow(2) }
  end
  local name = nil
  if c.hn == 1 then name = "RatcicleSpecialAttack"
  elseif c.hn == 2 then name = jacked == 1 and "JackedBearSpecial" or "GrizzlySpecialAttack"
  elseif c.hn == 3 then name = "UkaLightAttack" end
  if c.dir == nil then
    -- the last one: don't turn to face the shot (a titan that has a target of its own does, as in the game)
    s:FireProjectile(target, a, 0, c.hs, 6, 8, nil, name, c.hb, found)
  else
    s:FireInDirection(c.dir, a, 0, c.hs, 6, 8, name, c.hb or 20)
  end
  if not CottShotMade and CottShotPool ~= nil then pcall(CottShotReused, CottShotPool) end
  CottShotNext = nil
  CottShotPool = nil
end
"""


def shot_helpers():
    return SHOT_HELPERS.replace("COTT_GAME_SPEED",f"{GAME_SPEED:g}").replace("COTT_GAME_ARC",f"{GAME_ARC:g}")\
        .replace("COTT_SHOT_STRENGTH",f"{SHOT_STRENGTH:g}").replace("COTT_HOLD",f"{HOLD_SPEED:g}").replace("COTT_AUTO_AIM","{:g}, {:g}".format(*AUTO_AIM))


def shot_script(t,projectiles=None,gd=None):
    """projectiles: the project's projectile records by name (their stop on damage / lifetime)."""
    import json
    key = identifier(t)
    cfg = t["custom_rig"]
    ammo = shots(cfg)
    names = ",".join(json.dumps(n) for n in ammo)
    # Fire numbers: 1..len(ammo) = the plain shot of that projectile (older combo steps),
    # then one per Projectile key (shot_events), with the key's own settings.
    events = [dict(mode="Projectile",projectile=n) for n in ammo]+shot_events(cfg)
    # The game fires the same few projectiles again and again (SHOT_HELPERS), and what a key changed stays on them:
    # a setting that one key overrides is spelled out for all the others too.
    changed = [k for k in SHOT_PHYSICS if any(shot_settings(e)[k] is not None for e in events)] if gd else []
    own = {n:{k:v for k,v in own_physics(gd,n,(projectiles or {}).get(n)).items() if k in changed}
           for n in ammo} if changed else {}
    table = ",".join(_lua_shot(cfg,e,projectiles,own.get(e["projectile"])) for e in events)
    return f"""
do
  local ammo = {{{names}}}
  local shots = {{{table}}}
  local selected = 1
  for _, c in ipairs(shots) do CottShotMark(c) end
  TemplateActorFunctions["Weapons:Projectile:{key}"] = function(a,b,c,d,e)
    local r = {{TemplateActorFunctions[ammo[selected]](a,b,c,d,e)}}
    pcall(CottShotNew, r[1], r[2])
    return unpack(r)
  end
  function Fire{key}(s,index,jacked)
    local c = shots[index] or shots[1]
    selected = c.a
    CottShoot(s, c, jacked)
  end
end
"""


def behaviour_sight(cfg, spawned=()):
    """A titan with a behavior graph notices Crash, all around, as far as its widest Radius node looks. spawned: the
    radiuses single spawned ones have instead (behavior.spawned)."""
    if not behavior.active(cfg):
        return {}
    each = [cfg,*(behavior.as_spawned(cfg,own) for _a,own in spawned)]
    reach = max(20.,max(map(behavior.reach,each))+5.)
    prefix = "m_NPCAwarenessBehaviour."
    # Once it loses Crash it stops thinking, wherever it is: a titan that returns has to get home first.
    lost = max(300. if behavior.uses(cfg,"return") else 100.,reach+20.,
               max(map(behavior.territory,each))+20.)
    return {prefix+"aggro_max_radius_number":reach,prefix+"aggro_frustum_dist_number":reach,
            prefix+"deaggro_dist_number":lost,prefix+"deaggro_seconds_unattacked_number":-1.}


def stats(t,gd,project=None):
    key = identifier(t)
    cfg = t["custom_rig"]
    ai = AI[cfg.get("ai","Run and attack")]
    behaviour = "m_NPCDecisionMakingBehaviour"
    settings = gd.species("Characters:"+ai)["behaviours"][behaviour]
    return {**{behaviour+"."+k:v for k,v in settings.items() if k.endswith("_number") or k=="decision_tree_text"},
            "m_SoundDialogueBehaviour.sound_name_text":titanvoice.names(key)[2],
            species.SUBTYPE:key, "m_RenderBehaviour.drawable_entity":key,
            "m_IntersectionBehaviour.intersection_volume_text":key,
            "m_PhysicsBehaviour.physical_ellipsoid_text":key,
            **titansize.stats(cfg,settings.get("melee_distance_number")),
            **behaviour_sight(cfg,behavior.spawned(project or {},t)),
            **{f"m_RenderBehaviour.{s}_skin_{n}_texture":"" for s in ("normal","jacked") for n in range(1,5)},
            **({f"m_RenderBehaviour.{s}_skin_1_texture":name for s,name in zip(("normal","jacked"),tattoo.names(key))}
               if tattoo.active(cfg) else {})}


# The game keeps a clip in one block of its slabs of 4 KB pages: at most 16 pages in the medium one, 64 in the small
# large slab (3.6 MB for the whole level). A clip that finds no room crashes the level load (RESEARCH 56).
CLIP_BYTES = 60*1024
# How far a left-out key may move any part of the body, in units (Crash is about 2 tall). The later steps are only for
# clips that would still be too big.
KEY_STEPS = (.001,.002,.004,.008,.016,.03,.05)


def _between(a, b, u, rotation):
    """What the game may show between two keys, with either way of blending rotations."""
    u = u[:,None]
    line = a*(1-u)+b*u
    if not rotation:
        return [line]
    angle = np.arccos(np.clip(a@b,-1,1))
    if angle<1e-4:
        return [rig.unit(line)]
    return [rig.unit(line),(np.sin((1-u)*angle)*a+np.sin(u*angle)*b)/np.sin(angle)]


def _keys(v, rotation):
    """What each frame's key is worth: how far off the clip would be there (radians / units) without it. Keeping the
    keys worth more than a limit keeps every frame within it. The first key always stays."""
    n = len(v)
    size = 2. if rotation else 1.
    worth = np.zeros(n)
    worth[0] = np.inf
    worth[-1] = 2*size*np.linalg.norm(v-v[0],axis=1).max()     # a channel that hardly moves needs only its first key
    keep = {0,n-1}
    if rotation:
        # rotations are stored without w: a sign change between two frames stays as it is
        flips = np.flatnonzero((v[1:]*v[:-1]).sum(1)<=0)
        for f in (flips,flips+1):
            keep.update(f.tolist())
            worth[f] = np.inf
        if len(flips):
            worth[-1] = np.inf
    ends = sorted(keep)
    todo = [(a,b,worth[-1]) for a,b in zip(ends,ends[1:])]
    while todo:
        a,b,most = todo.pop()
        if b-a<2:
            continue
        u = np.arange(1,b-a)/(b-a)
        off = np.max([np.linalg.norm(p-v[a+1:b],axis=1) for p in _between(v[a],v[b],u,rotation)],axis=0)
        m = a+1+int(off.argmax())
        worth[m] = most = min(most,size*off.max())
        if most>1e-5:
            todo += [(a,m,most),(m,b,most)]
    return worth


def _reach(model):
    """Per joint: how far the farthest joint it turns is from it, plus some room for the skin at the end."""
    if not hasattr(model,"rest"):
        return np.full(len(model.names),3.)     # names and tracks only
    world = []
    for m,p in zip(model.rest,model.parents):
        world.append(world[p]@m if p>=0 else m)
    at = np.array([m[:3,3] for m in world])
    out = np.zeros(len(at))
    for j in range(len(at)):
        p = model.parents[j]
        while p>=0:
            out[p] = max(out[p],np.linalg.norm(at[j]-at[p]))
            p = model.parents[p]
    return out+.3


def _animation(model, clip, name, frames, forward=None, span=None):
    tracks = _samples(model,clip,frames,forward,span)
    # Everything as a distance in units: a rotation moves the farthest point it turns by angle x reach.
    for (bone,samples),reach in zip(tracks,_reach(model)):
        for i,(kind,v) in enumerate(samples):
            worth = np.full(len(v),np.inf)
            if len(v)>1 and bone!="Motion_Root":     # the root track moves the titan: never touched
                worth = _keys(v,kind==0x121112)*(reach if kind==0x121112 else 1)
            samples[i] = kind,v,worth
    for units in KEY_STEPS:
        chunk = _clip_chunk(name,frames,tracks,units)
        size = sum(len(c.data) for _,c in chunk.walk())
        if size<=CLIP_BYTES:
            return chunk
    WARNINGS.append(f"The clip {clip} is {size//1024} KB over {frames} frames; the game may not find room for it "
                    "and crash while loading. Shorten its timeline.")
    return chunk


def _samples(model, clip, frames, forward, span):
    # Match the bank's event clock, resampling each local channel at 30 Hz.
    out = []
    duration = model.duration(clip)
    free,forward = forward==roll.FREE,None if forward==roll.FREE else forward
    for i, bone in enumerate(model.names):
        channels = []
        out.append((bone,channels))
        if free and bone=="Motion_Root":
            continue        # any root track takes the movement over from the rolling controller
        for path, kind in (("rotation",0x121112),("translation",0x121104)):
            track = model.clips[clip].get((i,path))
            if bone=="Motion_Root" and path=="translation" and forward is not None:
                # The game's locomotion track moves along local -Z. Finish
                # the lunge before the next light attack transition.
                u = np.clip(np.arange(frames)/16.,0,1)
                delta = np.zeros((frames,3))
                if isinstance(forward,tuple):
                    delta[:,2] = -np.interp(np.linspace(0,len(forward)-1,frames),
                                           np.arange(len(forward)),forward)
                elif isinstance(forward,list):
                    # The ground controller blends this track only while moving.
                    walking = np.zeros(frames)
                    for start,end in forward:
                        walking[int(start)+1:int(end)+1] = 1
                    delta[:,2] = -4.*np.cumsum(walking)/30.
                else:
                    delta[:,2] = -forward*u*u*(3-2*u)
                track = (np.linspace(0,duration,frames),delta)
            if track is None:
                continue
            n = frames if len(track[0])>1 else 1
            samples = np.linspace(0,duration,n)
            if span and n>1 and not (bone=="Motion_Root" and path=="translation" and forward is not None):
                samples = titanparts.span_frames(span)*duration/(span[2]-1)
            v = np.array([rig.sample(track,t) for t in samples])
            if path=="rotation":
                v = rig.unit(v)
                v[v[:,3]<0] *= -1
            channels.append((kind,v))
    return out


def _clip_chunk(name, frames, tracks, units):
    """The clip as a chunk, with only the keys whose absence would move the body by more than `units`."""
    groups, counts = [], {0x121104:[],0x121112:[]}
    for i,(bone,samples) in enumerate(tracks):
        channels = []
        for kind,v,worth in samples:
            kept = np.flatnonzero(worth>units)
            v,n = v[kept],len(kept)
            if kind==0x121112:
                raw = np.rint(v[:,:3]*32767).astype("<i2").tobytes()
                header = S("<I4sI",1,b"ROT",n)
            else:
                raw = v.astype("<f4").tobytes()
                header = S("<I4sI",0,b"TRAN",n)
            counts[kind].append(n)
            channels.append(p3d.Chunk(kind, header+kept.astype("<u2").tobytes()+raw,
                                      [p3d.Chunk(0x121110,S("<Ii",0,-1))]))
        if channels:
            groups.append(p3d.Chunk(0x121001,S("<I",0)+P(bone)+S("<2I",i,len(channels)),channels))
    sizes = [p3d.Chunk(0x121007,S("<3I",0,k,len(ns))+np.array(ns,dtype="<u2").tobytes())
             for k,ns in counts.items() if ns]
    head = S("<2I",0,len(groups))
    return p3d.Chunk(0x121000,S("<I",0)+P(name)+S("<4sffI",b"PTRN",frames,30,0),
                     [p3d.Chunk(0x121006,head,sizes),p3d.Chunk(0x121002,head,groups),
                      p3d.Chunk(0x121402,bytes(8))])


def model_chunks(gd, model, key, boxes, anchors=(), cfg=None):
    validate(model)
    # Use the NPC's vertex layout and the Strong actor's collision hierarchy.
    donor = p3d.load(gd.read(gd.template_package("Characters:Tiny")))
    spike = p3d.load(gd.read(gd.template_package(BASE)))
    w,h = struct.unpack_from(">II",model.image,16)
    texture = titans.texture_chunk(key+".png",[(w,h,model.image,False)])
    shader = donor.find_all(geom.SHADER)[0]
    shader.data = titans._set_name(shader.data,0,key+"_mat")
    for param in shader.find_all(geom.SHADER_TEX):
        if param.data[:4]==b"TEX\0":
            param.data = param.data[:4]+P(key+".png")
    bones = [p3d.Chunk(geom.SKEL_JOINT,P(n)+S("<I",max(0,p))+m.T.astype("<f4").tobytes())
             for n,p,m in zip(model.names,model.parents,model.rest)]
    ref = next(x for x in spike.find_all(geom.SKELETON) if p3d.read_pstr(x.data,0)[0]=="spike")
    if "Grapple_Root" not in model.names:
        bones.append(next(x for x in ref.children if p3d.read_pstr(x.data,0)[0]=="Grapple_Root"))
    # Static attachment joints inherit the selected bone's animated pose.
    # Appending after Grapple_Root keeps every existing joint index intact.
    for name,parent,transform in anchors:
        bones.append(p3d.Chunk(geom.SKEL_JOINT,P(name)+S("<I",parent)+transform.T.astype("<f4").tobytes()))
    skeleton = p3d.Chunk(geom.SKELETON,P(key)+S("<4I",0,len(bones),0,0),bones)
    skin = donor.find_all(geom.SKIN)[0]
    skin.data = P(key+"Shape")+S("<I",3)+P(key)+S("<I",1)
    pg = skin.find_all(geom.PRIM)[0]
    weights = model.weights.copy()
    weights[weights<=.0001] = 0
    weights /= weights.sum(1,keepdims=True)
    palette = np.unique(model.joints[weights>0])
    joints = np.searchsorted(palette,np.where(weights>0,model.joints,palette[0]))
    pos,normals = model.skin(None,0)
    uv = model.uv.copy()
    uv[:,1] = 1-uv[:,1]
    n = len(pos)
    pg.data = bytes(4)+P(key+"_mat")+S("<5I",0,0x2191,n,model.indices.size,len(palette))+pg.data[-16:]
    lo,hi = pos.min(0),pos.max(0)
    bounds = {0x10003:S("<6f",*lo,*hi),0x10004:S("<4f",*((lo+hi)/2),np.linalg.norm(hi-lo)/2)}
    arrays = {geom.POS:pos,geom.NORM:normals,geom.UV:uv,0x1000b:joints[:,::-1],0x1000c:weights[:,:3],
              0x1000d:palette,geom.IDX:model.indices.flatten()}
    for _,c in skin.walk():
        if c.id in arrays:
            a = arrays[c.id]
            fmt = {0x1000b:"u1",0x1000d:"<u4",geom.IDX:"<u4"}.get(c.id,"<f4")
            c.data = S("<I",len(a))+(bytes(4) if c.id==geom.UV else b"")+a.astype(fmt).tobytes()
        elif c.id in bounds:
            c.data = bounds[c.id]
        elif c.id==0x10010:
            c.data = S("<I",n)+bytes(n)
    comp = donor.find_all(geom.COMPOSITE)[0]
    comp.data = bytes(4)+P(key)+P(key)+S("<I",1)
    part = comp.find_all(geom.COMPOSITE_PRIM)[0]
    part.data = titans._set_name(part.data,8,key+"Shape")
    volumes = spike.find_all(0x5000000)[0]
    if cfg is not None:
        titansize.apply(volumes,cfg,model)
    volumes.data = S("<I",1)+P(key)
    # The game looks the physics body up as <name>EllipsoidShape; without one the titan falls through the floor.
    next(c for c in volumes.find_all(0x5000008) if p3d.read_pstr(c.data,0)[0]=="spikeEllipsoidShape").data = P(key+"EllipsoidShape")
    group = volumes.children[0].children[0]
    for i,box in enumerate(boxes):
        j = model.names.index(box["joint"])
        ball = p3d.Chunk(0x5000003,S("<4fI",*box["center"],box["radius"],4),
                         [p3d.Chunk(0x5000008,P(f"Cott{i}_AttackingShape"))])
        group.children.append(p3d.Chunk(0x5000001,P(model.names[j])+model.rest[j].T.astype("<f4").tobytes(),[ball]))
    group.data = S("<I",len(group.children))
    return [texture,shader,skeleton,skin,comp,volumes]


def _action(index, pattern):
    if index in species.TURN_NODES:
        return "Turn around",37 if index in (23,24) else 31
    if index in species.BOUNCE_NODES:
        return "Head bounce",25
    for action,indices in species.REACTIONS.items():
        if index in indices:
            return action,{"Light hit":15,"Heavy hit":24,"Stunned":48,"Knockback recovery":38}.get(action,34)
    if "attack_special" in pattern:
        return "Special",122
    if "attack_light" in pattern:
        stage = 2 if index==517 else 1 if pattern.endswith("_B") else 0
        return stage,93 if stage==1 else 65
    if "heavy" in pattern:
        return "Heavy",86
    if "counter_presentation" in pattern:        # the slow-motion jack's roar (JackedRoar, 260)
        return "Jack roar",99
    if "jack" in pattern:
        return "Jack",88
    if "block" in pattern:
        return "Block",32
    if "walk" in pattern or "strafe" in pattern:
        return "Walk",32
    if "run" in pattern:
        return "Run",22
    if index in (10,281,296):
        return "Fall",32
    if index==683:
        return "Land",18
    return "Idle",55


def effect_index(gd,name):
    return titanparts.catalogue(gd)[0][name]


def effects(gd):
    return sorted(titanparts.catalogue(gd)[1])


def _string(s):
    raw = s.encode("ascii")
    return S(">I",len(raw))+raw+b"\0"*(-len(raw)%4)


def native_frames(cfg,action):
    if action=="Swipe 3" and (cfg.get("infinite") or len(cfg["combo"])>3):
        return 93
    return {"Swipe 1":65,"Swipe 3":65,"Heavy":86,"Special":122,"Guard":65}.get(action,93)


def duration(cfg,action):
    return int(cfg.get("timeline_frames",{}).get(action,native_frames(cfg,action)))


def special_key(cfg,mode,old=None):
    legacy = old is not None
    old = old or {}
    trail = mode=="Ground Trail"
    beam = mode=="Beam"
    frame = old.get("start",36) if trail else 36
    key = dict(mode=mode,frame=frame,
                active=74 if beam else 10,center=[0.,old.get("height",1.6) if beam else 0.,0.],
                rotation=[0.,0.,0.],length=old.get("length",20.),walk=old.get("walk",False),
                effect=old.get("effect",next(iter(TRAIL_FX.values()))),follow=False,
                count=old.get("count",5),interval=old.get("interval",6),spacing=old.get("spacing",2.5))
    if (trail or beam) and not legacy:
        key["volume"] = dict(joint="Motion_Root",center=[0.,.5 if trail else 0.,0.],radius=1.,damage=7,statuses=[])
    elif legacy:
        key["hit"] = cfg["hits"]["Special"]
    elif mode=="Hitbox":
        key["volume"] = dict(name="Hitbox",joint="Motion_Root",center=[0.,1.,-1.],radius=1.,damage=7,statuses=[])
    if trail and not legacy:
        groundtrail.upgrade(key)
    if mode=="Ground Radius":
        key["volume"] = dict(joint="Motion_Root",center=[0.,0.,0.],radius=.6,damage=10,statuses=[])
        key.update(center=[0.,0.,0.],effect=groundradius.SPIKE_FX)
        groundradius.upgrade(key)
    elif mode=="Growing AoE":
        key["volume"] = dict(joint="Motion_Root",center=[0.,0.,0.],radius=1.,damage=10,statuses=["Knockover"])
        key.update(aoe.aoe_defaults())
        key["active"] = aoe.frames(key)
    elif mode=="Flamethrower":
        key["volume"] = dict(joint="Head" if "Head" in REQUIRED else "Motion_Root",center=[0.,0.,-.5],radius=.5,
                             damage=4,statuses=[])
        key.update(aoe.flame_defaults(),active=60)
    elif mode=="Roll":
        # Roller's rolling special: the ground-roll controller and this volume for as long as the key lasts.
        key["volume"] = dict(copy.deepcopy(roll.VOLUME),joint="Pelvis",center=[0.,0.,0.])
        key.update(frame=20,active=75)
    return key


def walking_windows(cfg):
    end = duration(cfg,"Special")
    if "special_events" not in cfg:
        old = cfg.get("special_move",{})
        return [(36,110)] if old.get("mode")=="Beam" and old.get("walk") else []
    return [(e["frame"],min(end,e["frame"]+e["active"])) for e in cfg["special_events"]
            if e["mode"]=="Beam" and e["walk"]]


def beam_start(cfg):
    """Begin a separate movement action on the first walking key."""
    first = min((int(a) for a,b in walking_windows(cfg)),default=0)
    return first if 2<=first<=duration(cfg,"Special")-2 else 0


def _phase(cfg,begin,end):
    # Keep indices into the original shape list. A contact crossing the
    # transition is reopened for the remaining part of its interval.
    phase = dict(cfg,timeline_frames=dict(cfg["timeline_frames"],Special=end-begin),
                 _slice=(begin,end,duration(cfg,"Special")),_lead=begin==0)
    phase["_contacts"] = [(max(a,begin)-begin,min(b,end)-begin,i,n,e)
                          for a,b,i,n,e in cfg["_contacts"] if a<end and b>begin]
    phase["special_events"] = [dict(e,frame=max(0,e["frame"]-begin),
                                    active=e["active"]-max(0,begin-e["frame"]))
        for e in cfg["special_events"] if e["frame"]<end and
        (e["frame"]>=begin or (e["mode"]=="Beam" and e["frame"]+e["active"]>begin))]
    phase["_armor"] = [(max(a,begin)-begin,min(b,end)-begin) for a,b in cfg.get("_armor",()) if a<end and b>begin]
    items = []
    for item in cfg["effects"].get("Special",[]):
        if item["frame"]>=end or (item["frame"]<begin and item.get("end",0)<=begin):
            continue
        part = dict(item,frame=max(0,item["frame"]-begin))
        if "end" in item:
            part["end"] = min(end,item["end"])-begin
        items.append(part)
    phase["effects"] = dict(cfg["effects"],Special=items)
    if "_sounds" in cfg:
        phase["_sounds"] = dict(cfg["_sounds"],Special=[(f-begin,e) for f,e in cfg["_sounds"].get("Special",[])
                                                        if begin<=f<end])
    return phase


def special_plan(cfg,export=False):
    """Expand local transforms into the same contacts for preview and export."""
    effects,boxes,contacts = [],[],[]
    limit = duration(cfg,"Special")
    for e in cfg["special_events"]:
        mode,start = e["mode"],e["frame"]
        if not 0<=start<limit:
            raise ValueError(f"{mode} must start before the end of Special.")
        if mode=="Projectile":
            continue
        box = e["volume"]
        transform = titanparts.matrix(e)
        def point(x,y,z):
            return (transform @ [x,y,z,1])[:3].tolist()
        def add(t,span,shapes):
            if t>=limit:
                raise ValueError("Increase Special duration or reduce trail count / interval.")
            contacts.append((t,min(t+span,limit),len(boxes),len(shapes),e))
            boxes.extend(shapes)
        def shape(distance):
            x,y,z = box["center"]
            return dict(box,name=mode,center=point(x,y,z-distance))
        if mode in ("Hitbox","Roll"):
            add(start,e["active"],[box])
        elif mode=="Ground Trail":
            # The game runs the trail from one native FloorEffect record (groundtrail), written by
            # _special_events. Here: the timing check, and the preview's copy of its layout.
            last = (lock_frames(e)[-1] if e.get("_lock") else start+(e["count"]-1)*e["interval"])
            if last>=limit:
                raise ValueError("Increase the timeline length or reduce trail segments / interval.")
            if export:
                continue
            # The game's lifecycle per section (measured, RESEARCH 41): appear plays its own animation,
            # hold stays until the linger time, then the disappear effect. _effect_frames: effect -> its
            # animation length, filled by the preview (effect_frames); unknown = particles-only effect.
            frames = cfg.get("_effect_frames",{})
            pieces = groundtrail.STYLE_EFFECTS.get(groundtrail.style(e))
            appear = pieces["appearEffectName"] if pieces else e["effect"]
            hold = pieces and pieces["holdEffectName"]
            leave = pieces and pieces["disappearEffect"]
            stay = max(1,round(groundtrail.linger(e)*30))
            grow = min(stay,round(frames.get(appear) or groundtrail.APPEAR_FRAMES))
            gone = round(frames.get(leave) or groundtrail.EXIT_FRAMES) if leave else 0
            # Preview items carry the key's replaced textures and tint (titanpreview applies them).
            own = dict(textures=e.get("textures") or {},**({"color":e["colour"]} if e.get("colour") else {}))
            for t,line,i,pos in groundtrail.layout(e):
                place = dict(joint="Motion_Root",center=pos.tolist(),rotation=[0.,groundtrail.headings(e)[line],0.],
                             scale=1.,**own)
                if hold and stay>grow:
                    effects.append(dict(place,name=appear,frame=t,end=t+grow))
                    effects.append(dict(place,name=hold,frame=t+grow,end=t+stay,active=stay-grow))
                else:
                    effects.append(dict(place,name=appear,frame=t,end=t+stay,active=stay))
                if leave:
                    effects.append(dict(place,name=leave,frame=t+stay,end=t+stay+gone,active=gone))
                hit = dict(box,name=mode,joint="Motion_Root",center=[pos[0],box["radius"]*.5,pos[2]])
                contacts.append((t,min(t+groundtrail.HIT_FRAMES,limit),len(boxes),1,e))
                boxes.append(hit)
        elif mode=="Ground Radius":
            # One native RadialFloorEffect record (groundradius), written by _special_events.
            if export:
                continue
            frames = cfg.get("_effect_frames",{})
            p = groundradius.pieces(e)
            appear,hold,leave = p["appearEffectName"],p["holdEffectName"],p["disappearEffect"]
            stay = max(1,round(float(e["linger"])*30))
            grow = min(stay,round(frames.get(appear) or groundtrail.APPEAR_FRAMES))
            gone = round(frames.get(leave) or groundtrail.EXIT_FRAMES) if leave else 0
            own = dict(textures=e.get("textures") or {},**({"color":e["colour"]} if e.get("colour") else {}))
            for pos,heading in groundradius.layout(e):
                place = dict(joint="Motion_Root",center=pos.tolist(),rotation=[0.,heading,0.],scale=1.,**own)
                if hold and stay>grow:
                    effects.append(dict(place,name=appear,frame=start,end=start+grow))
                    effects.append(dict(place,name=hold,frame=start+grow,end=start+stay,active=stay-grow))
                else:
                    effects.append(dict(place,name=appear,frame=start,end=start+stay,active=stay))
                if leave:
                    effects.append(dict(place,name=leave,frame=start+stay,end=start+stay+gone,active=gone))
                contacts.append((start,min(start+groundradius.HIT_FRAMES,limit),len(boxes),1,e))
                boxes.append(dict(box,name=mode,joint="Motion_Root",center=[pos[0],box["radius"]*.5,pos[2]]))
        elif mode=="Growing AoE":
            # The game's growing explosion (a Lua call, _special_events); its effect is an ordinary effect event.
            if e.get("effect"):
                # Plays its own length, like the stock event (end -1): Yuktopus's blast is an 80-frame ring.
                blast = dict(name=e["effect"],joint=box["joint"],center=list(box["center"]),
                             rotation=[0.,0.,0.],frame=start,scale=float(e["effect_scale"]),_vfx=True)
                # A colour of its own takes two copies that play together (passive.painted).
                effects.extend([dict(blast,color=e["color"],painted=way) for way in ("filters","adds")]
                               if e.get("color") else [blast])
            if export:
                continue
            # Preview: the damage sphere growing, then holding.
            for age in range(0,aoe.frames(e),2):
                if start+age>=limit:
                    break
                contacts.append((start+age,min(limit,start+age+2),len(boxes),1,e))
                boxes.append(dict(box,name=mode,radius=aoe.radius_at(e,age)))
        elif mode=="Flamethrower":
            end = min(limit,start+e["active"])
            if e.get("effect"):
                # Exported like a VFX key (_vfx): its rotation becomes an anchor joint and its emitters are
                # aligned the way the preview draws them, so the flame leaves along the cone in game too.
                effects.append(dict(name=e["effect"],joint=box["joint"],center=list(box["center"]),
                                    rotation=aoe.flame_rotation(e,preview=not export),
                                    frame=start,end=end,active=end-start,scale=float(e["effect_scale"]),
                                    attached=True,_vfx=True,**(dict(color=e["color"]) if e.get("color") else {})))
            add(start,e["active"],[dict(shape(d),radius=r) for d,r in aoe.cone(e)])
        elif mode=="Beam":
            length = e["length"]
            count = max(1,int(np.ceil(length/(1.6*box["radius"]))))
            if count>48:
                raise ValueError("Use a larger volume radius or a shorter beam to keep its hitboxes connected.")
            name,colour = beams.look(e),e.get("color")
            scale = length/beams.LOOKS[name]["reach"]
            # A private copy starts at its own origin; the game's laser is drawn beside it.
            at = (0,0,0) if beams.private(name,colour) else (-.2*scale,-1.3*scale,0)
            effects.append(dict(name=name,joint=box["joint"],center=point(*at),
                                rotation=e["rotation"],frame=start,end=min(limit,start+e["active"]),
                                scale=scale,beam=True,**(dict(color=colour) if colour else {})))
            add(start,e["active"],[shape((i+.5)*length/count) for i in range(count)])
        else:
            raise ValueError("Unknown special event")

    return effects,boxes,sorted(contacts,key=lambda c:c[0])


def _emitter_rotations(system):
    for emitter in system.find_all(0x15900):
        for curve in emitter.find_all(0x121105):
            if curve.data[4:8]==b"ROT\0":
                yield curve


def _align_emitters(chunks):
    """The preview emits along local -Z. Pure3D emits along its rotated Y axis."""
    rotation = rig.quaternion(rig.axis(0,-90)).astype("<f4").tobytes()
    for system in chunks:
        if system.id!=fx.PSYS:
            continue
        for curve in _emitter_rotations(system):
            n = struct.unpack_from("<I",curve.data,8)[0]
            offset = 12+2*n
            if len(curve.data)==offset+16*n:
                curve.data = curve.data[:offset]+rotation*n


def effect_rotation(item):
    """The event's orientation and playEffectTime: angles in radians, turned in titanparts.matrix's order
    (seen in game, RESEARCH 71), then -1 = the effect plays its own length."""
    return (*np.radians(item.get("rotation",(0.,0.,0.))),-1.)


def _events(section,replace,items,sounds=None):
    """sounds: [(frame, event)] of the action's Sound keys (titansfx): they replace the node's own sound
    effects; its voice cues (vo_*, presentation_*) stay. None keeps every sound event."""
    # ANIM has a floating-point event count followed by typed records and a terminator.
    if len(section)<=16:
        return section
    def after(pos):
        size = struct.unpack_from(">I",section,pos)[0]
        return pos+4+size+(-size)%4
    count = struct.unpack_from(">f",section,8)[0]
    insert_at = len(section)-4
    for pos in reversed(range(12,len(section)-15,4)):
        code = section[pos:pos+4]
        if code not in (b"\x2b\x41\x55\xfa",b"\x04\xc5\xd8\xef"):
            continue
        p = after(pos+12)
        name = section[pos+16:p].rstrip(b"\0")
        if code[0]==4:
            # Voices (vo_*) play the titan's own dialogue lines (titanvoice), like a stock titan's:
            # always kept. Sound effects give way to the timeline's Sound keys.
            if sounds is None or titansfx.VOICE_EVENT.match(bytes(name)):
                continue
            stop = p+12
            del section[pos:stop]
            insert_at -= stop-pos
            count -= 1
            continue
        else:
            if not replace and b"spike" not in name:
                continue
            stop = after(after(p+4)+36)+12
        if stop>len(section)-4:
            raise ValueError(f"Unrecognized animation event {name!r}")
        # Keep the native effect slot ahead of any trailing cleanup scripts.
        insert_at = pos if code[0]!=4 else insert_at-(stop-pos)
        del section[pos:stop]
        count -= 1
    for item in sorted(items,key=lambda item:item["frame"]):
        bone = S(">I",2)+_string(item["joint"])
        event = (S(">Iff",0x2b4155fa,item["frame"],item.get("end",-1))+_string(item["name"])+bone+
                 S(">8f",*item["center"],*effect_rotation(item),item["scale"])+bone+S(">3I",1,int(item.get("beam",False) or item.get("attached",False)),0))
        section[insert_at:insert_at] = event
        insert_at += len(event)
        count += 1
    for frame,name in sorted(sounds or []):
        event = titansfx.record(frame,name)
        section[insert_at:insert_at] = event
        insert_at += len(event)
        count += 1
    if count==0:
        return bytearray(S(">4I",bfig.ANIM,0,0,0))
    struct.pack_into(">If",section,4,len(section)-8,count)
    return section


def _volume_attack(section,hit,box,jacked,contact_only=False):
    """Keep the original contact window and apply a single damage event."""
    statuses = set(box["statuses"])
    if statuses.difference(STATUSES):
        raise ValueError(f"Unknown status on volume {box['name']}")
    poison = "Poison" in statuses
    reaction = next((s for s in REACTIONS if s in statuses),None)
    def attack(match):
        strength,tag,power,direction = match.groups()
        strength,power = int(strength),int(power)
        # Both reactions immobilize with SetFrozen. There is one damage
        # name per hit, so prefer the ice reaction when both are selected.
        if reaction=="Freeze":
            tag = b"[[RatcicleSpecialAttack]]"
        elif reaction=="Stun":
            tag = b"[[JackedBearSpecial]]" if jacked else b"[[GrizzlySpecialAttack]]"
        elif tag in (b"[[JackedBearSpecial]]",b"[[GrizzlySpecialAttack]]",b"[[UkaLightAttack]]"):
            tag = b"nil"
        if jacked and box["name"]=="Roll" and tag==b"nil":
            tag = b"[[JackedRollerSpecial]]"
        # The victim's tree picks the reaction from the hit's strength
        # (Strong: >69 knocked over, >24 stumble back; RESEARCH 38). Launch
        # victims without a fly-away (Bear, Captain, Boss) fall back to that.
        if reaction in ("Launch","Knockover"):
            strength,power = max(strength,KNOCKOVER),max(power,KNOCKOVER)
        elif reaction=="Stumble":
            strength = power = STUMBLE
        damage = int(box["damage"])
        if reaction=="Launch":
            launch = {**LAUNCH,**box.get("launch",{})}
            return (f"CottLaunch(self,{hit},{strength},{damage},{power},".encode()+(direction or b"nil")+
                    f",{launch['power']:g},{launch['angle']:g},{launch['up']:g},{int(poison)})".encode())
        if poison:
            return (f"CottPoison(self,{hit},{strength},{damage},".encode()+tag+
                    f",{power},".encode()+(direction or b"0")+b")")
        return (f"self:Attack(true,[[Cott{hit}_AttackingShape]],{strength},{damage},{damage},".encode()
                +tag+f",{power}".encode()+(b","+direction if direction else b"")+b")")
    for a,b in fighttree._string_records(section):
        old = bytes(section[a+4:b])
        if b"self:Attack( true" in old:
            new = re.sub(rb"self:AddAttackVolume[^\r\n]*\r?\n",b"",old)
            new,count = re.subn(rb"self:Attack\( true, \[\[\w+\]\], (\d+), \d+, \d+, "
                                rb"(nil|\[\[\w+\]\]), (\d+)(?:, (\w+))? \)",attack,new)
            if not count:
                raise ValueError("Unrecognized attack event for "+box["name"])
            if contact_only:
                return new.splitlines()[0].strip()
        elif poison and b"self:Attack( false )" in old:
            new = old.replace(b"self:Attack( false )",b"CottEndPoison(self)")
        else:
            continue
        if len(new)>len(old):
            raise ValueError("Attack script exceeds the animation event size")
        section[a+4:b] = new.ljust(len(old))


def _special_events(section,cfg,jacked,floor,radial=None):
    """Replace the roar's timed attack pair, retaining its animation and cleanup."""
    ordinary = cfg.get("_ordinary")
    contacts = cfg["_contacts"]
    # Native floor records / Lua-only attacks: none of them uses the timed attack volumes.
    trails = [e for e in cfg["special_events"] if e["mode"] in ("Ground Trail","Ground Radius","Growing AoE")]
    limit = duration(cfg,"Special")
    # Keep donor control, lighting and opportunity windows in animation time.
    for record in re.finditer(re.escape(S(">I",0xae6d7c53)),section):
        for offset in (4,8):
            pos = record.start()+offset
            t = struct.unpack_from(">f",section,pos)[0]
            if t>0:
                struct.pack_into(">f",section,pos,t*limit/(ordinary or 122))
    if roll.keys(cfg) or walking_windows(cfg):
        # The donor (Grizzly) stands still, so its light event also stops the body from sliding along what it
        # touches; a moving titan would get stuck on every crease of the floor.
        section[:] = re.sub(rb"self\.m_PhysicsBehaviour:EnableEllipsoidReflection\( \w+ \);?",
                            lambda m:b" "*len(m[0]),bytes(section))
    first = cfg["_first_special"]
    a,b = next((a,b) for a,b in fighttree._string_records(section) if b"self:Attack( true" in section[a:b])
    end = b+(-b)%4
    stop = end+4+struct.unpack_from(">I",section,end)[0]
    stop += (-stop)%4+4
    if struct.unpack_from(">I",section,a-12)[0]!=0xae6d7c53:
        raise ValueError("Unknown special timing record")
    def script(text):
        if len(text)>479:
            raise ValueError("Too many overlapping Special events at this frame.")
        return _string(text.decode("ascii")+(" " if len(text)%4==0 else ""))
    def timed(start,finish,on,off):
        return start,S(">Iff",0xae6d7c53,start,finish)+script(on)+script(off)+bytes(4)
    events = []
    if ordinary:
        # Keep the native defensive window separate from user keyframes.
        on = bytes(section[a+4:b])
        off = bytes(section[end+4:stop])
        guard = rb"self\.m_DamageableBehaviour:SetBlockThreshold\([^)]+\)"
        opening,closing = re.search(guard,on),re.search(guard,off)
        if opening and closing:
            events.append(timed(*struct.unpack_from(">ff",section,a-8),opening[0],closing[0]))
    for begin,finish in cfg.get("_armor",()):
        # Anti-Interrupt: up to the end of the timeline = until the titan leaves the attack.
        events.append(timed(begin,-1 if finish>=limit else finish,b"CottArmor(self,1)",b"CottArmor(self,0)"))
    for e in cfg["special_events"]:
        if e["mode"]=="Projectile":
            call = cfg["_fire"].get(id(e)) or cfg["_fire"][e["projectile"]]
            if jacked and "Stun" in e.get("statuses",()):
                call = call[:-1]+b",1)"         # the ridden titan's stun has its own name
            if jacked and e.get("_lock"):
                # Lock-on: the shot once per unit, each at its lock (spread over the locks in turn).
                # Not in the special's first ticks: aiming has only just gone off, a shot would still fly to the cursor.
                call = f"CottLockRun(self,{e['_lock']},function() ".encode()+call+b" end)"
                events.append(timed(max(LOCK_SHOT_FRAME,e["frame"]),-1,call,b""))
                continue
            events.append(timed(e["frame"],-1,call,b""))
    def window(*args):
        # several keys at the same frame bring the same helper: one event does (MAX_EVENTS)
        event = timed(*args)
        if event not in events:
            events.append(event)
    for e in trails:
        if jacked and e.get("_lock") and e["mode"] in ("Ground Trail","Ground Radius"):
            # Lock-on: one record per segment / radius. Each carries its number (lock_pieces); the runtime puts
            # it on its lock's enemy as it spawns, spread over the locks in turn.
            for unit in lock_pieces(e):
                parts = groundradius.record(unit,radial,jacked)[0]
                events.extend((unit["frame"],part) for part in parts)
            module = groundradius if e["mode"]=="Ground Radius" else groundtrail
            start,end,on,off = module.lua_window(e,jacked)
            if not ordinary and not cfg.get("_lead") and not contacts and e is trails[-1]:
                off += b"\nself.m_SpecialAttackChargeUpBehaviour:ResetCharge(0)"
            window(start,end,on,off)
            continue
        if e["mode"]=="Growing AoE":
            # The game's growing explosion (Yuktopus's bagpipes): one Lua call at the key's frame.
            call = aoe.explosion(e,jacked)
            if not ordinary and not cfg.get("_lead") and not contacts and e is trails[-1]:
                call += b"\nself.m_SpecialAttackChargeUpBehaviour:ResetCharge(0)"
            events.append(timed(e["frame"],-1,call,b" "))
            continue
        if e["mode"]=="Ground Radius":
            # Spike's ring record with this key's values (groundradius); one event per record.
            for part in groundradius.record(e,radial,jacked)[0]:
                events.append((e["frame"],part))
            start,end,on,off = groundradius.lua_window(e,jacked)
        else:
            # The stock Ratcicle / Magmadon trail record with this key's values (groundtrail).
            events.append((e["frame"],groundtrail.record(e,floor,jacked)[0]))
            start,end,on,off = groundtrail.lua_window(e,jacked)
        if not ordinary and not cfg.get("_lead") and not contacts and e is trails[-1]:
            off += b"\nself.m_SpecialAttackChargeUpBehaviour:ResetCharge(0)"
        window(start,end,on,off)
    for e in cfg["special_events"]:
        if e["mode"]=="Roll":
            window(e["frame"],min(limit,e["frame"]+e["active"])-.05,*roll.script(jacked,stop=True))
    # The engine has one attack profile per actor. Split at every boundary
    # and restore any still-active shapes when a later contact finishes.
    cuts = sorted({t for c in contacts for t in c[:2]})
    for start,finish in zip(cuts,cuts[1:]):
        active = [c for c in contacts if c[0]<=start<c[1]]
        if not active:
            continue
        index = first+active[-1][2]
        on = _volume_attack(section,index,cfg["boxes"][index],jacked,contact_only=True)
        off = b"CottEndPoison(self)" if "Poison" in cfg["boxes"][index]["statuses"] else b"self:Attack(false)"
        ranges = []
        for _,_,offset,n,_ in sorted(active,key=lambda c:c[2]):
            lo = first+offset
            hi = lo+n-1
            if lo==index:
                lo += 1
            if lo<=hi:
                if ranges and ranges[-1][1]==lo-1:
                    ranges[-1][1] = hi
                else:
                    ranges.append([lo,hi])
        if len(ranges)==1:
            lo,hi = ranges[0]
            on += f'\nfor i={lo},{hi} do self:AddAttackVolume("Cott"..i.."_AttackingShape") end'.encode()
        elif ranges:
            on += b'\nlocal function extra(a,b) for i=a,b do self:AddAttackVolume("Cott"..i.."_AttackingShape") end end'
            for lo,hi in ranges:
                on += f"\nextra({lo},{hi})".encode()
        if not ordinary and finish==cuts[-1] and not cfg.get("_lead"):
            off += b"\nself.m_SpecialAttackChargeUpBehaviour:ResetCharge(0)"
        flames = [e for *_,e in active if e["mode"]=="Flamethrower"]
        if flames:
            # Shellephant's special loop: the titan turns while it breathes fire.
            turn_on,turn_off = aoe.turning(flames[0],jacked)
            on,off = turn_on+on,off+turn_off
        beams = [e for *_,e in active if e["mode"]=="Beam"]
        if beams and jacked:
            # SpiderBot enables motion before opening the damage window.
            speed = 24 if any(e["walk"] for e in beams) else 0
            on = (f"self:AllowOrientationRequests(EOrientationRequest_ALL,true)\n"
                  f"self.m_ControllerGroundBehaviour:SetMaxSpeedForward({speed})\n"
                  f"self.m_ControllerGroundBehaviour:SetMaxTurnRate(90)\n").encode()+on
            off += (b"\nself:AllowOrientationRequests(EOrientationRequest_ALL,false)"
                    b"\nself.m_ControllerGroundBehaviour:SetMaxTurnRate(-1)"
                    b"\nself.m_ControllerGroundBehaviour:SetMaxSpeedForward(0)")
        events.append(timed(start,finish-.05,on,off))
    if not ordinary and not contacts and not trails and not cfg.get("_lead"):
        events.append(timed(0,-1,b" ",b"self.m_SpecialAttackChargeUpBehaviour:ResetCharge(0)"))
    events.sort(key=lambda event:event[0])
    section[a-12:stop] = b"".join(event for _,event in events)
    total = struct.unpack_from(">f",section,8)[0]+len(events)-1
    if not ordinary and (cfg.get("_lead") or any(e["mode"]!="Hitbox" for e in cfg["special_events"])):
        # The donor enables steering in its windup. A moving blend can
        # switch clips before a late beam fires. Gate speed from frame zero.
        control = section.index(S(">I",0xae6d7c53),12)
        tail = control+12
        for _ in range(2):
            size = struct.unpack_from(">I",section,tail)[0]
            tail += 4+size+(-size)%4
        if jacked:
            initial = 24 if any(a==0 for a,b in walking_windows(cfg)) else 0
            lock = f"self.m_ControllerGroundBehaviour:SetMaxSpeedForward({initial})".encode()
            unlock = f"self.m_ControllerGroundBehaviour:SetMaxSpeedForward({titansize.walk_speed(cfg):g})".encode()
            gate = timed(0,-1,lock,unlock)[1]
        else:
            gate = b""
            total -= 1
        section[control:tail+4] = gate
    struct.pack_into(">If",section,4,len(section)-8,total)


def floor_module(e):
    """The module writing a floor key's native record: Ground Radius (rings) or Ground Trail (lines)."""
    return groundradius if e["mode"]=="Ground Radius" else groundtrail


def floor_names(e,cfg):
    """The game effects a floor key's record plays (before any private copies)."""
    plain = dict(e,_effects=None)
    if e["mode"]=="Ground Radius":
        return groundradius.record(plain,cfg["_radial"],True)[1]
    return groundtrail.record(plain,cfg["_floor"],True)[1]


def trail_textures(gd,e):
    """[(texture name, effect holding it)] a ground trail / radius key can replace: every texture of its effects
    except billboard-only ones (a copied billboard crashes the game, so billboards keep the original)."""
    out = {}
    for name in floor_module(e).effect_names(e):
        idx = effect_index(gd,name)
        plain = {k:v for k,v in idx.items() if k[0]!=fx.BILLBOARD}
        for cid,tex in fx.effect_closure(plain,name):
            if cid==fx.TEXTURE:
                out.setdefault(tex,name)
    return list(out.items())


def effect_frames(gd,name):
    """Length of an effect's own animation (PTRN_<name>: f32 frames, f32 rate), or None."""
    hit = effect_index(gd,name).get((fx.ANIM,"PTRN_"+name))
    if hit is None:
        return None
    data = hit[1].data
    _,at = p3d.read_pstr(data,4)
    frames,rate = struct.unpack_from("<2f",data,at+4)
    return frames*30/rate if rate>0 else frames


def trail_exit_frames(gd,e):
    """How long a trail section's disappear effect plays (0 when it has none)."""
    lengths = [effect_frames(gd,n) for n in floor_module(e).exit_effects(e)]
    return max((round(n) if n else groundtrail.EXIT_FRAMES for n in lengths),default=0)


def trail_texture_chunk(gd,e,tex):
    """The game's texture chunk a trail texture name refers to."""
    name = dict(trail_textures(gd,e))[tex]
    return effect_index(gd,name)[fx.TEXTURE,tex][1]


def _trail_copies(gd,base,e,suffix,cfg):
    """Private copies of a trail's effects with the key's textures / tint. Sets e["_effects"] (original ->
    copy) for groundtrail.record. Returns (chunks for the titan's own package, chunks for the FX bank)."""
    def maker(img):
        mips = [(m["w"],m["h"],base64.b64decode(m["png"]),bool(m.get("alpha"))) for m in img["mips"]]
        return lambda name:titans.texture_chunk(name,mips)
    textures = {old:maker(img) for old,img in (e.get("textures") or {}).items() if img and img.get("mips")}
    copies,local,shared = {},[],[]
    package = base.rsplit("/",1)[-1].split(".")[0]
    for name in floor_names(e,cfg):
        idx = effect_index(gd,name)
        new,front,back = fx.effect_copy(idx,name,suffix,new_textures=textures,colour=e.get("colour"),
                                        share=(fx.BILLBOARD,))
        for part in back:
            if part.id==fx.COMPOSITE:
                # The composite's skeleton and controller target share its own name.
                fx._rename(part,{name:new})
        copies[name] = new
        target = local if idx[fx.COMPOSITE,name][0]==package else shared
        # Pieces share textures and shaders: one copy each.
        have = {(c.id,fx.chunk_name(c)) for c in target}
        target.extend(c for c in front+back if (c.id,fx.chunk_name(c)) not in have)
    e["_effects"] = copies
    return local,shared


def _walking_blend(gd):
    """Use Nina's idle/walk blend with the Strong actor's controller."""
    bank = gd.read("fighttrees/boss.bfig")
    node = list(bfig.parse(bank).walk())[397]
    _,a,b = next(s for s in node.sections if s[0]==bfig.ANIM)
    start = bank.index(_string("BossJackedLoco"),a,b)-4
    end = bank.index(S(">I",0xae6d7c53),start,b)
    blend = bank[start:end]
    if blend.count(S(">I",3599317351))!=2:
        raise ValueError("Unexpected SpiderBot movement animation")
    return blend.replace(_string("BossJackedLoco"),_string("StrongJackedLoco"))


_PLAY = S(">I",0xba1d3b64)


def _play_whole(section,name_at):
    """A clip-play event is [ba1d3b64][f32 at][u32 n][name][u32 3][f32 rate][u32][f32 first frame]
    [f32 last frame, -1 = end][u32 2][f32 weight][f32 blend in][f32 blend out][u32]. Spike's light
    attacks start his clips at frame 10 and play B and C at 1.2x. A custom combo step is
    authored on its timeline, so play the whole clip at its own rate."""
    if section[name_at-12:name_at-8]!=_PLAY:
        return
    size = struct.unpack_from(">I",section,name_at-4)[0]
    at = name_at+size+(-size)%4
    struct.pack_into(">f",section,at+12,1.)
    struct.pack_into(">ff",section,at+20,0.,-1.)


def _play_free(section,name_at,loop=False,rider=False):
    """The clip-play event's flags after the name: 1, 1, 0 in Roller's roll lets the controllers move the titan
    (Grizzly's roar 0, 0, 1: the clip does); Crash's clip on him keeps its own (with these he stays behind,
    standing where he was). loop: replay the clip until the node is left, as Roller's roll."""
    if section[name_at-12:name_at-8]!=_PLAY:
        return
    size = struct.unpack_from(">I",section,name_at-4)[0]
    at = name_at+size+(-size)%4
    if not rider:
        struct.pack_into(">3I",section,at,1,1,0)
    if loop:
        struct.pack_into(">I",section,at+28,1)


# Crash is carried along: without this event he stays behind while the titan moves (Spike's blocks have it after
# their effects). Code and seven words: 1, 0, 1, 0, 0, -1.0, 0.
_CARRY = S(">I",0x73ee692f)


def _forced_roll(section,config,key,model,crash,seated,anims):
    """The forced roll (species.ROLL): the heavy's block keeps only its clip event, playing the roll over and over
    under the rolling controller, plus the timeline's Hitbox, VFX and Sound keys."""
    slot = roll.ACTION
    clip,frames = config["actions"][slot],duration(config,slot)
    match = re.search(rb"PTRN_\w+",section)
    old = match.group().decode()
    name = "PTRN_"+hashlib.sha256(f"{key}/{old}/{clip}/{frames}/forcedroll".encode()).hexdigest()[:len(old)-5]
    section[match.start():match.end()] = name.encode()
    _play_free(section,match.start(),loop=True,rider="crash_jack" in old)
    if "crash_jack" in old:
        rider,pose = titanparts.seated_tracks(config["rider"],crash,model,clip,frames,ride=config["_rides"][slot])
        seated[name] = _animation(rider,pose,name,rider.frames)
        return section
    anims[name] = clip,frames,roll.FREE,None
    end = section.find(S(">I",0xae6d7c53),12)
    attack = S(">Iff",0xae6d7c53,0.,-1.)
    for text in (roll.ATTACK," self:Attack( false ) "):
        attack += _string(text+(" " if len(text)%4==0 else ""))
    carry = section.find(_CARRY)
    section = section[:end]+section[carry:carry+32]+attack+bytes(8)
    struct.pack_into(">If",section,4,len(section)-8,3)
    count = config["_rounds"]
    starts = [n*frames for n in range(max(1,count))]
    total = len(starts)*frames if count else roll.FOREVER
    plan = config["_plans"][slot]
    contacts = []
    for a,b,*rest in plan["_contacts"]:
        contacts += [(0,total,*rest)] if a<=0 and b>=frames else [(a+s,b+s,*rest) for s in starts]
    plan = dict(plan,_contacts=contacts,special_events=[],timeline_frames={"Special":total})
    _special_events(section,plan,True,config["_floor"],config.get("_radial"))
    items = []
    for e in config["effects"].get(slot,[]):
        items += [e] if e.get("_whole") else [dict(e,frame=e["frame"]+s,end=e["end"]+s) for s in starts]
    sounds = [(f+s,name_) for f,name_ in config["_sounds"].get(slot,[]) for s in starts]
    section = _events(section,True,items,sounds)
    return _timed_script(section,*(s.decode() for s in roll.script(True)),first=True)


_ATTACK_ANIM = re.compile(rb"PTRN_spike_attack_(light_[AB]|heavy)\b")


def _retime_exits(data,records,mapping,config):
    """Fit the native exit windows of private combo and Heavy nodes to their timelines.
    An exit record's fields are [earliest frame, latest frame, switch frame, blend s] on
    its node's animation clock. Spike's are set for his 65/93/86-frame clips: a shorter
    timeline ends before "done" (frame 37) or the next combo step (frame 30) can fire, and
    the titan and Crash freeze. Same-size edits, so record offsets stay valid."""
    if "_plans" not in config:
        return
    private = set(mapping.values())
    ratios = {}
    for source,dest in mapping.items():
        stage = None
        if species.roll_source(source) is not None:
            continue            # its exits are the runtime's
        if source==species.GUARD_LEAVE:
            continue
        guard = species.guard_source(source)
        if guard is not None:
            source = guard
        alone = species.step_source(source)
        if alone:
            stage,source = alone
        if source>=species.COMBO_BASE:
            stage,role = divmod(source-species.COMBO_BASE,2)
            if role:
                continue
            source = 509
        rec = records[dest-1]
        anim = next((data[a:b] for kind,a,b in rec.sections if kind==bfig.ANIM),b"")
        found = _ATTACK_ANIM.search(anim)
        if not found or b"crash_jack" in anim:
            continue
        action,native = _action(source,found.group().decode())
        if guard is not None:
            action = "Guard"
        if isinstance(action,int):
            action = f"Swipe {min(action if stage is None else stage,len(config['combo'])-1)+1}"
        if action not in config["_plans"]:
            continue
        frames = duration(config,action)
        hits = [e["frame"]+e.get("active",1) for e in actiontracks.attacks(config,action)]
        timing = (frames/native,frames,max(hits,default=0))
        # A container shared by several chained stages takes the shortest, so that
        # every stage can leave it.
        holders = [rec]
        if rec.parent is not None and records.index(rec.parent)+1 in private and not _ATTACK_ANIM.search(
                b"".join(data[a:b] for kind,a,b in rec.parent.sections if kind==bfig.ANIM)):
            holders.append(rec.parent)
        for holder in holders:
            for exit_ in holder.children:
                if exit_.fields and records.index(exit_)+1 in private:
                    ratios[exit_.header_end] = min(timing,ratios.get(exit_.header_end,timing))
    for at,(ratio,frames,hit) in ratios.items():
        start,end,switch = struct.unpack_from(">3f",data,at)
        fit = lambda v:min(frames-1,v*ratio) if v>0 else v
        if end>0:
            # A combo or Heavy follow-up: let this step's last hit finish first.
            end = switch = min(frames-1,max(end*ratio,hit))
        else:
            switch = fit(switch)
        struct.pack_into(">3f",data,at,fit(start),end,switch)


def light_exits(cfg):
    """[(frame, frame)] of each combo step: when the AI's light attack may end, and when its combo may go on. The game
    has Spike's 60 and 30 of 65 frames in code (nodes 76 and 78): a shorter swipe never got there, and the titan
    froze. The runtime uses these (cott/light.txt)."""
    out = []
    for i in range(1,len(cfg["combo"])+1):
        frames = duration(cfg,f"Swipe {i}")
        hit = max((e["frame"]+e.get("active",1) for e in actiontracks.attacks(cfg,f"Swipe {i}")),default=0)
        out.append((min(frames-1,60*frames/65),min(frames-1,max(30*frames/65,hit))))
    return out


# Strong.bfig: the jacked heavy held past frame 14 (ExitHoldRelease -> HeavyAttackCharged).
CHARGED_HEAVY = 621
# The jacked heavy's windup (titan 610, Crash 627) plays the heavy clip's frames 0-14, then the attack node
# (613 / 621) plays the same clip from frame 0 again, so a custom heavy's opening showed twice. The windup now
# holds the clip's first pose over the same frames: no node, event or exit changes its timing.
HEAVY_WINDUP = (610,627)
SLOW_MOTION = 0xdf947913   # charged heavy (621): [f32 from frame][f32 to frame][f32 time scale] (14, 18, 0.2)


def _windup_span(frames):
    return (0,1,frames,frames-1)


STAR_EFFECT = "stun_stars"


def star_effect(gd,name,size):
    """The ring of stars at a size, as an effect called `name`: chunks that go next to the original, whose textures they
    use. An effect event's own scale only reaches particles, and a bone's scale nothing: every piece is resized."""
    idx = effect_index(gd,STAR_EFFECT)
    suffix = name[len(STAR_EFFECT):]
    shared = (fx.TEXTURE,fx.SHADER)
    _,chunks,names = fx.clone_effect(idx,STAR_EFFECT,suffix,share=shared)
    track = "PVIS_"+STAR_EFFECT                 # the stars go out one by one at the end of the loop
    names = {**names,track:track+suffix}
    blink = copy.deepcopy(idx[fx.ANIM,track][1])
    fx._pad_rename(blink,track,names[track])
    fx._rename(blink,{k:v for k,v in names.items() if k!=track})
    for c in chunks:
        if c.id==fx.COMPOSITE:
            fx._rename(c,{STAR_EFFECT:name,track:names[track]})
        elif c.id!=fx.ANIM:
            fx.scale_chunk(c,size)
    return chunks+[blink]


def _place_stars(section,name,height):
    """The stars' effect event with another effect, at a height above the ground."""
    old,new = _string(STAR_EFFECT),_string(name)
    at = section.find(old)
    section[at:at+len(old)] = new
    struct.pack_into(">f",section,at+len(new)+12,height)    # after u32 1 (relative to the titan) and an empty bone name
    struct.pack_into(">I",section,4,len(section)-8)
    return section


STAR_NODES = (784,880,890)      # stunned, hit while stunned, killed while stunned: shared by every Strong titan


def _stars(repl,bank,mapping,keys):
    """Each custom titan starts and stops its own copy of the stars' node; the game's titans keep the original."""
    old = b"[[HLStunnedEffects]]"
    edits = []
    records = list(bfig.parse(bank).walk())
    for node in STAR_NODES:
        r = records[mapping[None].get(node,node)-1]
        body = bank[r.header_end:r.body_end]
        for a,b in fighttree._string_records(body):
            if old in body[a+4:b]:
                edits.append((r.header_end+a+4,r.header_end,body[a+4:b]))
    if len(edits)!=5:
        raise ValueError("The stars of stunned titans were not found in the fight tree")
    for at,start,code in sorted(edits,reverse=True):
        bank = bfig.replace_snippet(bank,start,at+len(code)+8,code,code.replace(old,b"CottStars(self)"),at=at)
    names = "".join(f"{key} = [[{species.stars_name(key)}]], " for key in keys)
    repl[titans.SCRIPT] = titans.add_lua_helpers(repl[titans.SCRIPT],f"""
local stars = {{ {names}}}
function CottStars(s)
  for key, name in pairs(stars) do
    local own = s.m_FightTreeBehaviour:IsSubType(key)
    if own and own ~= 0 then return name end
  end
  return [[HLStunnedEffects]]
end
""")
    return bank


def _slow_motion(section,on):
    """The charged heavy's slow motion: off sets its time scale to 1 (the record and its frames stay)."""
    if on:
        return
    code = S(">I",SLOW_MOTION)
    at = section.find(code)
    while at>=0:
        if at%4==0:
            struct.pack_into(">f",section,at+12,1.)
        at = section.find(code,at+4)


GLOW_STEP = 3           # frames between two copies of the growing glow
GLOW_START = .3         # first copy's size, as a share of the glow key's scale


def glow_ramp(items):
    """The charged heavy's glow growing: each glow key becomes copies starting GLOW_STEP frames apart over
    its build-up time (s), the first GLOW_START of its scale, the last the full scale. Only effect events are
    added: the node's clip, exits, moves and sounds keep their frames."""
    out = []
    for g in items:
        if not g["name"].startswith(titanparts.HEAVY_GLOW["name"]):
            out.append(g)
            continue
        build = round(g.get("build",.5)*30)
        count = max(1,build//GLOW_STEP+1)
        for k in range(count):
            grow = k/(count-1) if count>1 else 1.
            out.append(dict(g,frame=g["frame"]+k*GLOW_STEP,scale=g["scale"]*(GLOW_START+(1-GLOW_START)*grow)))
    return out


def _bind(bank, mapping, config, key, model, bear, crash,original,turns):
    """Keep the original event windows and exits, redirect only private animation sections."""
    data = bytearray(bank)
    records = list(bfig.parse(bank).walk())
    _retime_exits(data,records,mapping,config)
    bear_records = list(bfig.parse(bear).walk())
    anims = {}
    seated = {}
    moves = {282:("Fall",41),297:("Fall",41),684:("Land",18),378:("Block",32),385:("Block",32),
             401:("Block",32),**{i:_action(i-4,"") for i in species.RIDER_HIT},
             614:("Heavy",86),622:("Heavy",86),627:("Heavy",86),671:("Special",duration(config,"Special")),263:("Jack roar",99),269:("Jack",88)}
    whole = config
    cut = beam_start(whole)
    if cut:
        lead = _phase(whole,0,cut)
        firing = _phase(whole,cut,duration(whole,"Special"))
    for source,dest in sorted(mapping.items(),key=lambda pair:-pair[1]):
        config = whole
        if species.BEAM_PHASE<=source<=species.BEAM_PHASE+2:
            source = 669+source-species.BEAM_PHASE
            config = firing
        elif cut and source in (669,671):
            config = lead
        walk = species.walk_source(source)
        if walk is not None:
            # Guard walk copy: only the walking block (325) and its rider (326) change.
            if walk in (325,326):
                rec = records[dest-1]
                for kind,start,end in reversed(rec.sections):
                    if kind==bfig.ANIM:
                        data[start:end] = _guard_walk(data[start:end],whole,key,model,crash,seated,anims)
            continue
        rolled = species.roll_source(source)
        if rolled is not None:
            # Forced roll copy: only the titan's block (613) and Crash's (614) change.
            if rolled in (613,614):
                rec = records[dest-1]
                for kind,start,end in reversed(rec.sections):
                    if kind==bfig.ANIM:
                        data[start:end] = _forced_roll(data[start:end],whole,key,model,crash,seated,anims)
            continue
        if source==species.GUARD_LEAVE:
            continue
        if source==species.STARS:
            _,start,end = next(s for s in records[dest-1].sections if s[0]==bfig.ANIM)
            data[start:end] = _place_stars(data[start:end],*whole["_stars"])
            continue
        if source==passive.STOCK:
            _,start,end = next(s for s in records[dest-1].sections if s[0]==bfig.ANIM)
            data[start:end] = _events(data[start:end],True,whole["effects"][passive.SLOT])
            continue
        alone = species.step_source(source)     # a behavior graph's own copy of the AI's swipe: (combo step, 75)
        if alone:
            source = alone[1]
        guard = species.guard_source(source)
        if guard is not None:
            source = guard
        elif source==species.GUARD_AI and "Guard" in config.get("_plans",{}):
            guard = source      # the AI's shove out of a block plays the Guard timeline too
        span = config.get("_slice")
        moves[671] = ("Special",duration(config,"Special"))
        rec = records[dest-1]
        extra = alone[0] if alone else None
        if source>=species.COMBO_BASE:
            extra,role = divmod(source-species.COMBO_BASE,2)
            source = 509+role
        if source in species.STUN_END:
            if config["unkillable"]:
                struct.pack_into(">I",data,rec.header_end+16,original[814])
                _,start,end = rec.sections[-1]
                code = (b"self.m_JackingBehaviour:ResetStun(1)\r\n"
                        b"self.m_IconJackButtonBehaviour:SetDesiredActive(false)\r\n"
                        b"self.m_JackingBehaviour:ShowStaminaMeter(true)\r\n"
                        b"self.m_FightTreeBehaviour:SetCurrentGeneralTime(0.0)\r\n")
                code += b" "*(3-len(code)%4)
                payload = S(">fIffI",1,0xae6d7c53,0,-1,len(code))+code+b"\0"+bytes(16)
                data[start:end] = S(">II",bfig.END,len(payload)-4)+payload
            continue
        for kind,start,end in reversed(rec.sections):
            if kind!=bfig.ANIM:
                continue
            section = data[start:end]
            if source in species.REACTION_PARENT:
                # The native selector returns the leaf. Keep its parent in the common
                # tree and override that parent's pose in the private leaf.
                parent = records[original[species.REACTION_PARENT[source]]-1]
                _,a,b = next(s for s in parent.sections if s[0]==bfig.ANIM)
                inherited = bank[a:b]
                size = struct.unpack_from(">I",inherited,20)[0]
                pose = inherited[12:76+size+(-size)%4]
                section[12:12] = pose
                struct.pack_into(">If",section,4,len(section)-8,struct.unpack_from(">f",section,8)[0]+1)
            stat = b"Managers.StatsManager:IncrementValueInt( EStatInt_SpikeJacked )"
            section = section.replace(stat,b" "*len(stat))
            if source in (187,669):
                # Borrow the roar's timing. The assigned volume sets its reaction.
                donor = bear_records[(49 if source==187 else 236)-1]
                _,a,b = next(s for s in donor.sections if s[0]==bfig.ANIM)
                section = bytearray(bear[a:b])
                windows = walking_windows(config)
                if source==669 and windows:
                    # A movement controller and two motion tracks replace
                    # a single clip. Include both extra records in ANIM.
                    first_script = section.index(S(">I",0xae6d7c53),12)
                    section[12:first_script] = config["_walking_blend"]
                    count = struct.unpack_from(">f",section,8)[0]
                    struct.pack_into(">If",section,4,len(section)-8,count+2)
            hit = None
            slot = None
            projectile = None
            for match in re.finditer(rb"PTRN_crash_jack_(?:spike|strong)(?:_\w+)?\b",section):
                old = match.group().decode()
                action,frames = moves.get(source,("Idle",55))
                if guard is not None:
                    action,frames = "Guard",duration(config,"Guard")
                if source in (528,510,518) and guard is None:
                    stage = extra if extra is not None else min((528,510,518).index(source),len(config["combo"])-1)
                    clip = config["combo"][stage]["clip"]
                    frames = duration(config,f"Swipe {stage+1}") if "_plans" in config else (93 if source==510 else 65)
                else:
                    if "walk" in old or "run" in old:
                        action,frames = _action(source,old.replace("crash_jack_",""))
                    clip = config["actions"][action]
                    if action=="Heavy" and "_plans" in config:
                        frames = duration(config,action)
                rider_span = _windup_span(frames) if source in HEAVY_WINDUP else span
                ride = config.get("_rides",{}).get(action)
                if ride is not None and source in HEAVY_WINDUP:
                    ride = None
                name = "PTRN_"+hashlib.sha256((f"{key}/{old}/{clip}/{rider_span}"+
                                          ("/guard" if guard is not None else "")).encode()).hexdigest()[:len(old)-5]
                section[match.start():match.end()] = name.encode()
                if source in (528,510,518) and "_plans" in config:
                    _play_whole(section,match.start())
                if name not in seated:
                    rider,pose = titanparts.seated_tracks(config["rider"],crash,model,clip,frames,rider_span,jacking=source==269,ride=ride)
                    seated[name] = _animation(rider,pose,name,frames)
            for match in re.finditer(rb"PTRN_(?:spike|strong|bear|sludge|ninaspiderbot)_\w+",section):
                old = match.group().decode()
                action, frames = _action(species.REACTION_PARENT.get(source,source),old)
                if action=="Special":
                    frames = duration(config,action)
                if guard is not None:
                    action,frames = "Guard",duration(config,"Guard")
                forward = windows if old=="PTRN_ninaspiderbot_attack_special_walk" else None
                if source==species.STUN_RECOVERY:
                    action,frames = "Stun recovery",32
                if isinstance(action,int):
                    stage = extra if extra is not None else min(action,len(config["combo"])-1)
                    slot = f"Swipe {stage+1}"
                    step = config["combo"][stage]
                    clip,hit = step["clip"], step.get("hit")
                    projectile = step.get("projectile") if "_plans" not in config else None
                else:
                    if action in ("Heavy","Special","Guard") and source!=610:
                        slot = action
                    clip,hit = config["actions"][action],config.get("hits",{}).get(action)
                if slot in config.get("_plans",{}) or alone and slot:
                    frames = duration(config,slot)
                moving = slot if isinstance(action,int) else action if action=="Heavy" else slot
                if forward is None and moving in config.get("move_keys",{}):
                    # Move keys drive the root's forward travel (combo, Heavy and Special).
                    forward = actiontracks.travel(config,moving,frames)
                if source in (187,669) and roll.keys(config):
                    forward = roll.FREE
                if source in species.TURN_NODES:
                    # Preserve the engine's exact turn angle and direction.
                    model = copy.copy(model)
                    model.clips = model.clips.copy()
                    tracks = model.clips[clip].copy()
                    length = model.duration(clip) or (frames-1)/30
                    for path in ("rotation","translation"):
                        tracks.pop((0,path),None)
                        if (0,path) in turns.clips[old]:
                            times,values = turns.clips[old][0,path]
                            tracks[0,path] = times*length/turns.duration(old),values
                    clip = "@turn/"+old
                    model.clips[clip] = tracks
                clip_span = span
                if source in HEAVY_WINDUP:
                    clip_span,forward = _windup_span(frames),None
                pattern = "PTRN_"+hashlib.sha256(f"{key}/{clip}/{frames}/{forward}/{clip_span}".encode()).hexdigest()[:len(old)-5]
                section[match.start():match.end()] = pattern.encode()
                if isinstance(action,int) and "_plans" in config:
                    _play_whole(section,match.start())
                if forward==roll.FREE:
                    _play_free(section,match.start())
                anims[pattern] = clip,frames,forward,clip_span
            if projectile:
                # Replace the melee event at its original impact frame. Leave
                # the animation, targeting, audio and cancel windows intact.
                number = shots(config).index(projectile)+1
                for a,b in fighttree._string_records(section):
                    old = bytes(section[a+4:b])
                    if b"self:Attack( true" in old:
                        new = re.sub(rb"self:Attack\( true[^\r\n]*",f"Fire{key}(self,{number})".encode(),old)
                        new = re.sub(rb"self:AddAttackVolume[^\r\n]*",b"",new)
                        section[a+4:b] = new.ljust(len(old))
            elif slot in config.get("_plans",{}) and b"self:Attack( true" in section:
                plan = config["_plans"][slot]
                if guard is not None:
                    plan = dict(plan,_ordinary=species.GUARD_NATIVE[source])
                elif alone:
                    plan = dict(plan,_ordinary=native_frames(config,"Swipe 1"))     # the copied record's own clip
                _special_events(section,plan,source>=506,config["_floor"],config.get("_radial"))
            elif slot=="Special" and "_first_special" in config:
                _special_events(section,config,source==669,config["_floor"],config.get("_radial"))
            elif hit is not None:
                _volume_attack(section,hit,config["boxes"][hit],source>=506)
            items = config["effects"].get(slot,[])
            if slot=="Heavy" and source!=CHARGED_HEAVY:
                # The heavy glow belongs to the held (charged) heavy only, like the game's titans: a tap
                # plays the normal heavy (613) without it, the AI heavies never charge.
                items = [i for i in items if not i["name"].startswith(titanparts.HEAVY_GLOW["name"])]
            elif slot=="Heavy":
                items = glow_ramp(items)
                _slow_motion(section,config.get("charged_slow_motion",True))
            if items and slot!="Special" and "_plans" not in config:
                ratio = native_frames(config,slot)/duration(config,slot)
                items = [dict(item,frame=item["frame"]*ratio) for item in items]
            if source in (255,1092) and config["mask"]["preset"]!="None":
                # Keep the native jack frame and event ordering.
                bone = S(">I",2)+_string(config["mask"]["joint"])
                old = _string("cha_fx_spike_perma_mask")
                pos = section.find(old)
                if pos>=0:
                    section[pos:pos+len(old)+56] = (_string("cha_fx_"+key.lower()+"_mask")+bone+
                        S(">8f",0,0,0,0,0,0,-1,1)+bone)
            if slot is not None:
                # The native event uses -1 for a key that runs to action exit.
                items = [dict(e,end=-1) if e.get("attached") and e.get("end",-1)>=duration(config,slot)
                         else e for e in items]
            if source in (17,310,311):      # moving by itself, ridden, and Crash on it
                # Last: a clip's name can end right before its speed, and 8.0 begins with an "A" that the searches
                # for clip names above would take for one more letter.
                titansize.movement(section,config)
            if source==HEAVY_WINDUP[0] and any(a<=0 for a,_ in actiontracks.armored(config,"Heavy")):
                # Holding the button down: the heavy's first pose, before its timeline begins.
                section = bytearray(_timed_script(section,"CottArmor(self,1)","CottArmor(self,0)",first=True))
            sounds = config["_sounds"].get(slot,[]) if slot is not None and "_sounds" in config else None
            data[start:end] = _events(section,slot is not None,items,sounds)
    return bytes(data), list(seated.values()) + [_animation(model,c,n,f,d,span) for n,(c,f,d,span) in anims.items()]


def _fade_particles(chunks,length):
    """Edit only private emitter curves. Shared billboard groups stay intact."""
    for chunk in chunks:
        for curve in chunk.find_all(0x121100):
            tag = curve.data[4:8].rstrip(bytes(1))
            if tag not in (b"RAT",b"LIF",b"LIFV"):
                continue
            n = struct.unpack_from("<I",curve.data,8)[0]
            if not n or len(curve.data)!=12+6*n:
                continue
            t = np.frombuffer(curve.data,"<u2",n,12)
            v = np.frombuffer(curve.data,"<f4",n,12+2*n)
            if tag==b"RAT":
                t,v = actiontracks.emission(t,v,length)
            else:
                # Bound the remaining lifetime of new particles near cutoff.
                t = np.unique(np.r_[t[t<length],np.arange(max(0,length-actiontracks.FADE_FRAMES),length+1)])
                remaining = np.maximum(0,length-t.astype(float))
                samples = np.interp(t,np.frombuffer(curve.data,"<u2",n,12),v)
                v = np.minimum(samples,np.maximum(1,remaining)) if tag==b"LIF" else samples*np.minimum(1,remaining/actiontracks.FADE_FRAMES)
            if len(t)>2:
                slopes = np.diff(v)/np.diff(t)
                keep = np.r_[True,np.abs(np.diff(slopes))>1e-6,True]
                t,v = t[keep],v[keep]
            curve.data = curve.data[:8]+S("<I",len(t))+t.astype("<u2").tobytes()+v.astype("<f4").tobytes()


_STOCK_SPECIES = ("Battler","Ratcicle","Shurtle","Sludge","Spike","Grizzly","Yuktopus")


def _species_only(r):
    # Inside a stock species' own content block: never run by a custom titan.
    while r is not None:
        if r.type in bfig.SUBTYPE_BLOCKS:
            name = r.name
            for prefix in ("Strong","Crash","Content"):
                if name.startswith(prefix) and name[len(prefix):] in _STOCK_SPECIES:
                    name = name[len(prefix):]
            if name in _STOCK_SPECIES:
                return True
        r = r.parent
    return False


def _effort_node(src,stock_records):
    """Is stock record `src` (species.expand numbering) one of the titan's own attacks? Their
    vo_gethitgrunt is an effort grunt; in hit reactions it is a hurt grunt."""
    if (src>=species.COMBO_BASE or species.BEAM_PHASE<=src<species.BEAM_PHASE+3 or
            species.guard_source(src) is not None or species.step_source(src)):
        return True
    if src>=species.STUN_RECOVERY or src>len(stock_records):
        return False
    r, names = stock_records[src-1], []
    while r is not None:
        names.append(r.name)
        r = r.parent
    path = "/".join(reversed(names))
    return "GetHit" not in path and ("Attack" in path or "Shove" in path)


def _split_effort(bank,stock,mapping,keys):
    """Custom titans' attacks fire vo_effortgrunt (titanvoice "Effort") instead of vo_gethitgrunt ("Hurt").
    Same length: renamed in place."""
    stock_records = list(bfig.parse(stock).walk())
    records = list(bfig.parse(bank).walk())
    data = bytearray(bank)
    for key in keys:
        for src,dst in mapping[key].items():
            if _effort_node(src,stock_records):
                r = records[dst-1]
                data[r.header_end:r.body_end] = bytes(data[r.header_end:r.body_end]).replace(
                    titanvoice.HURT_EVENT,titanvoice.EFFORT_EVENT)
    return bytes(data)


def _split_roars(bank,mapping,keys):
    """Battle cry split (titanvoice.ROAR_NODES / SPECIAL_NODES / STUN_NODE): same-length cue renames."""
    records = list(bfig.parse(bank).walk())
    data = bytearray(bank)
    def rename(i,pairs):
        r = records[i-1]
        body = bytes(data[r.header_end:r.body_end])
        for old,new in pairs:
            body = body.replace(old,new)
        data[r.header_end:r.body_end] = body
    for key in keys:
        for src,dst in mapping[key].items():
            if src in titanvoice.ROAR_NODES:
                rename(dst,[(titanvoice.ROAR_EVENT,titanvoice.ROAR_NODES[src])])
            elif src in titanvoice.SPECIAL_NODES or species.BEAM_PHASE<=src<species.BEAM_PHASE+3:
                rename(dst,list(titanvoice.SPECIAL_RENAMES.items()))
    stun = mapping[None].get(titanvoice.STUN_NODE,titanvoice.STUN_NODE)
    rename(stun,[(titanvoice.ROAR_EVENT,titanvoice.STUN_EVENT)])
    for key in keys:
        if titanvoice.STUN_NODE in mapping[key]:
            rename(mapping[key][titanvoice.STUN_NODE],[(titanvoice.ROAR_EVENT,titanvoice.STUN_EVENT)])
    return bytes(data)


def _blocking(repl,bank,mapping,own):
    """Passive block and guard block value (blocking.py). own: {titan key: cfg} of the titans with values of their own."""
    records = list(bfig.parse(bank).walk())
    private = {i for key in own for i in mapping[key].values()}
    custom = {i for key,table in mapping.items() if key for i in table.values()}
    # The titans' private records, and the shared Strong records (block, dodge, shove, jacking, stun): there every
    # other titan keeps the game's number, because CottBlock only knows the titans that CottBlockStart announced.
    data = bytearray(bank)
    for i,r in enumerate(records,1):
        if i not in private and (i in custom or _species_only(r)):
            continue
        dodge, up = False, r
        while up is not None:
            dodge, up = dodge or up.name=="ExitDodge", up.parent
        data[r.header_end:r.body_end] = blocking.rewrite(bytes(data[r.header_end:r.body_end]),not dodge)
    bank = bytes(data)
    # Ground (17) sets the values; the private death branch (1046) forgets them.
    edits = []
    for key,cfg in own.items():
        for node in (17,1046):
            i = mapping[key][node]
            r = records[i-1]
            body = bank[r.header_end:r.body_end]
            marker = b"SetMaxSpeedForward" if node==17 else b"self:SignalDead("
            a,b = next((a,b) for a,b in fighttree._string_records(body) if marker in body[a+4:b])
            old = body[a+4:b]
            new = old+b"\n"+blocking.start(cfg) if node==17 else b"CottBlockEnd(self)\n"+old
            edits.append((r.header_end+a+4,i,old,new))
    for at,i,old,new in sorted(edits,reverse=True):
        r = records[i-1]
        # Later records shift; this record's start is unchanged (edits run back to front).
        end = at+len(old)+8
        bank = bfig.replace_snippet(bank,r.header_end,end,old,new,at=at)
    repl[titans.SCRIPT] = titans.add_lua_helpers(repl[titans.SCRIPT],blocking.HELPERS)
    return bank


# Guard aim (Eelectric / Parafox / Stinky's JackedBlock, Projectile.bfig 149..175): while blocking, the titan's
# launcher aims (the aiming cursor shows) and Crash's own target cursor is hidden; the attack out of the block
# caches the aimed position, and its shots fly there. Custom titans get the same events on their private
# block content (titan / rider) and on the private guard attack node (species.GUARD).
GUARD_AIM_TITAN = (372,384)
GUARD_AIM_RIDER = (378,385,species.GUARD+3)
GUARD_AIM_NODE = species.GUARD+1
# The game counts the guard attack as out of the block: plain on/off events would switch the reticle (and Crash's
# own cursor) off and on again at the hand-over. The helpers keep a state per actor: "on" calls the native only
# when it is off, "off" waits a moment and is dropped if something turned it on again meanwhile.
_AIM = ("CottAimOn(self)","CottAimOff(self)")
_CURSOR = ("CottCursorHide(self)","CottCursorShow(self)")
_AIM_ATTACK = ("self:AllowOrientationRequests( EOrientationRequest_TARGETING, true )\r\n"
               "self:OpenOpportunityForTarget( [[Attack]] )\r\n"
               "CottAimOn(self)\r\n"
               "self.m_ProjectileLauncherBehaviour:CacheCurrentTargetPosition()\r\n",
               "self:AllowOrientationRequests( EOrientationRequest_TARGETING, false )\r\n"
               "self:CloseOpportunity( [[Attack]] )\r\n"
               "self.m_ProjectileLauncherBehaviour:UnCacheCurrentTargetPosition()\r\n"
               "CottAimOff(self)\r\n")
AIM_OFF_DELAY = .15
_AIM_HELPERS = titans.NOTES + f"""
local function CottToggle(apply)
  local state = CottNotes()
  local function on(s)
    local st = state[s]
    if st == nil then st = {{ n = 0, on = false }} state[s] = st end
    st.n = st.n + 1
    if not st.on then st.on = true pcall(apply, s, true) end
  end
  local function off(s)
    local st = state[s]
    if st == nil then return end
    st.n = st.n + 1
    local n = st.n
    schedule({AIM_OFF_DELAY}, function()
      if st.n == n and st.on then st.on = false pcall(apply, s, false) end
    end)
  end
  local function now(s)
    local st = state[s]
    if st == nil then return end
    st.n = st.n + 1
    if st.on then st.on = false pcall(apply, s, false) end
  end
  return on, off, now
end
CottAimOn, CottAimOff, CottAimOffNow = CottToggle(function(s, on) s.m_ProjectileLauncherBehaviour:ActivateAiming(on) end)
CottCursorHide, CottCursorShow = CottToggle(function(s, on) s.m_CursorBehaviour:SetCursorDesiredActive(not on) end)
"""


# Lock-on special (docs/RESEARCH.md §50). Guard tab "Aim lock on
# special" + one Special key (Projectile / Ground Trail / Ground Radius) with "Lock on features": special pressed
# -> the runtime's lock phase (cott/species.cpp: block-idle pose, aiming + targeting, each special tap locks the target
# under the reticle - the same enemy may be locked again); released or full -> the special, each unit (shot /
# segment / radius) at a lock in turn (the launcher's own list, read by the runtime). No locks: the special fires
# as usual (a trail's / radius's units then fall back to the spot ahead of the titan).
LOCK_MODES = ("Projectile","Ground Trail","Ground Radius")
LOCK_DEFAULTS = dict(lock_shots=3,lock_interval=.3,lock_radiuses=3)
LOCK_TITAN = (384,)       # JackedBlockIdle's titan block: the lock phase (runtime enters 379 through 377)
LOCK_RIDER = (385,)
LOCK_SHOT_FRAME = 3       # earliest frame of a lock-on shot (verified in game; at 0 the shots followed the cursor)
LOCK_SPECIAL = 669        # JackedAttackSpecial's titan block (private per titan)


def lock_key(cfg):
    """The Special key whose lock-on features are on, when Aim lock on special is on; else None."""
    if not cfg.get("lockon_special"):
        return None
    return next((e for e in cfg.get("special_events",[]) if e.get("lock_on") and e["mode"] in LOCK_MODES),None)


def lock_units(e):
    """How many locks (and units: shots / segments / radiuses) a lock-on key allows."""
    return max(1,int({"Projectile":e.get("lock_shots",LOCK_DEFAULTS["lock_shots"]),
                      "Ground Trail":e.get("count",1),
                      "Ground Radius":e.get("lock_radiuses",LOCK_DEFAULTS["lock_radiuses"])}[e["mode"]]))


def lock_frames(e):
    """Frames of a lock-on trail's segments (Seconds between segments) or radiuses (one frame apart)."""
    n = lock_units(e)
    if e["mode"]=="Ground Trail":
        step = float(e.get("lock_interval",LOCK_DEFAULTS["lock_interval"]))*30
        return [float(e["frame"])+round(k*step) for k in range(n)]
    return [float(e["frame"])+k for k in range(n)]


def lock_pieces(e):
    """The Ground Radius keys a lock-on trail / radius is built from: one per segment / radius, `_lock_mark` = its
    number for the runtime (cott/projectiles.cpp sub_820B6F50): 1000 + k goes to lock k mod locks, or with no locks to
    its ordinary spot; 2000 + k only with locks; 3000 + k only without. A trail segment is one piece of the radius
    record (the trail's own FloorEffect runs all its segments from the titan) playing the trail's effects."""
    frames = lock_frames(e)
    if e["mode"]=="Ground Radius":
        return [dict(e,frame=f,_lock_mark=1000.+k if k==0 else 2000.+k) for k,f in enumerate(frames)]
    out = []
    for _,line,i,spot in groundtrail.layout(e):
        out.append(dict(e,frame=frames[i],_lock_mark=1000.+i if line==0 else 3000.+i,at_enemy=False,
                        center=[float(spot[0]),0.,float(spot[2])],centre_piece=False,spikes=1,rings=1,radius=0.,
                        width=0.,extra=0,ring_gap=0.,linger=groundtrail.linger(e)))
    return out


LOCK_HELPERS = """
CottLockActive = CottNotes()
CottLockN = CottNotes()
function CottLockState(s)
  return s.m_Actor:GetTransformRow(79).x
end
function CottLockEnter(s)
  if CottLockState(s) < 0.5 or CottLockState(s) > 1.5 then return end
  local L = s.m_ProjectileLauncherBehaviour
  -- like the game's specials: only with a full special meter (else back to plain blocking)
  if not s.m_SpecialAttackChargeUpBehaviour:IsChargedUp() then
    CottLauncher(L, 12, 0)
    return
  end
  CottLauncher(L, 10, 0)
  CottLauncher(L, 11, 0)
  CottLockActive[s] = true
  CottAimOn(s)
  L:ActivateTargeting(true)
end
function CottLockStop(s)
  local L = s.m_ProjectileLauncherBehaviour
  s.m_TargetingBehaviour:SetMaxTargetingTurnRate(-1000999)
  L:ActivateTargeting(false)
  CottLauncher(L, 11, 0)
  CottLauncher(L, 13, 0)
  CottAimOff(s)
  CottLockActive[s] = nil
  CottLockN[s] = nil
end
function CottLockLeave(s)
  if CottLockActive[s] and CottLockState(s) < 1.5 then CottLockStop(s) end
end
function CottLockCursorOn(s)
  if CottLockState(s) > 0.5 and CottLockState(s) < 1.5 then CottCursorHide(s) end
end
function CottLockCursorOff(s)
  CottCursorShow(s)
end
function CottLockSpecial(s, most)
  if not CottLockActive[s] or CottLockState(s) < 1.5 then return end
  local L = s.m_ProjectileLauncherBehaviour
  local T = s.m_TargetingBehaviour
  local n = 0
  for k = 1, most do
    if L:HasTargetedNumOfObjects(k) then n = k end
  end
  -- each lock's enemy (the runtime sets the target to lock i), then targeting off: with it on, the game's own
  -- FireProjectile would fire at every lock on each call
  local list = {}
  for i = 0, n - 1 do
    T:SetMaxTargetingTurnRate(-(1000000 + i))
    local t = T:GetTarget()
    if CottValid(t) then table.insert(list, t) end
  end
  T:SetMaxTargetingTurnRate(-1000999)
  L:ActivateTargeting(false)
  -- and aiming off at once: while it is on, every shot flies to the cursor instead of its target
  CottAimOffNow(s)
  CottLauncher(L, 11, 0)
  CottLockN[s] = list
end
function CottLockEnd(s)
  if CottLockActive[s] then CottLockStop(s) end
end
function CottLockAim(s, k)
  local list = CottLockN[s]
  if list == nil or table.getn(list) == 0 then return end
  s.m_TargetingBehaviour:SetTarget(list[math.mod(k, table.getn(list)) + 1])
end
function CottLockRun(s, units, fire)
  local list = CottLockN[s]
  if list == nil or table.getn(list) == 0 then fire() return end
  for k = 0, units - 1 do
    CottLockAim(s, k)
    fire()
  end
end
"""


def _lock_on(bank,mapping,locks):
    """Lock phase events on the private block-idle blocks, the special's start / end on its titan block."""
    edits = {}
    for key,units in locks.items():
        table = mapping[key]
        for src in LOCK_TITAN:
            edits[table[src]] = ("CottLockEnter(self)","CottLockLeave(self)")
        for src in LOCK_RIDER:
            edits[table[src]] = ("CottLockCursorOn(self)","CottLockCursorOff(self)")
        edits[table[LOCK_SPECIAL]] = (f"CottLockSpecial(self,{units})","CottLockEnd(self)")
    records = list(bfig.parse(bank).walk())
    data = bytearray(bank)
    for i in sorted(edits,reverse=True):
        r = records[i-1]
        _,a,b = next(s for s in r.sections if s[0]==bfig.ANIM)
        data[a:b] = _timed_script(data[a:b],*edits[i],first=True)
    return bytes(data)


def lockon_text(project):
    """<mod>/cott/lockon.txt for the runtime: '<species> <locks allowed> <1: the special tap that starts the lock
    phase locks too>' per lock-on titan. With Guard aim the cursor is already on an enemy at that tap; without it, that
    tap only brings the cursor up (as the game's ranged titans)."""
    out = []
    for t in project.get("titans",[]):
        cfg = t.get("custom_rig")
        e = cfg and lock_key(cfg)
        if e:
            out.append(f"{identifier(t)} {lock_units(e)} {int(guard_aim(cfg))}\n")
    return "".join(out)


def guard_aim(cfg):
    """Guard aim is on and there is a guard attack to fire it. Guard walk and guard aim are exclusive (the user's
    choice: the stick both walks and moves the reticle); with both saved on, the walk wins."""
    return (bool(cfg.get("guard_aim")) and not cfg.get("guard_walk")
            and "Guard" in actiontracks.actions(cfg))


# The game runs only the first 33 events of an animation section and silently skips the rest (measured in game,
# RESEARCH 50).
MAX_EVENTS = 33
WARNINGS = []       # of the last compile_species: animations with more events than that


def _crowded(bank,mapping,names):
    """Messages for the custom titans' animations whose last events the game won't run."""
    records = list(bfig.parse(bank).walk())
    out = []
    for key,name in names.items():
        for dst in sorted(set(mapping[key].values())):
            r = records[dst-1]
            for kind,a,b in r.sections:
                if kind==bfig.ANIM and b-a>16:
                    n = int(struct.unpack_from(">f",bank,a+8)[0])
                    if n>MAX_EVENTS:
                        out.append(f"{name}: {r.parent.name} has {n} events, the game runs only {MAX_EVENTS} - the "
                                   f"last {n-MAX_EVENTS} (effects and sounds first) won't happen. Use fewer keys "
                                   "in that attack.")
    return out


def _timed_script(section,on,off,first=False):
    """Add a whole-node script event (on at entry, off at exit) to an ANIM section: last, or before every other
    script (`first`: never lost to MAX_EVENTS, and run before the keys at frame 0)."""
    def script(text):
        return _string(text+(" " if len(text)%4==0 else ""))
    section = bytearray(section)
    if struct.unpack_from(">I",section,4)[0]==0:
        section = bytearray(S(">IIfI",bfig.ANIM,0,0.,0))
    event = S(">Iff",0xae6d7c53,0.,-1.)+script(on)+script(off)+bytes(4)
    at = len(section)-4
    if first:
        script_at = section.find(S(">I",0xae6d7c53),12)
        at = script_at if script_at>=0 else at
    section[at:at] = event
    count = struct.unpack_from(">f",section,8)[0]+1
    struct.pack_into(">If",section,4,len(section)-8,count)
    return bytes(section)


def _guard_aim(bank,mapping,keys):
    """Section sizes only live in the sections, so each ANIM can be spliced on its own (back to front)."""
    edits = {}
    for key in keys:
        table = mapping[key]
        for src in GUARD_AIM_TITAN:
            if src in table:
                edits[table[src]] = _AIM
        for src in GUARD_AIM_RIDER:
            if src in table:
                edits[table[src]] = _CURSOR
        if GUARD_AIM_NODE in table:
            edits[table[GUARD_AIM_NODE]] = _AIM_ATTACK
    records = list(bfig.parse(bank).walk())
    data = bytearray(bank)
    for i in sorted(edits,reverse=True):
        r = records[i-1]
        _,a,b = next(s for s in r.sections if s[0]==bfig.ANIM)
        data[a:b] = _timed_script(data[a:b],*edits[i])
    return bytes(data)


def compile_species(gd, project, repl):
    records = [t for t in project.get("titans",[]) if t.get("custom_rig")]
    if not records:
        return ""
    WARNINGS.clear()
    path = next(k for k in repl if k.lower()==species.TREE)
    chains = {}
    for t in records:
        cfg = t["custom_rig"]
        if cfg.get("infinite") or len(cfg["combo"])>3:
            chains[identifier(t)] = (len(cfg["combo"]),bool(cfg.get("infinite")))
    phased = [identifier(t) for t in records if beam_start(t["custom_rig"])]
    guards = [identifier(t) for t in records if "Guard" in actiontracks.actions(t["custom_rig"])]
    walks = [identifier(t) for t in records if t["custom_rig"].get("guard_walk")]
    stock = repl[path]
    rolls = [identifier(t) for t in records if roll.forced(t["custom_rig"])]
    graphs = {identifier(t): t["custom_rig"] for t in records if behavior.active(t["custom_rig"])}
    steps = {key: behavior.steps(cfg) for key,cfg in graphs.items()}
    leaves = [key for key,cfg in graphs.items() if behavior.uses(cfg,"guard")]
    constant = [identifier(t) for t in records if passive.effects(t["custom_rig"])]
    bank, mapping = species.expand(repl[path],[identifier(t) for t in records],chains,phased,guards,walks,rolls,steps,
                                   leaves,constant)
    base = gd.template_package(BASE).replace("\\","/")
    pkg = next((p for p in repl if p.replace("\\","/").lower()==base.lower()),base)
    root = p3d.load(repl.get(pkg) or gd.read(pkg))
    # Spike already loads this standalone FX bank before the character.
    # Keep foreign resources out of the remastered character package.
    fx_path = gd.hashdict[0]["fx/cha_fx_ratsicle_jack_fximpact_punch_grey_star.p3d"]
    fx_path = next((p for p in repl if p.replace("\\","/").lower()==fx_path.replace("\\","/").lower()),fx_path)
    foreign = []
    locks = {}
    crash = titanparts.rider(gd)
    from . import tiny
    turns = rig.Rig()
    turns.names = ["Motion_Root"]
    tiny.read_tracks(turns,[a for a in p3d.load(gd.read(gd.template_package("Strong"))).children
                            if a.id==fx.ANIM and fx.chunk_name(a).startswith("PTRN_strong_turn_")])
    for t in records:
        cfg,key = copy.deepcopy(t["custom_rig"]),identifier(t)
        model = titansize.load(cfg)
        upgrade(cfg,model)
        actiontracks.migrate_moves(cfg)
        cfg.setdefault("boxes",[])
        anchors = {}
        if len(passive.effects(cfg))>passive.LIMIT:
            raise ValueError(f"A titan can have up to {passive.LIMIT} passive effects")
        cfg["effects"][passive.SLOT] = [dict(item,frame=0) for item in passive.effects(cfg)]
        for items in cfg["effects"].values():
            for item in items:
                if item["joint"] not in model.names:
                    raise ValueError("Invalid effect or attachment bone")
            items[:] = [dict(titanparts.placed(item,model),_vfx=True) for item in items]
        lock = lock_key(cfg)
        if lock:
            lock["_lock"] = lock_units(lock)
            locks[key] = lock["_lock"]
        cfg["_fire"] = {name:f"Fire{key}(self,{i})".encode() for i,name in enumerate(shots(cfg),1)}
        # Each Projectile key fires with its own settings (shot_script's table, same order).
        cfg["_fire"].update({id(e):f"Fire{key}(self,{len(shots(cfg))+i})".encode()
                             for i,e in enumerate(shot_events(cfg),1)})
        if roll.forced(cfg):
            roll.migrate(cfg,model)
            cfg["_rounds"] = roll.rounds(cfg)
            for item in cfg["effects"][roll.ACTION]:
                item["_whole"] = roll.whole(item,duration(cfg,roll.ACTION))
        if "animation_keys" in cfg:
            cfg["_plans"] = {}
            cfg["_rides"] = {}
            for i,slot in enumerate(actiontracks.actions(cfg)):
                frames = duration(cfg,slot)
                if slot in ("Special",roll.ACTION) and roll.rolls(cfg):
                    cfg["_rides"][slot] = roll.ride(cfg,model,slot,frames)
                    if cfg["_rides"][slot][1]:
                        titanparts.load_clip(gd,crash,cfg["_rides"][slot][1]["clip"])
                clip = actiontracks.bake(cfg,model,slot,frames)
                if slot.startswith("Swipe "):
                    cfg["combo"][i]["clip"] = clip
                else:
                    cfg["actions"][slot] = clip
                if slot=="Special":
                    continue
                plan = dict(boxes=cfg["boxes"],_first_special=len(cfg["boxes"]),
                            special_events=actiontracks.attacks(cfg,slot),
                            timeline_frames={"Special":frames},_fire=cfg["_fire"],
                            _ordinary=native_frames(cfg,slot),_armor=actiontracks.armored(cfg,slot))
                added,shapes,plan["_contacts"] = special_plan(plan,export=True)
                cfg["boxes"].extend(shapes)
                cfg["effects"][slot].extend(added)
                cfg["_plans"][slot] = plan
        # Sound keys: their events per action; the rules and lines are titanvoice.build's (core).
        titansfx.migrate(cfg)
        cfg["_sounds"] = titansfx.plan(cfg)[0]
        cfg["_armor"] = actiontracks.armored(cfg,"Special")
        visuals,volumes,cfg["_contacts"] = special_plan(cfg,export=True)
        if walking_windows(cfg):
            cfg["_walking_blend"] = _walking_blend(gd)
        # Ground trails: the stock Ratcicle / Magmadon FloorEffect records are the templates.
        stock_nodes = list(bfig.parse(bank).walk())
        cfg["_floor"] = groundtrail.templates(bank,stock_nodes,mapping[None])
        # Ground radius: Spike's ring record is the template (groundradius).
        cfg["_radial"] = groundradius.templates(bank,stock_nodes,mapping[None])
        trail_fx = {name for slot in actiontracks.actions(cfg) for e in actiontracks.attacks(cfg,slot)
                    if e["mode"] in FLOOR_MODES for name in floor_names(e,cfg)}
        for name in sorted(trail_fx):
            if name not in effects(gd):
                raise ValueError(f"Unknown ground trail effect {name}")
            idx = effect_index(gd,name)
            if idx[fx.COMPOSITE,name][0]!=base.rsplit("/",1)[-1].split(".")[0]:
                foreign.extend(c for _,c in idx.values())
        trail_keys = [e for slot in actiontracks.actions(cfg) for e in actiontracks.attacks(cfg,slot)
                      if e["mode"] in FLOOR_MODES and groundtrail.restyled(e)]
        for n,e in enumerate(trail_keys):
            local,shared = _trail_copies(gd,base,e,f"_{key[5:]}_g{n}",cfg)
            root.children.extend(local)
            foreign.extend(shared)
        cfg["_first_special"] = len(cfg["boxes"])
        cfg["boxes"].extend(volumes)
        cfg["effects"].setdefault("Special",[]).extend(visuals)
        if cfg["mask"]["preset"]!="None":
            target = root.children if cfg["mask"]["preset"] in ("Spike","Uploaded") else foreign
            target.extend(titanparts.mask_chunks(gd,cfg["mask"],key,model))
        constant = cfg["effects"].pop(passive.SLOT)
        cfg["effects"][passive.SLOT] = constant         # last: the other effects keep their numbers
        for i,item in enumerate(x for items in cfg["effects"].values() for x in items):
            if item["joint"] not in model.names or item["name"] not in effects(gd):
                raise ValueError("Invalid effect or attachment bone")
            idx = effect_index(gd,item["name"])
            # Use original billboard groups, never renamed copies or whole
            # donor character packages. Share dependencies between stages.
            source = idx[fx.COMPOSITE,item["name"]][0]
            local = source==base.rsplit("/",1)[-1].split(".")[0]
            if not local:
                foreign.extend(c for _,c in idx.values())
            length = None if item.get("_whole") else item.get("active")
            if length:
                item["end"] = item["frame"]+length
            # Keep animated effects attached to the selected joint.
            animated = (fx.ANIM,"PTRN_"+item["name"]) in idx
            if (length or item.get("_whole")) and animated:
                item["attached"] = True
            if item.get("_vfx") and any(item.get("rotation",())):
                # The fight event can ignore rotation when following a joint.
                # Apply the preview transform exactly once in the skeleton.
                anchor = (item["joint"],tuple(item["center"]),tuple(item["rotation"]))
                if anchor not in anchors:
                    name = f"CottVfx_{i}"
                    while name in model.names:
                        name += "_"
                    anchors[anchor] = (name,model.names.index(item["joint"]),
                                       titanparts.matrix(dict(item,scale=1)))
                item.update(joint=anchors[anchor][0],rotation=[0.,0.,0.],center=[0.,0.,0.],attached=True)
            if any(item is c for c in constant):
                name = item["name"]+f"_{key[5:]}_{i}"
                foreign.extend(c for (kind,_),(_,c) in idx.items() if kind in (fx.TEXTURE,fx.SHADER))
                foreign.extend(passive.copies(idx,item["name"],name[len(item["name"]):],item.get("color"),item["scale"]))
                item.update(name=name,scale=1.,attached=True)
                continue
            if item.get("beam") and beams.private(item["name"],item.get("color")):
                name,front,back = beams.build(idx,item["name"],f"_{key[5:]}_{i}",item.get("color"))
                item["name"] = name
                (root.children if local else foreign).extend(front+back)
                continue
            if item.get("painted"):
                name = item["name"]+f"_{key[5:]}_{i}"
                parts = passive.painted(idx,item["name"],name[len(item["name"]):],item["color"],item["painted"]=="filters")
                if not parts:
                    item["_empty"] = True
                    continue
                _align_emitters(parts)
                (root.children if local else foreign).extend(parts)
                item["name"] = name
                continue
            particles = item.get("_vfx") and any(idx[k][1].find_all(0x15900)
                                       for k in fx.effect_closure(idx,item["name"]))
            if item.get("color") or particles:
                suffix = f"_{key[5:]}_{i}"
                name,front,back = fx.effect_copy(idx,item["name"],suffix,
                                                 colour=item.get("color"),share=(fx.BILLBOARD,))
                # A tint still needs a private copy. The composite's skeleton
                # and controller target share its own name, unlike part names.
                for part in back:
                    if part.id==fx.COMPOSITE:
                        fx._rename(part,{item["name"]:name})
                if particles:
                    _align_emitters(back)
                if length:
                    _fade_particles(back,length)
                for (kind,track),(_,chunk) in idx.items():
                    if kind==fx.ANIM and track.startswith(("PVIS_","VRTX_")):
                        private = copy.deepcopy(chunk)
                        fx._pad_rename(private,track,track+suffix)
                        front.append(private)
                item["name"] = name
                target = root.children if local else foreign
                target.extend(front+back)
        height,size = titansize.stars(cfg)
        cfg["_stars"] = STAR_EFFECT,height
        if abs(size-1)>1e-3:
            cfg["_stars"] = STAR_EFFECT+"_"+key[5:],height
            foreign.extend(c for _,c in effect_index(gd,STAR_EFFECT).values())
            foreign.extend(star_effect(gd,cfg["_stars"][0],size))
        for items in cfg["effects"].values():
            items[:] = [item for item in items if not item.get("_empty")]
        bank, animations = _bind(bank,mapping[key],cfg,key,model,gd.read("fighttrees/bear.bfig"),crash,mapping[None],turns)
        chunks = model_chunks(gd,model,key,cfg["boxes"],anchors.values(),cfg)
        if tattoo.active(cfg):
            # Palettes come before the texture and model that use them, as in the game's packages.
            root.children[:0] = tattoo.apply(gd,chunks,key,model.image,cfg["tattoos"],BASE)
        root.children.extend(animations + chunks)
    bank = _split_effort(bank,stock,mapping,[identifier(t) for t in records])
    bank = _split_roars(bank,mapping,[identifier(t) for t in records])
    aims = [identifier(t) for t in records if guard_aim(t["custom_rig"])]
    if aims:
        bank = _guard_aim(bank,mapping,aims)
    if locks:
        bank = _lock_on(bank,mapping,locks)
    own_blocks = {identifier(t): t["custom_rig"] for t in records if blocking.changed(t["custom_rig"])}
    if any(roll.rolls(t["custom_rig"]) for t in records):
        repl[titans.SCRIPT] = titans.add_lua_helpers(repl[titans.SCRIPT],roll.helpers(bool(own_blocks)))
    if aims or locks:
        repl[titans.SCRIPT] = titans.add_lua_helpers(repl[titans.SCRIPT],_AIM_HELPERS+(LOCK_HELPERS if locks else ""))
    bank = _stars(repl,bank,mapping,[identifier(t) for t in records])
    if own_blocks:
        bank = _blocking(repl,bank,mapping,own_blocks)
    bfig.parse(bank)
    if foreign:
        fx_root = p3d.load(repl.get(fx_path) or gd.read(fx_path))
        titanparts.insert_visuals(fx_root,foreign)
        repl[fx_path] = p3d.dump(fx_root)
    repl[path],repl[pkg] = bank,p3d.dump(root)
    WARNINGS[:] = [w for w in dict.fromkeys(WARNINGS) if w.startswith("The clip ")]+_crowded(bank,mapping,{identifier(t):t["name"].split(":")[-1] for t in records})
    return species.runtime_text(mapping)
