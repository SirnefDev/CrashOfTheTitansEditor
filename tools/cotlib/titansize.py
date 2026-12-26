"""Size of a fully custom titan: the model's scale, the physics body and the hurtboxes. RESEARCH section 62.

cfg["scale"]      the model is scaled by this when it is loaded; cfg["glb"] stays as it was imported.
cfg["body"]       {"mode", "height", "width", "forward"}: the physics ellipsoid (walls, floors, other characters).
cfg["stars"]      {"size", "height", "row_size", "row_height"}: the ring of stars over its head while it is stunned, and
                  the row of stars that fills up while it is hit: a factor, and units up (minus: down), both on top of
                  where and how big they are over a body of its height.
cfg["hurtboxes"]  {"mode", "size", "parts": {bone: {"on", "length", "width", "offset"}}}: where the titan can be hit.
                  size / length / width multiply the shapes the mode gives; offsets are units along the titan's axes.

Modes: FIT measures the model, SPIKE keeps the volumes of the game's Spike (times the scale), CUSTOM (body only) uses the
three numbers. Volumes hang on bones by name, so they follow the animation whatever their place in the tree.
"""
import base64
import copy
import hashlib
import json
import struct
import numpy as np
from . import p3d, rig

FIT, SPIKE, CUSTOM = "Fit to the model", "Spike's size", "Custom"
BODY_MODES, HURT_MODES = (FIT, SPIKE, CUSTOM), (FIT, SPIKE)
SCALES = .2, 5.
CRASH = 2.                          # Crash's height in units
SPIKE_BODY = dict(height=2.96, width=2.08, forward=0.)

VOLUMES, JOINT, GROUP, SPHERE, BOX, ELLIPSOID, NAME = (0x5000000, 0x5000001, 0x5000002, 0x5000003, 0x5000004,
                                                       0x5000006, 0x5000008)
ATTACKS, HURT, COLLECTS = 4, 8, 0x400       # flags at the end of a sphere / box
# Bones that get a hurtbox of their own; other bones count to the nearest of these above them.
LIMBS = ("Shoulder", "Elbow", "Wrist", "Hip", "Knee", "Ankle")
CORE = ("Pelvis", "Spine_1", "Head")
MAX_PARTS = 24
PART = dict(on=True, length=1., width=1., offset=[0., 0., 0.])
# Spike's top speed (stick all the way) and the speeds his walk and run clips are made for, in units / second. The walk is
# used up to WALK_TOP, the run above it.
WALK_SPEED, WALK_SPEEDS = 11.3, (2., 40.)
WALK_PACE, WALK_TOP, RUN_PACE = 4., 6.5, 11.3
# The stars over a stunned titan: the game shows them at this height and one size over every titan with Spike's fight tree.
STARS_HEIGHT = 2.75
STAR_SIZES, STAR_HEIGHTS = (.1, 5.), (-20., 20.)
ROW_WIDTH = 2.                      # of the row that fills up while a titan is hit, .5 units high


# -- settings -------------------------------------------------------------------------------------
def defaults(cfg, fit=False):
    """Titans made before these settings keep Spike's volumes until their mode is changed; new ones are fitted."""
    cfg.setdefault("scale", 1.)
    cfg.setdefault("walk_speed", WALK_SPEED)
    stars = cfg.setdefault("stars", {})
    stars.setdefault("size", 1.)
    stars.setdefault("height", 0.)
    stars.setdefault("row_size", 1.)
    stars.setdefault("row_height", 0.)
    body = cfg.setdefault("body", {})
    body.setdefault("mode", FIT if fit else SPIKE)
    for k, v in SPIKE_BODY.items():
        body.setdefault(k, v)
    hurt = cfg.setdefault("hurtboxes", {})
    hurt.setdefault("mode", FIT if fit else SPIKE)
    hurt.setdefault("size", 1.)
    hurt.setdefault("parts", {})


def scale_of(cfg):
    return float(cfg.get("scale", 1.))


