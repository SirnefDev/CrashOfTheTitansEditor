"""Editable action tracks. All intervals are half-open, in 30 Hz frames."""
import numpy as np
from . import rig


FADE_FRAMES = 6  # 0.2 seconds at 30 Hz


def stride(cfg,clip,distance=None):
    """Scale an authored step to the combo's editable forward distance."""
    path = cfg.get("stride_samples",{}).get(clip)
    if not path or path[-1]<=0:
        return None
    scale = 1. if distance is None else distance/path[-1]
    return tuple(value*scale for value in path)


CURVES = ("Smooth","Linear","Ease in","Ease out")


def moves(cfg,action):
    """Move keys: the titan travels `distance` units forward (negative = back) over each key."""
    return cfg.setdefault("move_keys",{}).setdefault(action,[])


ARMOR = "Anti-Interrupt"


def armor(cfg,action):
    """Anti-Interrupt keys: hits still take health, but nothing interrupts the titan's attack while one lasts. A bank of
    their own: attack_events decide when an attack may end, and these must not change its timing."""
    return cfg.setdefault("armor_keys",{}).setdefault(action,[])


def armored(cfg,action):
    """[(first frame, end)] of the action's Anti-Interrupt keys, touching ones joined."""
    out = []
    for a,b in sorted((k["frame"],k["frame"]+k["active"]) for k in cfg.get("armor_keys",{}).get(action,[])):
        if out and a<=out[-1][1]:
            out[-1] = out[-1][0],max(b,out[-1][1])
        else:
            out.append((a,b))
    return out


def ease(key,u):
    u = np.clip(u,0.,1.)
    profile = key.get("profile")
    if key.get("curve")=="Authored" and profile:
        return np.interp(u,np.linspace(0,1,len(profile)),profile)
    curve = key.get("curve","Smooth")
    if curve=="Linear":
        return u
    if curve=="Ease in":
        return u*u
    if curve=="Ease out":
        return 1-(1-u)**2
    return u*u*(3-2*u)


def travel(cfg,action,frames=None):
    """Forward travel per frame from the action's Move keys, or None without keys.
    A key reaches its full distance on its last frame."""
    keys = cfg.get("move_keys",{}).get(action)
    if not keys:
        return None
    if frames is None:
        from . import customtitan as ct
        frames = ct.duration(cfg,action)
    f = np.arange(frames,dtype=float)
    total = np.zeros(frames)
    for k in keys:
        total += k["distance"]*ease(k,(f-k["frame"])/max(1,k["active"]-1))
    return tuple(round(float(v),5) for v in total)


def migrate_moves(cfg):
    """Turn the old per-step Forward number (and authored strides) into Move keys once."""
    from . import customtitan as ct
    bank = cfg.setdefault("move_keys",{})
    paths = cfg.get("stride_samples",{})
    for i,action in enumerate(actions(cfg)):
        step = cfg["combo"][i] if action.startswith("Swipe ") else None
        forward = step.pop("forward",None) if step else None
        if action in bank:
            continue
        frames = ct.duration(cfg,action)
        clips = [k["clip"] for k in cfg.get("animation_keys",{}).get(action,[])]
        clips.append(step["clip"] if step else cfg["actions"].get(action))
        path = next((paths[c] for c in clips if c in paths),None)
        keys = bank[action] = []
        rows = cfg.setdefault("timeline_rows",{}).get(action,3)
        row = rows
        if action=="Special":
            continue
        if path and path[-1]>0:
            distance = path[-1] if forward is None else forward
            if distance>0:
                keys.append(dict(mode="Move",frame=0,active=frames,distance=float(distance),curve="Authored",
                                 profile=[round(v/path[-1],5) for v in path],row=row))
        elif step and forward:
            keys.append(dict(mode="Move",frame=0,active=min(17,frames),distance=float(forward),
                             curve="Smooth",row=row))
        if keys:
            cfg["timeline_rows"][action] = rows+1


def opacity(age,length):
    if age<0 or age>=length:
        return 0.
    return min(1.,(length-age)/min(length,FADE_FRAMES))


def emission(times,rates,length):
    """Fit a burst to the key and taper emission over its last six frames."""
    live = np.flatnonzero(rates>0)
    if not len(live):
        return times,rates
    last = live[-1]
    sustain = max(0,length-FADE_FRAMES)
    frames = np.arange(length+1)
    source = frames*float(times[last])/max(1,sustain)
    values = np.interp(source,times[:last+1],rates[:last+1])
    values *= np.minimum(1.,(length-frames)/min(length,FADE_FRAMES))
    return frames,values


GUARD = "Guard"
# Per-action banks a timeline owns (combo steps, Heavy, Special, Guard).
BANKS = ("effects","timeline_frames","animation_keys","attack_events","timeline_rows","move_keys","sound_keys",
         "armor_keys")


