"""Looks of the custom titans' Beam keys (docs/RESEARCH.md section 54).

The game has two beam effects: Nina's laser (SpiderBot) and Yuktopus's heavy beam. Each is flat strips
(billboards that don't face the camera) crossed along one line, plus sparks at the source. Billboards can't be
copied (the game crashes), so a coloured beam is a private copy whose strips are a mesh of the same shape.
The game's beams add their light to the scene, which turns red into yellow over grass and blue into white, so
coloured strips cover the scene instead, like the game's smoke."""
import copy
import struct
import numpy as np
from . import fx, geom, p3d, rig, roombuild

NINA, YUKTOPUS = "cha_fx_ninaspiderbot_laser_beam", "cha_fx_yuktopus_heavy_beam"
# Where the strips start and point in the effect's own space, and how far they reach at scale 1.
LOOKS = {NINA: dict(label="Nina's laser", origin=(.164, 1.33, 0.), axis=(0., 0., -1.), reach=30.),
         YUKTOPUS: dict(label="Yuktopus's beam", origin=(0., 0., 0.), axis=(-.384, -.923, 0.), reach=28.)}


def look(e):
    name = e.get("beam_effect", NINA)
    if name not in LOOKS:
        raise ValueError(f"Unknown beam effect {name}")
    return name


def private(name, colour=None):
    """Nina's own colours play the game's effect itself. Yuktopus's shrinks away after 4 seconds, so it is a copy."""
    return name != NINA or bool(colour)


def _upright(look):
    """The effect's space -> starting at 0 and pointing along -Z, like every Beam key."""
    z = -np.array(look["axis"], float)
    z /= np.linalg.norm(z)
    x = np.cross([0., 1., 0.] if abs(z[1]) < .5 else [0., 0., 1.], z)
    x /= np.linalg.norm(x)
    m = np.eye(4)
    m[:3, :3] = np.array([x, np.cross(z, x), z])
    m[:3, 3] = -m[:3, :3] @ look["origin"]
    return m


def _light(chunk):
    """A texture's brightness (rows x columns, 0..1), without its own hue."""
    from PySide6.QtGui import QImage
    image = geom.decode_texture(chunk)[1]
    if isinstance(image, tuple):
        _, w, h, data = image
    else:
        q = roombuild._qimage(image).convertToFormat(QImage.Format.Format_RGBA8888)
        w, h, data = q.width(), q.height(), bytes(q.constBits())
    return np.frombuffer(data, "u1").reshape(h, w, 4)[..., :3].max(2) / 255.


def _png(rgba):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    roombuild._ensure_qt()
    h, w = rgba.shape[:2]
    raw, out = np.round(np.clip(rgba, 0, 1) * 255).astype("u1").tobytes(), QByteArray()
    dev = QBuffer(out)
    dev.open(QIODevice.OpenModeFlag.WriteOnly)
    QImage(raw, w, h, 4 * w, QImage.Format.Format_RGBA8888).save(dev, "PNG")
    return bytes(out.data())


def _paint(light, layers, colour, size=128):
    """The whole beam in the chosen colour as one see-through picture (its brightness in the alpha). The game lets
    see-through quads in one plane cut into each other, so glow, beam and core can't be quads of their own."""
    rows, columns = light.shape
    full, hue = max(h for h, _ in layers), np.array(colour, float) / 255
    rgb, alpha = np.zeros((size, columns, 3)), np.zeros((size, columns, 1))
    for height, rgba in sorted(layers, key=lambda x: -x[0]):
        at = (((np.arange(size) + .5) / size - .5) * full / height + .5) * rows - .5
        row = np.array([np.interp(at, np.arange(rows), c, left=0., right=0.) for c in light.T]).T[..., None]
        a = row * rgba[3]
        rgb, alpha = np.array(rgba[:3]) * a + rgb * (1 - a), a + alpha * (1 - a)
    return _png(np.concatenate((np.where(alpha > .004, rgb / np.maximum(alpha, .004), hue), alpha), 2))


def _shader(idx, billboard):
    data = idx[fx.BILLBOARD, billboard][1].data
    return p3d.read_pstr(data, p3d.read_pstr(data, 4)[1])[0]


def _strip(idx, name, colour):
    """A billboard's strip as [(length, height, RGBA)], at its average thickness (Nina's glow pulses; a mesh
    keeps one size)."""
    group = idx[fx.BILLBOARD, name][1]
    quad = group.find_all(fx.BILLBOARD_QUAD)[0]
    w, h, _ = struct.unpack_from("<3f", quad.data, len(quad.data) - 12)
    b, g, r = (v / 255 for v in quad.data[-16:-13])
    track = idx.get((fx.ANIM, "BQG_" + name))
    for c in track[1].find_all(fx.FLOAT_KEYS) if track else []:
        n = struct.unpack_from("<I", c.data, 8)[0]
        if n and c.data[4:7] == b"HGT":
            times, values = np.frombuffer(c.data, "<u2", n, 12), np.frombuffer(c.data, "<f4", n, 12 + 2 * n)
            h = float(np.interp(np.arange(120), times, values).mean())
    if colour:
        # The colour itself, as strong as the strip was bright, and a paler core in the bright strips.
        top, hue = max(r, g, b), np.array(colour, float) / 255
        return [(w, h, (*hue, top))] + ([(w, .45 * h, (*(.55 + .45 * hue), 1.))] if top > .6 else [])
    return [(w, h, (r, g, b, 1.))]