def walk_speed(cfg):
    return float(np.clip(cfg.get("walk_speed", WALK_SPEED), *WALK_SPEEDS))


def gait(cfg):
    """(clip, pace) at top speed: which movement clip plays, and how fast (1 = as made). Bigger legs take longer steps."""
    speed = walk_speed(cfg) / scale_of(cfg)
    return ("Walk", speed / WALK_PACE) if speed <= WALK_TOP else ("Run", speed / RUN_PACE)


def movement(section, cfg):
    """Put the titan's speed into a copy of Spike's standing / walking / running blend (a fight-tree animation section, same
    length). Its motions are d6893967 [u32 n][clip][f32 speed the clip is made for, lowest, highest speed it is used at]:
    these grow with the titan, so its feet keep to the ground."""
    scale, speed = scale_of(cfg), walk_speed(cfg)
    if scale != 1:
        at = 0
        while (at := section.find(b"\xd6\x89\x39\x67", at)) >= 0:
            size = struct.unpack_from(">I", section, at + 4)[0]
            at += 8 + size + (-size) % 4
            speeds = struct.unpack_from(">3f", section, at)
            struct.pack_into(">3f", section, at, *(v * scale if v > .1 else v for v in speeds))
    if speed != WALK_SPEED:
        old = b"SetMaxSpeedForward( 11.3 )"
        at = section.find(old)
        if at >= 0:
            section[at:at + len(old)] = f"SetMaxSpeedForward({speed:6.2f})".encode()
    return section


def untouched(cfg):
    """Spike's own volumes at their own size: nothing to change."""
    hurt = cfg.get("hurtboxes", {})
    return (scale_of(cfg) == 1 and cfg.get("body", {}).get("mode", SPIKE) == SPIKE and
            hurt.get("mode", SPIKE) == SPIKE and hurt.get("size", 1.) == 1 and
            all(part(cfg, j) == PART for j in hurt.get("parts", {})))


def part(cfg, joint):
    return {**copy.deepcopy(PART), **cfg.get("hurtboxes", {}).get("parts", {}).get(joint, {})}


# -- the model's scale ----------------------------------------------------------------------------
def resize(model, factor):
    """Scale a rig in place: mesh, bones and every movement of its clips."""
    if factor == 1:
        return model
    model.positions = np.asarray(model.positions, float) * factor
    model.inverse = np.array(model.inverse, float)
    model.inverse[:, :3, 3] *= factor
    for i, m in enumerate(model.rest):
        model.rest[i] = m = np.array(m, float)
        m[:3, 3] *= factor
    for tracks in model.clips.values():
        for (bone, path), (times, values) in list(tracks.items()):
            if path == "translation":
                tracks[bone, path] = times, np.asarray(values, float) * factor
    for cached in ("_rest_axes", "_roll_tops", "_size_fit"):
        model.__dict__.pop(cached, None)
    return model


def load(cfg):
    """The titan's rig at its scale."""
    return resize(rig.load(base64.b64decode(cfg["glb"])), scale_of(cfg))


def store(cfg, model):
    """Write a changed rig back at the size it was imported in."""
    plain = copy.copy(model)
    plain.rest, plain.clips = list(model.rest), {n: dict(t) for n, t in model.clips.items()}
    cfg["glb"] = base64.b64encode(rig.glb(resize(plain, 1 / scale_of(cfg)))).decode()


def _times(values, factor):
    return [float(v) * factor for v in values]