def actions(cfg):
    """Exported timelines. The guard attack only once it is turned on (its timeline is kept while off)."""
    out = [f"Swipe {i+1}" for i in range(len(cfg["combo"]))]+["Heavy","Special"]
    if cfg.get("guard_attack") and GUARD in cfg.get("animation_keys",{}):
        out.append(GUARD)
    from . import roll
    if roll.forced(cfg):
        out.append(roll.ACTION)
    return out


def guard_clip(model):
    """The model's own guard attack clip ("GuardAttack", "PTRN_x_guard_attack", ...), or None."""
    if model is None:
        return None
    flat = lambda name:"".join(c for c in name.casefold() if c.isalnum())
    return next((c for c in model.clips if flat(c).endswith("guardattack")),None)


def guard_walk_clip(model):
    """The model's own guard walk clip ("GuardWalk", ...), or None."""
    flat = lambda name:"".join(c for c in name.casefold() if c.isalnum())
    return next((c for c in model.clips if flat(c).endswith("guardwalk")),None)


def migrate_guard(cfg,model=None):
    """The guard attack's timeline (Scorporilla's jab out of a block). It plays the model's own guard attack
    clip when it has one, with combo step 1's keys fitted to that clip's length; otherwise it starts as a
    copy of combo step 1."""
    import copy
    cfg.setdefault("guard_attack",False)
    clip = guard_clip(model)
    keys = cfg.get("animation_keys",{}).get(GUARD)
    if keys is not None:
        # Seeded from combo step 1 before the model's clip was used (never turned on, animation untouched).
        legacy = cfg.get("guard_seed","swipe" if [k["clip"] for k in keys]==[cfg["combo"][0]["clip"]] else None)
        if not (clip and legacy=="swipe" and not cfg["guard_attack"]
                and [k["clip"] for k in keys]==[cfg["combo"][0]["clip"]]):
            return
    for bank in BANKS:
        data = cfg.setdefault(bank,{})
        if "Swipe 1" in data:
            data[GUARD] = copy.deepcopy(data["Swipe 1"])
    from . import customtitan as ct
    frames = ct.duration(cfg,"Swipe 1")
    cfg["timeline_frames"][GUARD] = frames
    cfg["actions"][GUARD] = cfg["combo"][0]["clip"]
    for bank in ("effects","attack_events","move_keys","sound_keys","armor_keys"):
        cfg.setdefault(bank,{}).setdefault(GUARD,[])
    cfg.setdefault("timeline_rows",{}).setdefault(GUARD,3)
    cfg["guard_seed"] = "swipe"
    if clip:
        length = max(2,round(model.duration(clip)*30)+1)
        ratio = length/frames
        for k in keys_of(cfg,GUARD):
            k["frame"] = min(length-1,round(k["frame"]*ratio))
            if "active" in k:
                k["active"] = max(1,min(length-k["frame"],round(k["active"]*ratio)))
        cfg["animation_keys"][GUARD] = [dict(frame=0,active=length,clip=clip,loop=False,row=0)]
        cfg["timeline_frames"][GUARD] = length
        cfg["actions"][GUARD] = clip
        cfg["guard_seed"] = "clip"


def keys_of(cfg,action):
    return (attacks(cfg,action)+cfg["effects"].get(action,[])+cfg.get("move_keys",{}).get(action,[])+
            cfg.get("sound_keys",{}).get(action,[])+cfg.get("armor_keys",{}).get(action,[]))


def attacks(cfg,action):
    if action=="Special":
        return cfg["special_events"]
    return cfg.get("attack_events",{}).get(action,[])


def sounds(cfg,action):
    """Sound keys (titansfx): a sound at a frame."""
    return cfg.setdefault("sound_keys",{}).setdefault(action,[])


def keys(cfg,action):
    return (cfg["animation_keys"][action]+attacks(cfg,action)+cfg["effects"][action]+moves(cfg,action)+
            sounds(cfg,action)+armor(cfg,action))


def kind(key):
    if "clip" in key:
        return "Animation"
    return key.get("mode","VFX")


def migrate(cfg,model=None):
    from . import customtitan as ct
    import copy
    for i,action in enumerate(actions(cfg)):
        step = cfg["combo"][i] if i<len(cfg["combo"]) else None
        clip = step["clip"] if step else cfg["actions"][action]
        frames = ct.duration(cfg,action)
        cfg.setdefault("animation_keys",{}).setdefault(action,[
            dict(frame=0,active=frames,clip=clip,loop=False,row=0)])
        cfg.setdefault("timeline_rows",{}).setdefault(action,3)
        bank = cfg.setdefault("attack_events",{})
        if action!="Special" and action not in bank:
            shot = step and step.get("projectile")
            event = ct.special_key(cfg,"Projectile" if shot else "Hitbox")
            event.update(frame=min(frames-1,14 if step else 22),active=6 if step else 16)
            if shot:
                event["projectile"] = shot
            else:
                index = step["hit"] if step else cfg["hits"]["Heavy"]
                event["volume"] = copy.deepcopy(cfg["boxes"][index])
            bank[action] = [event]
        for e in attacks(cfg,action):
            e.setdefault("row",1)
            ct.migrate_shot(e)
        for e in cfg["effects"].setdefault(action,[]):
            e.setdefault("row",2)
            e.setdefault("rotation",[0.,0.,0.])
            e.setdefault("active",max(1,round(e.get("end",frames)-e["frame"])))
    migrate_moves(cfg)
    from . import titansfx
    titansfx.migrate(cfg)
    migrate_guard(cfg,model)
    from . import roll
    roll.migrate(cfg,model)


