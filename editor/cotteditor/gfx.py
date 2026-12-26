"""OpenGL rendering of real Crash of the Titans geometry (moderngl), shared by viewport and thumbnails.

Everything is kept in *game* coordinates (Pure3D: left-handed, Y up). The projection matrix mirrors X, so a
right-handed camera model shows the left-handed world un-mirrored and no data is ever converted.
"""
import math

import moderngl
import numpy as np
from PySide6.QtGui import QImage

# ---------------------------------------------------------------------------------------------- math


def perspective(fovy_deg, aspect, near, far):
    f = 1.0 / math.tan(math.radians(fovy_deg) / 2)
    m = np.zeros((4, 4), "f4")
    m[0, 0] = -f / aspect          # X mirrored: left-handed world
    m[1, 1] = f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = 2 * far * near / (near - far)
    m[3, 2] = -1
    return m


def look_at(eye, target, up=(0, 1, 0)):
    eye, target, up = (np.asarray(v, "f4") for v in (eye, target, up))
    f = target - eye
    f /= np.linalg.norm(f) or 1
    s = np.cross(f, up)
    s /= np.linalg.norm(s) or 1
    u = np.cross(s, f)
    m = np.identity(4, "f4")
    m[0, :3], m[1, :3], m[2, :3] = s, u, -f
    m[:3, 3] = -m[:3, :3] @ eye
    return m


def euler_matrix(r):
    """Game rotation (rx, ry, rz) radians -> 4x4. Order Y*X*Z (assumption; Y-only rotations dominate)."""
    rx, ry, rz = r
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    X = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]], "f4")
    Y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], "f4")
    Z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]], "f4")
    m = np.identity(4, "f4")
    m[:3, :3] = Y @ X @ Z
    return m


def trs(pos, rot=None, scale=None):
    m = euler_matrix(rot) if rot is not None else np.identity(4, "f4")
    if scale is not None:
        m[:3, :3] = m[:3, :3] * np.asarray(scale, "f4")[None, :]
    m[:3, 3] = pos
    return m


def gl(m):
    return np.ascontiguousarray(m.T, "f4").tobytes()


# ---------------------------------------------------------------------------------------------- shaders

VS = """
#version 330
uniform mat4 u_mvp;
in vec3 in_pos; in vec2 in_uv; in vec3 in_col;
out vec2 v_uv; out vec3 v_col;
// Pure3D UVs start at the image's bottom-left (verified in game); images are uploaded top row first.
void main(){ v_uv = vec2(in_uv.x, 1.0 - in_uv.y); v_col = in_col; gl_Position = u_mvp * vec4(in_pos, 1.0); }
"""
FS = """
#version 330
uniform sampler2D u_tex; uniform bool u_hasTex; uniform vec4 u_color; uniform float u_alphaTest;
in vec2 v_uv; in vec3 v_col; out vec4 f;
void main(){
  vec4 c = u_color * vec4(v_col, 1.0);
  if (u_hasTex) c *= texture(u_tex, v_uv);
  if (c.a < u_alphaTest) discard;
  f = c;
}
"""
VS_ID = """
#version 330
uniform mat4 u_mvp; in vec3 in_pos;
void main(){ gl_Position = u_mvp * vec4(in_pos, 1.0); }
"""
FS_ID = """
#version 330
uniform uint u_id; out uint f;
void main(){ f = u_id; }
"""

# ---------------------------------------------------------------------------------------------- primitives


def _box_lines():
    p = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)], "f4")
    e = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)]
    return p, np.array(e, "u4").ravel()


def _box_tris():
    p, _ = _box_lines()
    t = [0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3]
    return p, np.array(t, "u4")


def _octa():
    p = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], "f4") * 0.6
    t = [0, 2, 4, 2, 1, 4, 1, 3, 4, 3, 0, 4, 2, 0, 5, 1, 2, 5, 3, 1, 5, 0, 3, 5]
    return p, np.array(t, "u4")


class Part:
    __slots__ = ("vao", "vao_id", "tex", "color", "alpha", "blend", "mode", "hidden", "bmin", "bmax", "name", "texname")

    def copy(self):
        c = Part()
        for k in self.__slots__:
            if hasattr(self, k):
                setattr(c, k, getattr(self, k))
        return c