def follow(cfg, factor):
    """The scale changed by `factor`: what is attached to the body goes along - hitboxes, beams, flames, blasts, effects,
    launch points, Move keys, the mask and Crash's seat. Ground trails and ground radiuses are made of pieces of a fixed
    size, so only their place moves."""
    def grow(d, *fields):
        for k in fields:
            if isinstance(d.get(k), (list, tuple)):
                d[k] = _times(d[k], factor)
            elif isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool):
                d[k] = float(d[k]) * factor
    seen = set()
    attacks = [e for keys in (cfg.get("attack_events", {}).values()) for e in keys] + list(cfg.get("special_events", ()))
    for e in attacks:
        if id(e) in seen:
            continue
        seen.add(id(e))
        grow(e, "center")
        if e["mode"] in ("Ground Trail", "Ground Radius"):
            continue
        if "volume" in e:
            grow(e["volume"], "center", "radius")
        if e["mode"] in ("Beam", "Flamethrower"):
            grow(e, "length")
        if e["mode"] in ("Flamethrower", "Growing AoE"):
            grow(e, "start_radius", "end_radius", "effect_scale")
    for box in cfg.get("boxes", ()):
        grow(box, "center", "radius")
    for keys in [*cfg.get("effects", {}).values(), cfg.get("passive_effects", ())]:
        for e in keys:
            grow(e, "center", "scale")
    for keys in cfg.get("move_keys", {}).values():
        for e in keys:
            grow(e, "distance")
    if "stars" in cfg:
        grow(cfg["stars"], "height", "row_height")
    if "mask" in cfg:
        grow(cfg["mask"], "center", "scale")
    if "rider" in cfg:
        grow(cfg["rider"], "center")
    for place in cfg.get("roll_rider", {}).values():
        if isinstance(place, dict):
            grow(place, "offset", "center")
    for p in cfg.get("hurtboxes", {}).get("parts", {}).values():
        grow(p, "offset")
    cfg["stride_samples"] = {k: tuple(_times(v, factor)) for k, v in cfg.get("stride_samples", {}).items()}


def rescale(cfg, model, scale, attached=True):
    """Set the titan's scale: the loaded model, its own body numbers and (attached) everything fixed to the body."""
    scale = float(np.clip(scale, *SCALES))
    factor = scale / scale_of(cfg)
    if factor == 1:
        return
    resize(model, factor)
    cfg["scale"] = scale
    for k in ("height", "width", "forward"):
        cfg["body"][k] *= factor
    if attached:
        follow(cfg, factor)


# -- measuring the model --------------------------------------------------------------------------
def _mapped(model):
    """The bone whose hurtbox each bone belongs to."""
    out = []
    for i, name in enumerate(model.names):
        p = model.parents[i]
        own = name in CORE or name.rsplit("_", 1)[0] in LIMBS
        out.append(i if own or p < 0 else out[p])
    return out


def _measure(model, idle):
    """(body, pieces) of the model: its physics body and {bone: (axes, half length, radius, centre)} in bone space."""
    names, parents = model.names, model.parents
    dominant = model.joints[np.arange(len(model.joints)), model.weights.argmax(1)]
    pos = model.skin(idle, 0)[0]
    height = float(np.percentile(pos[:, 1], 99.5))
    # The body's width leaves the arms out, as on the game's titans.
    arm = np.zeros(len(names), bool)
    for i, name in enumerate(names):
        arm[i] = name.startswith("Shoulder") or parents[i] >= 0 and arm[parents[i]]
    trunk = pos[~arm[dominant]] if (~arm[dominant]).any() else pos
    middle = float(np.median(trunk[:, 2]))
    radius = float(np.percentile(np.hypot(trunk[:, 0], trunk[:, 2] - middle), 85))
    height = max(height, .1)
    body = dict(height=height, width=2 * max(radius, .15 * height),
                forward=-.4 * middle if abs(middle) > .25 * height else 0.)

    owner = _mapped(model)
    pelvis = names.index("Pelvis") if "Pelvis" in names else 0
    owner = [pelvis if parents[o] < 0 or names[o] in ("Balance_Root", "Character_Root") else o for o in owner]
    # A tail or wings: long bones on the trunk that carry neither the head nor an arm get shapes of their own.
    carries = {pelvis}
    for i, name in enumerate(names):
        while i >= 0 and (name == "Head" or name.startswith("Shoulder") or i in carries):
            carries.add(i)
            i, name = parents[i], "Head"
    for i in range(len(names)):
        if i not in carries and owner[i] != i and names[owner[i]] in CORE[:2] and (dominant == i).sum() >= 8:
            if np.ptp(pos[dominant == i], axis=0).max() >= .2 * height:
                owner[i] = i
    owner = np.array(owner)
    pieces = {}
    for j in np.unique(owner[dominant]):
        points = model.positions[owner[dominant] == j]
        if len(points) < 4:
            continue
        points = points @ model.inverse[j][:3, :3].T + model.inverse[j][:3, 3]
        found = _shape(points)
        if found[1] > .02 * height:
            pieces[names[j]] = found
    order = sorted(pieces, key=lambda n: -pieces[n][1] * pieces[n][2] ** 2)[:MAX_PARTS]
    return body, {n: pieces[n] for n in names if n in order}