def _mesh(name, shader, strips):
    """All strips [(matrix, length, height, RGBA)] in one mesh."""
    pos, uv, colours, tris = [], [], [], []
    for m, w, h, rgba in strips:
        n = len(pos)
        for u, v in ((0., 0.), (1., 0.), (1., 1.), (0., 1.)):
            pos.append(tuple((m @ [(u - .5) * w, (v - .5) * h, 0., 1.])[:3]))
            uv.append((u, v))
        colours += [roombuild._argb(rgba)] * 4
        tris += [(n, n + 1, n + 2), (n, n + 2, n + 3)]
    return roombuild.mesh_chunk(name, shader, pos, uv, colours, tris)


def build(idx, name, suffix, colour=None):
    """A private beam: starts at 0, points along -Z, LOOKS[name]["reach"] long.
    Returns (effect name, textures and shaders, the other chunks), in the order fx.effect_copy gives them."""
    textures = {}
    shaders = {_shader(idx, n) for kind, n in fx.effect_closure(idx, name) if kind == fx.BILLBOARD}
    layers = {}
    if colour:
        for kind, n in fx.effect_closure(idx, name):
            if kind == fx.BILLBOARD:
                for _, h, rgba in _strip(idx, n, colour):
                    layers[h] = rgba
        covers = {geom.decode_shader(idx[fx.SHADER, s][1])["params"]["TEX"] for s in shaders}
        for t in fx.textures_of_effect(idx, name):
            light = _light(idx[fx.TEXTURE, t][1])
            png = (_paint(light, list(layers.items()), colour) if t in covers else
                   _png(np.concatenate((np.repeat(light[..., None], 3, 2), np.ones((*light.shape, 1))), 2)))
            textures[t] = lambda new, png=png: roombuild.texture_chunk(new, png)[0]
    new, front, back = fx.effect_copy(idx, name, suffix, new_textures=textures, colour=colour, share=(fx.BILLBOARD,))
    if colour:
        for c in front:
            if c.id == fx.SHADER and fx.chunk_name(c) in {s + suffix for s in shaders}:
                for value in c.find_all(geom.SHADER_INT):
                    if value.data[:4] == b"BLMD":
                        value.data = b"BLMD" + struct.pack("<i", 1)
    turn = _upright(LOOKS[name])
    strips, keep, rest = [], [], []
    for c in back:
        if c.id == fx.ANIM:
            continue                    # Yuktopus's sways a little: the beam must stay on its hit volumes
        if c.id == fx.SKELETON:
            joints = c.find_all(geom.SKEL_JOINT)
            def matrix(j):
                return np.frombuffer(j.data[-64:], "<f4").reshape(4, 4).T.astype(float)
            base = turn @ matrix(joints[0])
            for i, j in enumerate(joints):
                parent = struct.unpack_from("<I", j.data, len(j.data) - 68)[0]
                m = np.eye(4) if not i else base @ matrix(j) if parent == 0 else matrix(j)
                j.data = j.data[:-64] + m.T.astype("<f4").tobytes()
                rest.append(rest[parent] @ m if i else m)
        elif c.id == fx.PSYS:
            # Name, frame rate, frames, loop: Nina's loops, Yuktopus's stops after 5 seconds.
            _, at = p3d.read_pstr(c.data, 4)
            c.data = c.data[:at + 8] + struct.pack("<I", 1) + c.data[at + 12:]
            for curve in c.find_all(fx.FLOAT_KEYS):
                n = struct.unpack_from("<I", curve.data, 8)[0]
                if n > 1 and curve.data[4:7] == b"RAT":
                    # Sparks for as long as the beam lasts.
                    at = 12 + 2 * n
                    curve.data = curve.data[:at] + curve.data[at:at + 4] * n
        elif c.id == fx.COMPOSITE:
            fx._rename(c, {name: new})
            parts, first = [], None
            for p in c.children:
                part = p3d.read_pstr(p.data, 8)[0] if p.id == fx.PART else None
                if (fx.BILLBOARD, part) in idx:
                    # One mesh on the first strip's joint stands for them all.
                    joint = struct.unpack("<I", p.data[-4:])[0]
                    if first is None:
                        first = part, joint
                        p.data = p.data[:8] + p3d.pack_pstr(part + suffix) + struct.pack("<2I", 1, joint)
                        parts.append(p)
                    strips += [(np.linalg.inv(rest[first[1]]) @ rest[joint], *s) for s in _strip(idx, part, colour)]
                elif part:
                    parts.append(p)
            c.children = parts
            c.data = c.data[:-4] + struct.pack("<I", len(parts))
            if colour:
                # One quad per plane, wearing the painted picture.
                planes = []
                for m, w, _, _ in strips:
                    if not any(abs(m[:3, 2] @ other[0][:3, 2]) > .99 for other in planes):
                        planes.append((m, w, max(layers), (1., 1., 1., 1.)))
                strips = planes
            mesh = _mesh(first[0] + suffix, _shader(idx, first[0]) + suffix, strips)
        keep.append(c)
    at = next(i for i, c in enumerate(keep) if c.id == fx.SKELETON)
    return new, front, keep[:at] + [mesh] + keep[at:]