def _arrow():
    """A flat arrow along +Z, 5 long, its foot at the origin: (positions, uv, colours: dark sides, triangles)."""
    outline = [(-.35, 0), (.35, 0), (.35, 3), (1.2, 3), (0, 5), (-1.2, 3), (-.35, 3)]
    n = len(outline)
    rings = [[(x, y, z) for x, z in outline] for y in (.25, 0, .25, 0)]         # top, bottom, the sides' two edges
    faces = [(0, 1, 2), (0, 2, 6), (3, 4, 5)]
    idx = [i for f in faces for i in f] + [n + i for f in faces for i in f]
    for a in range(n):
        b = (a + 1) % n
        idx += [2 * n + a, 2 * n + b, 3 * n + a, 3 * n + a, 2 * n + b, 3 * n + b]
    shade = np.repeat(np.array([1, .45, .45, .45], "f4"), n)
    return np.array(rings, "f4").reshape(-1, 3), None, np.repeat(shade[:, None], 3, 1), idx


class Renderer:
    """Owns GL programs, the texture cache and uploaded models for one moderngl context."""

    def __init__(self, ctx, gd):
        self.ctx, self.gd = ctx, gd
        self.prog = ctx.program(vertex_shader=VS, fragment_shader=FS)
        self.prog_id = ctx.program(vertex_shader=VS_ID, fragment_shader=FS_ID)
        self.textures = {}
        self.models = {}
        self.prims = {}
        self._white = ctx.texture((1, 1), 4, b"\xff\xff\xff\xff")
        for name, (p, i), mode in (("box_lines", _box_lines(), moderngl.LINES), ("box", _box_tris(), moderngl.TRIANGLES),
                                   ("octa", _octa(), moderngl.TRIANGLES)):
            self.prims[name] = self._make_part(p, None, None, i, mode)
        self.prims["arrow"] = self._make_part(*_arrow())

    # -- uploads --------------------------------------------------------------------------------
    def _make_part(self, pos, uv, col, idx, mode=moderngl.TRIANGLES):
        pos = np.asarray(pos, "f4").reshape(-1, 3)
        n = len(pos)
        uv = np.zeros((n, 2), "f4") if uv is None else np.asarray(uv, "f4").reshape(-1, 2)
        col = np.ones((n, 3), "f4") if col is None else col
        vb = self.ctx.buffer(np.hstack([pos, uv, col]).astype("f4").tobytes())
        ib = self.ctx.buffer(np.asarray(idx, "u4").tobytes())
        pt = Part()
        pt.vao = self.ctx.vertex_array(self.prog, [(vb, "3f 2f 3f", "in_pos", "in_uv", "in_col")], ib)
        pt.vao_id = self.ctx.vertex_array(self.prog_id, [(vb, "3f 20x", "in_pos")], ib)
        pt.tex, pt.color, pt.alpha, pt.blend, pt.mode, pt.hidden = None, (1, 1, 1, 1), 0.0, False, mode, False
        pt.bmin, pt.bmax, pt.name, pt.texname = pos.min(0), pos.max(0), "", None
        return pt

    def texture(self, name, near):
        key = (name.lower(), near if name in (self.gd.package(near) or {"textures": {}})["textures"] else "*")
        if key not in self.textures:
            tex = None
            png = self.gd.texture_png(name, near)
            if isinstance(png, tuple):  # ("rgba", w, h, bytes) from a TGA-backed image
                _, w, h, data = png
                tex = self.ctx.texture((w, h), 4, data)
                tex.build_mipmaps()
                tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
                tex.repeat_x = tex.repeat_y = True
                png = None
            if png:
                img = QImage.fromData(png)
                if not img.isNull():
                    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
                    data = bytes(img.constBits())[: img.width() * img.height() * 4]
                    tex = self.ctx.texture((img.width(), img.height()), 4, data)
                    tex.build_mipmaps()
                    tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
                    tex.repeat_x = tex.repeat_y = True
                    tex.anisotropy = 8.0
            self.textures[key] = tex
        return self.textures[key]

    # model variants: "variant|<id>" = a package's model with some textures replaced (custom titans' repaints)
    VARIANTS = {}       # id -> (package path, {texture name: PNG bytes}) ; shared by every Renderer

    def _png_texture(self, png):
        img = QImage.fromData(png).convertToFormat(QImage.Format.Format_RGBA8888)
        if img.isNull():
            return None
        data = bytes(img.constBits())[: img.width() * img.height() * 4]
        tex = self.ctx.texture((img.width(), img.height()), 4, data)
        tex.build_mipmaps()
        tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        tex.repeat_x = tex.repeat_y = True
        return tex

    def model(self, path):
        """Upload a package's meshes once; returns list[Part] (or [] if nothing drawable)."""
        if path in self.models:
            return self.models[path]
        if path.startswith("variant|"):
            base, overrides = self.VARIANTS.get(path[8:], (None, {}))
            parts = []
            if base:
                texmap = {name: self._png_texture(png) for name, png in overrides.items()}
                for pt in self.model(base):
                    c = pt.copy()
                    tn = getattr(pt, "texname", None)
                    if tn in texmap and texmap[tn] is not None:
                        c.tex = texmap[tn]
                    parts.append(c)
            self.models[path] = parts
            return parts
        pkg = self.gd.package(path)
        parts = []
        if pkg:
            has_skin = any(m.get("skin") for m in pkg["meshes"])
            for m in pkg["meshes"]:
                if has_skin and not m.get("skin"):
                    continue  # character packages: draw the body, not the attack/FX meshes
                for p in m["prims"]:
                    n = len(p["pos"]) // 3
                    if n == 0 or not p.get("idx"):
                        continue
                    uv = p.get("uv") if p.get("uv") and len(p["uv"]) == n * 2 else None
                    col = None
                    if p.get("col") and len(p["col"]) == n:
                        c = np.asarray(p["col"], "u4")
                        col = np.stack([(c >> 16) & 255, (c >> 8) & 255, c & 255], 1).astype("f4") / 255.0
                    pt = self._make_part(p["pos"], uv, col, p["idx"])
                    pt.name = m["name"]
                    sh = pkg["shaders"].get(p["shader"], {})
                    texname = sh.get("texture")
                    pt.tex = self.texture(texname, path) if texname else None
                    pt.texname = texname
                    shname = (p["shader"] + " " + sh.get("pddi", "")).lower()
                    watery = any(w in shname for w in ("water", "ocean", "refract", "reflect"))
                    pt.hidden = "collision" in shname or "grid1m" in shname
                    pt.blend = bool(sh.get("translucent")) or watery
                    pt.alpha = 0.0 if watery else (0.35 if pt.tex else 0.0)
                    if pt.tex is None:
                        pt.color = (0.23, 0.56, 0.77, 0.35) if watery else (0.72, 0.75, 0.8, 1.0)
                    elif watery:
                        pt.color = (1, 1, 1, 0.45)
                    parts.append(pt)
        self.models[path] = parts
        return parts

    # -- drawing --------------------------------------------------------------------------------
    def draw_parts(self, parts, mvp, tint=None, translucent_pass=False):
        for pt in parts:
            if pt.hidden or pt.blend != translucent_pass:
                continue
            self.prog["u_mvp"].write(mvp)
            self.prog["u_hasTex"].value = pt.tex is not None
            (pt.tex or self._white).use(0)
            self.prog["u_tex"].value = 0
            self.prog["u_color"].value = tint or pt.color
            self.prog["u_alphaTest"].value = pt.alpha
            pt.vao.render(pt.mode)

    def draw_ids(self, parts, mvp, oid):
        self.prog_id["u_mvp"].write(mvp)
        self.prog_id["u_id"].value = oid
        for pt in parts:
            if not pt.hidden:
                pt.vao_id.render(pt.mode)

    @staticmethod
    def bounds(parts):
        if not parts:
            return None
        return (np.min([p.bmin for p in parts], 0), np.max([p.bmax for p in parts], 0))