def _shape(points):
    """The longish round shape around some points: (axes as rows, half length, radius, centre)."""
    best = None
    _u, _s, principal = np.linalg.svd(points - points.mean(0), full_matrices=False)
    for axes in (np.eye(3), np.roll(np.eye(3), -1, 0), np.roll(np.eye(3), -2, 0), principal):
        axes = np.array(axes, float)
        if np.linalg.det(axes) < 0:
            axes[2] *= -1
        along = points @ axes.T
        lo, hi = np.percentile(along, 1, axis=0), np.percentile(along, 99, axis=0)
        half = np.maximum((hi - lo) / 2, 1e-3)
        radius = float(max(half[1:].mean(), .9 * half[1:].max()))
        size = half[0] * radius ** 2 * (1 + abs(half[1] - half[2]) / radius)
        if best is None or size < best[0] * .97:
            best = size, (axes, float(half[0]), radius, axes.T @ ((lo + hi) / 2))
    return best[1]


def measure(model, idle):
    cache = model.__dict__.setdefault("_size_fit", {})
    if idle not in cache:
        cache[idle] = _measure(model, idle)
    return cache[idle]


# -- what the titan gets --------------------------------------------------------------------------
def body(cfg, model):
    """The physics body in units: height, width, forward."""
    own = cfg.get("body", {})
    mode = own.get("mode", SPIKE)
    if mode == CUSTOM:
        return {k: float(own[k]) for k in SPIKE_BODY}
    if mode == FIT:
        return dict(measure(model, cfg["actions"]["Idle"])[0])
    return {k: v * scale_of(cfg) for k, v in SPIKE_BODY.items()}


def _name(chunk):
    return next((p3d.read_pstr(c.data, 0)[0] for c in chunk.children if c.id == NAME), "")


def _spike_shapes(volumes):
    """[(bone, chunk)] of every sphere / box / ellipsoid, in the tree's order."""
    out = []

    def walk(c, bone):
        if c.id == JOINT:
            bone = p3d.read_pstr(c.data, 0)[0]
        if c.id in (SPHERE, BOX, ELLIPSOID):
            out.append((bone, c))
        for child in c.children:
            walk(child, bone)
    walk(volumes, None)
    return out


def _flag(chunk):
    return struct.unpack_from("<I", chunk.data, 16 if chunk.id == SPHERE else 64 if chunk.id == BOX else 24)[0]


def spike_volumes(gd):
    if not hasattr(gd, "_spike_volumes"):
        gd._spike_volumes = p3d.load(gd.read(gd.template_package("Characters:Spike"))).find_all(VOLUMES)[0]
    return gd._spike_volumes