def free(animations,key,start,length):
    return all(other is key or start>=other["frame"]+other["active"] or
               start+length<=other["frame"] for other in animations)


def validate(cfg,action,frames):
    animations = cfg["animation_keys"][action]
    for e in keys(cfg,action):
        if not 0<=e["frame"]<frames:
            raise ValueError(f"{action} has a key outside its timeline.")
        if kind(e)=="VFX" and not 1<=e["active"]<=frames-e["frame"]:
            raise ValueError(f"Keep the effect inside the {action} timeline.")
        if kind(e)=="Move" and not 1<=e["active"]<=frames-e["frame"]:
            raise ValueError(f"Keep the move inside the {action} timeline.")
        if kind(e)==ARMOR and not 1<=e["active"]<=frames-e["frame"]:
            raise ValueError(f"Keep the {ARMOR} key inside the {action} timeline.")
        if kind(e)=="Animation":
            if e["active"]<1 or e["frame"]+e["active"]>frames:
                raise ValueError(f"Shorten the animation in {action} or extend the timeline.")
            if not free(animations,e,e["frame"],e["active"]):
                raise ValueError(f"Animation keys overlap in {action}.")
        if kind(e)=="Projectile" and not e.get("projectile"):
            raise ValueError(f"Choose a projectile for {action}.")


def pose_at(cfg,model,action,frame):
    clip = cfg["actions"]["Idle"]
    elapsed = frame
    for e in cfg["animation_keys"][action]:
        if e["frame"]<=frame<e["frame"]+e["active"]:
            clip = e["clip"]
            elapsed = frame-e["frame"]
            if not e["loop"]:
                return clip,model.duration(clip)*min(1,elapsed/max(1,e["active"]-1))
            elapsed *= e.get("speed",1.)
            break
    return clip,(elapsed/30)%max(.001,model.duration(clip))


# A one-shot key stretches its clip over the key, so its speed is its length. A looping
# key plays at "speed" times the clip's own rate.
def speed(model,key):
    if key["loop"]:
        return key.get("speed",1.)
    return model.duration(key["clip"])*30/max(1,key["active"]-1)


def length_for(model,key,value):
    return max(2,round(model.duration(key["clip"])*30/value)+1)


def retime(cfg,action,factor):
    """Play the whole timeline factor times faster: every key, gap and the length."""
    from . import customtitan as ct
    at = lambda frame:round(frame/factor)
    frames = max(1,at(ct.duration(cfg,action)))
    for k in keys(cfg,action):
        start,end = at(k["frame"]),at(k["frame"]+k.get("active",1))
        k["frame"] = min(start,frames-1)
        if "active" in k:
            k["active"] = max(1,min(end,frames)-k["frame"])
        if kind(k)=="Ground Trail":
            k["interval"] = max(3,round(k["interval"]/factor))
        if kind(k)=="Animation":
            k["timed"] = True
            if k["loop"]:
                k["speed"] = k.get("speed",1.)*factor
    cfg["timeline_frames"][action] = frames
    return frames


def bake(cfg,model,action,frames):
    """Sample the same clip clock as preview before generating titan and rider tracks."""
    validate(cfg,action,frames)
    animations = cfg["animation_keys"][action]
    only = animations[0] if len(animations)==1 else None
    # The game plays a lone clip at its own rate. A key whose speed was set ("timed") is
    # baked unless that rate already fits, so the game matches the preview.
    if (only and only["active"]==frames and not only["loop"]
            and (not only.get("timed") or abs(model.duration(only["clip"])*30-(frames-1))<.5)):
        return only["clip"]
    samples = [pose_at(cfg,model,action,f) for f in range(frames)]
    channels = set().union(*(model.clips[clip] for clip in {c for c,t in samples}))
    times = np.arange(frames)/30
    tracks = {}
    for bone,path in channels:
        rest = model.rest[bone]
        default = rig.quaternion(rest) if path=="rotation" else rest[:3,3]
        values = []
        for clip,t in samples:
            track = model.clips[clip].get((bone,path))
            values.append(rig.sample(track,t) if track is not None else default)
        tracks[bone,path] = times,np.array(values)
    name = "@timeline/"+action
    model.clips[name] = tracks
    # Keep the step's authored forward travel (combo "forward") on the baked clip.
    paths = cfg.get("stride_samples",{})
    source = next((k["clip"] for k in animations if k["clip"] in paths),None)
    if source:
        paths[name] = paths[source]
    return name