class Thumbnailer:
    """Offscreen renderer that turns a package into a QImage preview (asset browser, inspector)."""

    def __init__(self, gd, size=128):
        self.ctx = moderngl.create_standalone_context()
        self.r = Renderer(self.ctx, gd)
        self.size = size
        self.fbo = self.ctx.simple_framebuffer((size, size), components=4)

    def render(self, path, yaw=0.7, size=None, background=(0.09, 0.1, 0.12, 1.0)):
        size = size or self.size
        if size != self.fbo.size[0]:
            self.fbo = self.ctx.simple_framebuffer((size, size), components=4)
        parts = self.r.model(path)
        self.fbo.use()
        self.ctx.enable(moderngl.DEPTH_TEST | moderngl.BLEND)
        self.ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        self.fbo.depth_mask = True
        self.fbo.clear(*background)
        b = Renderer.bounds([p for p in parts if not p.hidden])
        if b is None:
            return None
        c = (b[0] + b[1]) / 2
        rad = max(0.3, float(np.linalg.norm(b[1] - b[0])) / 2)
        d = rad / math.tan(math.radians(17)) * 1.05
        eye = c + np.array([math.sin(yaw) * math.cos(0.35), math.sin(0.35), math.cos(yaw) * math.cos(0.35)], "f4") * d
        mvp = gl(perspective(34, 1, d / 100, d * 4) @ look_at(eye, c))
        self.r.draw_parts(parts, mvp)
        self.fbo.depth_mask = False
        self.r.draw_parts(parts, mvp, translucent_pass=True)
        self.fbo.depth_mask = True
        raw = self.fbo.read(components=4)
        img = QImage(raw, size, size, size * 4, QImage.Format.Format_RGBA8888).mirrored(False, True)
        return img.copy()