def pieces(cfg, model, volumes):
    """The hurtboxes: [{joint, axes (rows), length, width (half), center, on}] in bone space, with the user's changes.
    `volumes`: Spike's volume chunk."""
    hurt, scale = cfg.get("hurtboxes", {}), scale_of(cfg)
    if hurt.get("mode", SPIKE) == FIT:
        found = [dict(joint=j, axes=a, length=h, width=r, center=c)
                 for j, (a, h, r, c) in measure(model, cfg["actions"]["Idle"])[1].items()]
    else:
        found = []
        for joint, c in _spike_shapes(volumes):
            if joint not in model.names or c.id == ELLIPSOID or not _flag(c) & HURT:
                continue
            if c.id == SPHERE:
                x, y, z, r = struct.unpack_from("<4f", c.data)
                found.append(dict(joint=joint, axes=np.eye(3), length=r * scale, width=r * scale,
                                  center=np.array([x, y, z]) * scale, sphere=True))
            else:
                m = np.frombuffer(c.data[:64], "<f4").reshape(4, 4).astype(float)
                size = np.linalg.norm(m[:3, :3], axis=1)
                found.append(dict(joint=joint, axes=m[:3, :3] / size[:, None], length=size[0] * scale,
                                  width=size[1] * scale, center=m[3, :3] * scale))
    size = float(hurt.get("size", 1.))
    pose = model.pose()
    for p in found:
        own = part(cfg, p["joint"])
        turn = pose[model.names.index(p["joint"])][:3, :3]
        turn = turn / np.linalg.norm(turn, axis=0)
        p.update(on=bool(own["on"]), length=p["length"] * size * own["length"], width=p["width"] * size * own["width"],
                 center=np.asarray(p["center"], float) + turn.T @ np.array(own["offset"], float))
    return found


def _sphere(name, center, radius, flag):
    return p3d.Chunk(SPHERE, struct.pack("<4fI", *center, radius, flag), [p3d.Chunk(NAME, p3d.pack_pstr(name))])


def apply(volumes, cfg, model):
    """Put the titan's body and hurtboxes into (a private copy of) Spike's volume chunk."""
    if untouched(cfg):
        return
    scale, shape = scale_of(cfg), body(cfg, model)
    ratio = shape["height"] / SPIKE_BODY["height"]
    radius = shape["width"] / 2
    root = volumes.children[0]          # Motion_Root's joint
    joints, rest = {}, []
    for bone, c in _spike_shapes(volumes):
        c = copy.deepcopy(c)
        if c.id == ELLIPSOID:
            half = shape["height"] / 2
            c.data = struct.pack("<6f", 0, half, -shape["forward"], half, radius, radius) + c.data[24:]
            rest.append(c)
        elif _flag(c) & COLLECTS:
            x, y, z, r = struct.unpack_from("<4f", c.data)
            c.data = struct.pack("<4f", x * ratio, y * ratio, z * ratio - shape["forward"],
                                 r * max(ratio, radius / (SPIKE_BODY["width"] / 2))) + c.data[16:]
            rest.append(c)
        elif c.id == SPHERE and bone in model.names:
            # The fists and the slam are Spike's own attack volumes too: those stay, hurtboxes are written below.
            x, y, z, r = struct.unpack_from("<4f", c.data)
            joints.setdefault(bone, []).append(_sphere(_name(c), (x * scale, y * scale, z * scale), r * scale, ATTACKS))
    for p in pieces(cfg, model, volumes):
        if not p["on"]:
            continue
        flag = HURT | (0x10 if p["joint"] == "Spine_1" else 0)       # the trunk also takes interactions, as on Spike
        name = p["joint"] + "_AttackableShape"
        if p.get("sphere") and p["length"] == p["width"]:
            c = _sphere(name, p["center"], p["length"], flag)
        else:
            m = np.eye(4)
            m[:3, :3] = p["axes"] * np.array([p["length"], p["width"], p["width"]])[:, None]
            m[3, :3] = p["center"]
            c = p3d.Chunk(BOX, m.astype("<f4").tobytes() + struct.pack("<I", flag),
                          [p3d.Chunk(NAME, p3d.pack_pstr(name))])
        joints.setdefault(p["joint"], []).append(c)
    out = []
    for bone in sorted(joints, key=model.names.index):
        shapes = joints[bone]
        if len(shapes) > 1:
            shapes = [p3d.Chunk(GROUP, struct.pack("<I", len(shapes)), shapes)]
        out.append(p3d.Chunk(JOINT, p3d.pack_pstr(bone) +
                             model.rest[model.names.index(bone)].T.astype("<f4").tobytes(), shapes))
    group = root.children[0]
    group.children = out + rest
    group.data = struct.pack("<I", len(group.children))


# -- what else depends on the size ----------------------------------------------------------------
_bodies = {}


def body_of(cfg):
    """body() without a loaded model; the measurement is kept."""
    if cfg.get("body", {}).get("mode", SPIKE) != FIT:
        return body(cfg, None)
    key = hashlib.sha1(json.dumps([cfg["glb"], scale_of(cfg), cfg["actions"]["Idle"]]).encode()).hexdigest()
    if key not in _bodies:
        _bodies[key] = body(cfg, load(cfg))
    return dict(_bodies[key])


def stars(cfg, height=None):
    """(units above the ground, size) of the stars while the titan is stunned: over Spike's body as in the game, over
    another body in proportion to its height, plus the titan's own settings. `height`: the body's, when known."""
    own = cfg.get("stars", {})
    ratio = (body_of(cfg)["height"] if height is None else height) / SPIKE_BODY["height"]
    return (max(0., STARS_HEIGHT * ratio + float(np.clip(own.get("height", 0.), *STAR_HEIGHTS))),
            ratio * float(np.clip(own.get("size", 1.), *STAR_SIZES)))


def star_row(cfg):
    """(times the game's size, units up) for the row of stars that fills up while the titan is hit."""
    own = cfg.get("stars", {})
    return (float(np.clip(own.get("row_size", 1.), *STAR_SIZES)),
            float(np.clip(own.get("row_height", 0.), *STAR_HEIGHTS)))


def row_place(cfg, height):
    """(units above the ground, height, width) of that row over a body of this height, as the game's drawing does it
    (sub_82120EF8): on top of the body, bigger in two steps."""
    size, lift = star_row(cfg)
    size *= 2. if height > 6 else 1.5 if height > 4 else 1.
    return height + lift, .5 * size, ROW_WIDTH * size


def row_image(gd, damage=.5):
    """("rgba", w, h, bytes) of that row with this part of the stamina gone, bottom line first. The game recolours the
    texture's palette (sub_8211F940): blue is the outline, red the inside, each filled once the damage is past its value."""
    from PySide6.QtGui import QImage
    q = QImage.fromData(gd.texture_png("HUD_Stamina_Meter.tga", "hud")).convertToFormat(QImage.Format.Format_RGBA8888)
    px = np.frombuffer(bytes(q.constBits()), "u1").reshape(q.height(), q.width(), 4)[::-1]
    red, blue, solid = px[..., 0], px[..., 2], px[..., 3] == 255
    out, full = np.zeros_like(px), damage * 205
    out[solid & (red > 0)] = 0, 0, 0, 150
    out[solid & (red > 0) & (red < full)] = 0, 255, 0, 200
    out[solid & (blue > 0)] = 200, 200, 200, 150
    out[solid & (blue > 0) & (blue < full)] = 0, 128, 0, 200
    return "rgba", px.shape[1], px.shape[0], out.tobytes()


def stats(cfg, melee):
    """Species values the game sets by a titan's size, from its own ones (Spike 3 units tall, Scorporilla 5, Yuktopus
    6.5): the jack button's height, how far it can be targeted from, the camera's idea of its size, and how close the
    game's AI comes to hit. `melee`: that AI's own distance."""
    if untouched(cfg):
        return {}
    b = body_of(cfg)
    wider = (b["width"] - SPIKE_BODY["width"]) / 2
    out = {"m_IconJackButtonBehaviour.offset_position_y_number": round(b["height"] + 1.04, 3),
           "m_TargetableBehaviour.targetable_radius_number": round(float(np.clip(b["width"] / SPIKE_BODY["width"] * 2,
                                                                                 1.5, 6)), 3)}
    if b["height"] >= 4.5:
        out["m_CameraInterestBehaviour.interest_size_enumvalue"] = {"enum": "ECameraInterestSize_CAPTAIN"}
    if melee is not None:
        out["m_NPCDecisionMakingBehaviour.melee_distance_number"] = round(max(2., melee + 2 * wider), 3)
    return out
