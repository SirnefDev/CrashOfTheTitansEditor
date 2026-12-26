"""Native OpenGL 3D viewport (QOpenGLWidget + moderngl) for the level editor.

Controls: LMB select / drag gizmo · Alt+LMB or LMB-drag on empty space orbit · MMB pan · wheel zoom
          RMB hold + WASD/QE fly (Shift faster) · F frame selection
"""
import math
import time

import moderngl
import numpy as np
from PySide6.QtCore import Qt, Signal, QTimer, QPoint
from PySide6.QtGui import QSurfaceFormat, QImage
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from .gfx import Renderer, perspective, look_at, trs, gl


# Trigger volume sizes are half-extents in the game (verified 2026-10-07: a box of size 30 reached 30 units from its
# centre), so a volume is drawn as a unit box scaled by 2 x size.
def vol_matrix(o):
    return trs(o.pos, o.rot, [2.0 * v for v in o.scale])

AXES = np.identity(3, "f4")
ID_GIZMO = 0xFFFFFF00  # + 1..3 axis, + 0x10 centre handle
ID_WORLD = 0xFFFFFE00


class SceneObject:
    __slots__ = ("key", "kind", "color", "pos", "rot", "scale", "model", "marker", "visible", "draw_scale",
                 "flip_facing", "camera_volume")

    def __init__(self, key, kind, color, model=None, marker="octa", flip_facing=False):
        self.flip_facing = flip_facing
        self.camera_volume = None
        self.key, self.kind, self.color, self.model, self.marker = key, kind, color, model, marker
        self.pos, self.rot, self.scale, self.visible, self.draw_scale = (0, 0, 0), None, None, True, False

    def matrix(self):
        m = trs(self.pos, self.rot, self.scale if self.draw_scale and self.scale else None)
        if self.flip_facing and self.model:
            # Turn the mesh 180° around local Y while keeping the locator rotation for editing.
            m[:3, 0] *= -1
            m[:3, 2] *= -1
        return m

    def yaw(self):
        return float(self.rot[1]) if self.rot is not None else 0.0


class Viewport(QOpenGLWidget):
    picked = Signal(object)                 # key or None
    transformStarted = Signal(str)          # key
    transformChanged = Signal(str, list, object)   # key, pos, rot (live)
    transformFinished = Signal(str)         # key
    pickedWorld = Signal(list)              # game position under cursor (Alt+click)
    contextRequested = Signal(object, object)   # game position under cursor (or None), global QPoint
    status = Signal(str)

    def __init__(self, gd, parent=None):
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(4)
        super().__init__(parent)
        self.setFormat(fmt)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.gd = gd
        self.ctx = self.r = None
        self.world = []            # package paths always drawn with identity transform
        self.objects = {}          # key -> SceneObject
        self.hidden_kinds = set()
        self.selected = None
        self.mode = "translate"
        self.test_start = None
        self.player_start = None
        self.start_key = None               # a custom level's start locator: drawn with the way Crash will face
        self.paths = []                     # [(points, colour)]: moving models' routes, drawn as lines
        self.cameras = []                   # [(position, [pitch, yaw, roll], selected)]: cutscene camera points
        self.facings = []                   # [(position, yaw)]: the way steered titans face at their points
        self.pending = []          # package paths to upload, in order
        self.target = np.array([0, 0, 0], "f4")
        self.yaw, self.pitch, self.dist = 0.6, 0.5, 120.0
        self.fly = False
        self.keys = set()
        self._last = None
        self._press = None
        self._drag = None
        self._idfbo = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)
        self._t = time.perf_counter()

    # -- camera -----------------------------------------------------------------------------------
    def eye(self):
        d = np.array([math.cos(self.pitch) * math.sin(self.yaw), math.sin(self.pitch),
                      math.cos(self.pitch) * math.cos(self.yaw)], "f4")
        return self.target + d * self.dist

    def forward(self):
        e = self.eye()
        f = self.target - e
        return f / (np.linalg.norm(f) or 1)

    def matrices(self):
        w, h = max(1, self.width()), max(1, self.height())
        far = max(4000.0, self.dist * 20)
        P = perspective(55, w / h, 0.1, far)
        V = look_at(self.eye(), self.target)
        return P, V

    def frame(self, bmin, bmax):
        bmin, bmax = np.asarray(bmin, "f4"), np.asarray(bmax, "f4")
        self.target = (bmin + bmax) / 2
        self.dist = max(4.0, float(np.linalg.norm(bmax - bmin)) * 0.9)
        self.update()

    def ray(self, x, y):
        P, V = self.matrices()
        inv = np.linalg.inv(P @ V)
        nx, ny = 2 * x / max(1, self.width()) - 1, 1 - 2 * y / max(1, self.height())
        a = inv @ np.array([nx, ny, -1, 1], "f4")
        b = inv @ np.array([nx, ny, 1, 1], "f4")
        a, b = a[:3] / a[3], b[:3] / b[3]
        d = b - a
        return a, d / np.linalg.norm(d)

    # -- scene management -------------------------------------------------------------------------
    def clear_scene(self):
        self.world, self.objects, self.selected, self.paths, self.cameras, self.facings = [], {}, None, [], [], []
        self.pending = []
        self.update()

    def add_world(self, paths):
        for p in paths:
            if p not in self.world:
                self.world.append(p)
                self.pending.append(p)

    def add_object(self, obj):
        self.objects[obj.key] = obj
        if obj.model:
            self.pending.append(obj.model)

    # -- GL ---------------------------------------------------------------------------------------
    def initializeGL(self):
        self.ctx = moderngl.create_context()
        self.r = Renderer(self.ctx, self.gd)

    def _upload_some(self, budget=0.03):
        t0 = time.perf_counter()
        while self.pending and time.perf_counter() - t0 < budget:
            path = self.pending.pop(0)
            try:
                self.r.model(path)
            except Exception as e:  # keep the editor alive on unexpected data
                self.status.emit(f"failed to load {path}: {e}")
                self.r.models[path] = []
        if self.pending:
            self.status.emit(f"loading geometry… {len(self.pending)} package(s) left")
        return bool(self.pending)

    def paintGL(self):
        ctx = self.ctx
        fbo = ctx.detect_framebuffer(self.defaultFramebufferObject())
        fbo.use()
        ctx.viewport = (0, 0, int(self.width() * self.devicePixelRatio()), int(self.height() * self.devicePixelRatio()))
        busy = self._upload_some()
        ctx.enable(moderngl.DEPTH_TEST | moderngl.BLEND)
        ctx.disable(moderngl.CULL_FACE)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        fbo.depth_mask = True
        fbo.clear(0.16, 0.19, 0.25, 1.0)
        P, V = self.matrices()
        PV = P @ V
        mvp_world = gl(PV)
        for path in self.world:
            self.r.draw_parts(self.r.models.get(path, []), mvp_world)
        objs = [o for o in self.objects.values() if o.visible and o.kind not in self.hidden_kinds]
        for o in objs:
            M = o.matrix()
            mvp = gl(PV @ M)
            parts = self.r.models.get(o.model) if o.model else None
            if parts:
                self.r.draw_parts(parts, mvp)
            if o.marker == "box":
                self.r.draw_parts([self.r.prims["box_lines"]], gl(PV @ vol_matrix(o)), tint=o.color + (0.9,))
            elif o.camera_volume:
                self._draw_camera(o.pos, o.rot, o.key == self.selected, PV, o.color)
                trigger = self.objects.get(o.camera_volume)
                if (trigger and trigger.visible and trigger.kind not in self.hidden_kinds
                        and self.selected in (o.key, trigger.key)):
                    self._draw_path([o.pos, trigger.pos], o.color, PV)
            elif o.marker == "arrow":
                self.r.draw_parts([self.r.prims["arrow"]], gl(PV @ self._arrow_matrix(o)), tint=o.color + (1.0,))
            elif o.marker and not parts:
                self.r.draw_parts([self.r.prims["octa"]], mvp, tint=o.color + (1.0,))
        # translucent pass
        fbo.depth_mask = False
        for path in self.world:
            self.r.draw_parts(self.r.models.get(path, []), mvp_world, translucent_pass=True)
        for o in objs:
            parts = self.r.models.get(o.model) if o.model else None
            if parts:
                self.r.draw_parts(parts, gl(PV @ o.matrix()), translucent_pass=True)
            if o.marker == "box":
                self.r.draw_parts([self.r.prims["box"]], gl(PV @ vol_matrix(o)), tint=o.color + (0.07,))
        fbo.depth_mask = True
        # start markers
        start = self.objects.get(self.start_key) if self.start_key else None
        for p, col in ((None if start is not None else self.player_start, (0.0, 0.9, 1.0)),
                       (self.test_start, (1.0, 0.55, 0.0))):
            if p is not None:
                self.r.draw_parts([self.r.prims["octa"]], gl(PV @ trs(np.add(p, (0, 1.2, 0)), None, (1.5, 2.5, 1.5))), tint=col + (1.0,))
        if start is not None:
            self._draw_start_arrow(start, PV)
        for pts, col in self.paths:
            self._draw_path(pts, col, PV)
        for pos, rot, sel in self.cameras:
            self._draw_camera(pos, rot, sel, PV)
        for pos, yaw in self.facings:
            self._draw_arrow(pos, yaw, (0.45, 1.0, 0.35, 1.0), PV)
        # selection + gizmo (drawn on top)
        sel = self.objects.get(self.selected)
        if sel is not None:
            ctx.disable(moderngl.DEPTH_TEST)
            self._draw_selection(sel, PV)
            self._draw_gizmo(sel, PV)
        if busy:
            self.update()

    def _draw_start_arrow(self, o, PV):
        """The way Crash faces when the level starts: an arrow from the start along (sin yaw, 0, cos yaw), the
        game's convention (verified in game: yaw 0 faces +Z, pi/2 faces +X)."""
        self._draw_arrow(o.pos, o.yaw(), (0.0, 0.9, 1.0, 1.0), PV)

    def _draw_arrow(self, pos, yaw, col, PV):
        """A flat arrow on the ground from `pos` the way yaw faces (yaw 0 = +Z, pi/2 = +X)."""
        f = np.array([np.sin(yaw), 0.0, np.cos(yaw)], "f4")
        r = np.array([np.cos(yaw), 0.0, -np.sin(yaw)], "f4")
        up = np.array([0.0, 1.0, 0.0], "f4")
        base = np.asarray(pos, "f4") + up * 0.3
        for length, width, off in ((3.0, 0.18, 1.5), (0.9, 0.55, 3.0)):     # shaft, head
            m = np.identity(4, "f4")
            m[:3, 0], m[:3, 1], m[:3, 2] = r * width, up * width, f * length
            m[:3, 3] = base + f * off
            self.r.draw_parts([self.r.prims["box" if length > 1 else "octa"]], gl(PV @ m), tint=col)

    @staticmethod
    def _arrow_matrix(o):
        """A teleport's destination: the arrow floats at his waist (it stays clear of slopes), the way Crash will face."""
        return trs(np.add(o.pos, (0, 0.9, 0)), [0.0, o.yaw(), 0.0], None)

    def _draw_path(self, pts, col, PV):
        """A moving model's route: a thin bar from each point to the next, and an arrow head halfway along each
        piece pointing the way it first moves."""
        up = np.array([0.0, 1.0, 0.0], "f4")
        for a, b in zip(pts, pts[1:]):
            a, b = np.asarray(a, "f4"), np.asarray(b, "f4")
            d = b - a
            n = float(np.linalg.norm(d))
            if n < 1e-4:
                continue
            f = d / n
            side = np.cross(up, f) if abs(float(f[1])) < 0.95 else np.array([1.0, 0.0, 0.0], "f4")
            side = side / max(1e-6, float(np.linalg.norm(side)))
            top = np.cross(f, side)
            w = max(0.06, min(0.25, n * 0.02))
            m = np.identity(4, "f4")
            m[:3, 0], m[:3, 1], m[:3, 2] = side * w, top * w, d
            m[:3, 3] = (a + b) / 2
            self.r.draw_parts([self.r.prims["box"]], gl(PV @ m), tint=tuple(col) + (1.0,))
            h = np.identity(4, "f4")
            h[:3, 0], h[:3, 1], h[:3, 2] = side * w * 4, top * w * 4, f * min(1.2, n * 0.3)
            h[:3, 3] = (a + b) / 2
            self.r.draw_parts([self.r.prims["octa"]], gl(PV @ h), tint=tuple(col) + (1.0,))

    def _draw_camera(self, pos, rot, selected, PV, color=(0.35, 0.9, 1.0)):
        """A small camera body and a long arrow the way it looks (pitch > 0 looks down;
        yaw as Crash's facing: (sin, 0, cos))."""
        pitch, yaw = float(rot[0]), float(rot[1])
        f = np.array([math.sin(yaw) * math.cos(pitch), -math.sin(pitch), math.cos(yaw) * math.cos(pitch)], "f4")
        f /= max(1e-6, float(np.linalg.norm(f)))
        up0 = np.array([0.0, 1.0, 0.0], "f4")
        r = np.cross(up0, f)
        if float(np.linalg.norm(r)) < 1e-4:
            r = np.array([1.0, 0.0, 0.0], "f4")
        r /= float(np.linalg.norm(r))
        u = np.cross(f, r)
        p = np.asarray(pos, "f4")
        col = (1.0, 1.0, 0.3, 1.0) if selected else color + (1.0,)
        for scale, off, prim in (((0.9, 0.6, 1.2), 0.0, "box_lines"), ((0.9, 0.6, 1.2), 0.0, "box"),
                                 ((0.12, 0.12, 4.0), 2.6, "box"), ((0.5, 0.5, 0.8), 4.8, "octa")):
            m = np.identity(4, "f4")
            m[:3, 0], m[:3, 1], m[:3, 2] = r * scale[0], u * scale[1], f * scale[2]
            m[:3, 3] = p + f * off
            tint = col if prim != "box" or off else col[:3] + (0.35,)
            self.r.draw_parts([self.r.prims[prim]], gl(PV @ m), tint=tint)

    def _obj_bounds(self, o):
        parts = self.r.models.get(o.model) if o.model else None
        if parts:
            b = Renderer.bounds([p for p in parts if not p.hidden])
            if b is not None:
                return b
        if o.marker == "box":
            return (np.array([-.5, -.5, -.5], "f4"), np.array([.5, .5, .5], "f4"))
        if o.marker == "arrow":
            return (np.array([-1.2, .9, 0], "f4"), np.array([1.2, 1.15, 5], "f4"))
        return (np.array([-.7, -.7, -.7], "f4"), np.array([.7, .7, .7], "f4"))

    def _draw_selection(self, o, PV):
        bmin, bmax = self._obj_bounds(o)
        c, s = (bmin + bmax) / 2, (bmax - bmin) * 1.05 + 0.05
        M = o.matrix() if o.marker != "box" else vol_matrix(o)
        self.r.draw_parts([self.r.prims["box_lines"]], gl(PV @ M @ trs(c, None, s)), tint=(1, 0.6, 0.1, 1))

    def _gizmo_size(self, o):
        return max(0.6, float(np.linalg.norm(self.eye() - np.asarray(o.pos, "f4"))) * 0.12)

    def _gizmo_parts(self, o):
        """[(id, matrix, colour)] handle boxes for the current mode."""
        g = self._gizmo_size(o)
        out = []
        if self.mode == "translate":
            for i, col in enumerate(((1, .25, .25), (.3, 1, .3), (.35, .55, 1))):
                c = np.asarray(o.pos, "f4") + AXES[i] * g * 0.55
                s = np.full(3, g * 0.06, "f4")
                s[i] = g * 1.1
                out.append((ID_GIZMO + 1 + i, trs(c, None, s), col))
        out.append((ID_GIZMO + 0x10, trs(o.pos, None, (g * 0.18,) * 3), (1, 1, 0.2)))
        return out

    def _draw_gizmo(self, o, PV):
        for gid, M, col in self._gizmo_parts(o):
            hot = self._drag and self._drag.get("id") == gid
            self.r.draw_parts([self.r.prims["box"]], gl(PV @ M), tint=(1, 1, 1, 1) if hot else col + (1.0,))

    # -- picking ------------------------------------------------------------------------------------
    def _pick_id(self, x, y):
        self.makeCurrent()
        ctx = self.ctx
        dpr = self.devicePixelRatio()
        size = (max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)))
        if self._idfbo is None or self._idfbo[0] != size:
            tex = ctx.texture(size, 1, dtype="u4")
            self._idfbo = (size, ctx.framebuffer(color_attachments=[tex], depth_attachment=ctx.depth_texture(size)))
        fbo = self._idfbo[1]
        fbo.use()
        ctx.viewport = (0, 0) + size
        ctx.enable(moderngl.DEPTH_TEST)
        ctx.disable(moderngl.BLEND)
        fbo.clear(0, 0, 0, 0, depth=1.0)
        P, V = self.matrices()
        PV = P @ V
        index = {}
        for path in self.world:
            self.r.draw_ids(self.r.models.get(path, []), gl(PV), ID_WORLD)
        for n, o in enumerate(self.objects.values(), 1):
            if not o.visible or o.kind in self.hidden_kinds:
                continue
            index[n] = o.key
            parts = self.r.models.get(o.model) if o.model else None
            if o.marker == "box":
                # volumes are only pickable on their edges' thin shell: use the box but under everything else
                continue
            if o.marker == "arrow":
                self.r.draw_ids([self.r.prims["arrow"]], gl(PV @ self._arrow_matrix(o)), n)
                continue
            self.r.draw_ids(parts or [self.r.prims["octa"]], gl(PV @ o.matrix()), n)
        # volumes last, without depth test so they never hide props but stay pickable when nothing else is hit
        ctx.disable(moderngl.DEPTH_TEST)
        fbo.depth_mask = False
        sel = self.objects.get(self.selected)
        if sel is not None:
            for gid, M, _c in self._gizmo_parts(sel):
                self.r.draw_ids([self.r.prims["box"]], gl(PV @ M), gid)
        fbo.depth_mask = True
        px, py = int(x * dpr), int((self.height() - y) * dpr)
        val = np.frombuffer(fbo.read(viewport=(px, py, 1, 1), components=1, dtype="u4"), "u4")[0]
        if val == 0 or val == ID_WORLD:
            # try volumes (they were skipped above)
            vol = self._pick_volume(x, y)
            self.doneCurrent()
            return ("obj", vol) if vol else (("world", None) if val == ID_WORLD else (None, None))
        self.doneCurrent()
        if val >= ID_GIZMO:
            return ("gizmo", int(val))
        return ("obj", index.get(int(val)))

    def _pick_volume(self, x, y):
        o_, d = self.ray(x, y)
        best = None
        for o in self.objects.values():
            if o.marker != "box" or not o.visible or o.kind in self.hidden_kinds or o.scale is None:
                continue
            M = np.linalg.inv(vol_matrix(o))
            lo = (M @ np.append(o_, 1))[:3]
            ld = (M[:3, :3] @ d)
            t0, t1 = -1e9, 1e9
            for i in range(3):
                if abs(ld[i]) < 1e-9:
                    if abs(lo[i]) > 0.5:
                        t0 = 1e9
                    continue
                a, b = (-0.5 - lo[i]) / ld[i], (0.5 - lo[i]) / ld[i]
                t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
            if t0 <= t1 and t1 > 0:
                vol = float(np.prod(o.scale))
                if best is None or vol < best[0]:
                    best = (vol, o.key)
        return best[1] if best else None

    def world_point(self, x, y):
        """Game position of the level surface under the cursor (depth from the ID pass)."""
        kind, _ = self._pick_id(x, y)
        if kind is None:
            return None
        self.makeCurrent()
        dpr = self.devicePixelRatio()
        fbo = self._idfbo[1]
        px, py = int(x * dpr), int((self.height() - y) * dpr)
        z = float(np.frombuffer(fbo.read(viewport=(px, py, 1, 1), attachment=-1, dtype="f4"), "f4")[0])
        self.doneCurrent()
        P, V = self.matrices()
        inv = np.linalg.inv(P @ V)
        nx, ny = 2 * x / max(1, self.width()) - 1, 1 - 2 * y / max(1, self.height())
        p = inv @ np.array([nx, ny, z * 2 - 1, 1], "f4")
        return (p[:3] / p[3]).tolist()

    # -- thumbnails (rendered with this widget's context) ---------------------------------------------
    def thumbnail(self, path, size=128, yaw=0.7):
        self.makeCurrent()
        try:
            ctx = self.ctx
            parts = self.r.model(path)
            b = Renderer.bounds([p for p in parts if not p.hidden])
            if b is None:
                return None
            fbo = ctx.simple_framebuffer((size, size), components=4)
            fbo.use()
            ctx.viewport = (0, 0, size, size)
            ctx.enable(moderngl.DEPTH_TEST | moderngl.BLEND)
            fbo.depth_mask = True
            fbo.clear(0.09, 0.1, 0.12, 1.0)
            c = (b[0] + b[1]) / 2
            rad = max(0.3, float(np.linalg.norm(b[1] - b[0])) / 2)
            dist = rad / math.tan(math.radians(17)) * 1.05
            eye = c + np.array([math.sin(yaw) * math.cos(0.35), math.sin(0.35), math.cos(yaw) * math.cos(0.35)], "f4") * dist
            mvp = gl(perspective(34, 1, dist / 100, dist * 4) @ look_at(eye, c))
            self.r.draw_parts(parts, mvp)
            fbo.depth_mask = False
            self.r.draw_parts(parts, mvp, translucent_pass=True)
            fbo.depth_mask = True
            raw = fbo.read(components=4)
            fbo.release()
            return QImage(raw, size, size, size * 4, QImage.Format.Format_RGBA8888).mirrored(False, True).copy()
        finally:
            self.doneCurrent()

    # -- input --------------------------------------------------------------------------------------
    def _closest_on_axis(self, origin, axis, ro, rd):
        w0 = origin - ro
        a, b, c = axis @ axis, axis @ rd, rd @ rd
        d, e = axis @ w0, rd @ w0
        den = a * c - b * b
        return 0.0 if abs(den) < 1e-9 else (b * e - c * d) / den

    def _plane_hit(self, origin, normal, ro, rd):
        den = normal @ rd
        if abs(den) < 1e-9:
            return None
        t = normal @ (origin - ro) / den
        return ro + rd * t

    def mousePressEvent(self, e):
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._last = e.position()
        self._press = e.position()
        if e.button() == Qt.MouseButton.RightButton:
            self.fly = True
            self._fly_moved = False
            self.setCursor(Qt.CursorShape.BlankCursor)
            return
        if e.button() == Qt.MouseButton.LeftButton and not (e.modifiers() & Qt.KeyboardModifier.AltModifier):
            kind, val = self._pick_id(e.position().x(), e.position().y())
            if kind == "gizmo" and self.selected:
                o = self.objects[self.selected]
                ro, rd = self.ray(e.position().x(), e.position().y())
                d = {"id": val, "start_pos": np.asarray(o.pos, "f4").copy(), "start_rot": list(o.rot or (0, 0, 0)),
                     "start_scale": list(o.scale) if o.scale else None, "x0": e.position().x()}
                if ID_GIZMO + 1 <= val <= ID_GIZMO + 3:
                    ax = AXES[val - ID_GIZMO - 1]
                    d["axis"] = ax
                    d["t0"] = self._closest_on_axis(d["start_pos"], ax, ro, rd)
                else:
                    n = -self.forward()
                    d["normal"] = n
                    d["hit0"] = self._plane_hit(d["start_pos"], n, ro, rd)
                self._drag = d
                self.transformStarted.emit(self.selected)
                return
            self._pending_pick = (kind, val)

    def mouseMoveEvent(self, e):
        if self._last is None:
            return
        dx, dy = e.position().x() - self._last.x(), e.position().y() - self._last.y()
        self._last = e.position()
        if self.fly:
            self.yaw += dx * 0.004
            self.pitch = max(-1.5, min(1.5, self.pitch + dy * 0.004))
            self.update()
            return
        if self._drag and self.selected:
            o = self.objects[self.selected]
            d = self._drag
            ro, rd = self.ray(e.position().x(), e.position().y())
            if "axis" in d:
                t = self._closest_on_axis(d["start_pos"], d["axis"], ro, rd)
                o.pos = (d["start_pos"] + d["axis"] * (t - d["t0"])).tolist()
            elif self.mode == "translate":
                hit = self._plane_hit(d["start_pos"], d["normal"], ro, rd)
                if hit is not None and d["hit0"] is not None:
                    o.pos = (d["start_pos"] + hit - d["hit0"]).tolist()
            elif self.mode == "rotate":
                r = list(d["start_rot"])
                r[1] = d["start_rot"][1] + (e.position().x() - d["x0"]) * 0.01
                o.rot = r
            elif self.mode == "scale" and d["start_scale"]:
                f = math.exp((e.position().x() - d["x0"]) * 0.005)
                o.scale = [v * f for v in d["start_scale"]]
            self.transformChanged.emit(self.selected, list(o.pos), o.rot)
            self.update()
            return
        b = e.buttons()
        if b & Qt.MouseButton.MiddleButton or (b & Qt.MouseButton.LeftButton and e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            f = self.forward()
            right = np.cross(f, (0, 1, 0))
            right /= np.linalg.norm(right) or 1
            up = np.cross(right, f)
            k = self.dist * 0.0015
            self.target = self.target + right * dx * k + up * dy * k
            self.update()
        elif b & Qt.MouseButton.LeftButton:
            self.yaw += dx * 0.006
            self.pitch = max(-1.5, min(1.5, self.pitch + dy * 0.006))
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton and self.fly:
            self.fly = False
            self.unsetCursor()
            # a plain right click (no fly-look drag) opens the context menu at the surface under the cursor
            if (self._press is not None and not getattr(self, "_fly_moved", False)
                    and (e.position() - self._press).manhattanLength() <= 4):
                p = self.world_point(e.position().x(), e.position().y())
                self.contextRequested.emit(p, e.globalPosition().toPoint())
            self._press = None
            return
        if self._drag:
            self._drag = None
            self.transformFinished.emit(self.selected)
            self.update()
            return
        if e.button() == Qt.MouseButton.LeftButton and self._press is not None:
            moved = (e.position() - self._press).manhattanLength() > 4
            if e.modifiers() & Qt.KeyboardModifier.AltModifier and not moved:
                p = self.world_point(e.position().x(), e.position().y())
                if p:
                    self.pickedWorld.emit(p)
            elif not moved:
                kind, val = getattr(self, "_pending_pick", (None, None))
                self.picked.emit(val if kind == "obj" else None)
        self._press = None

    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120
        if self.fly:
            self.target = self.target + self.forward() * steps * 5
        else:
            self.dist = max(1.0, self.dist * (0.85 ** steps))
        self.update()

    FLY_KEYS = {Qt.Key.Key_W, Qt.Key.Key_A, Qt.Key.Key_S, Qt.Key.Key_D, Qt.Key.Key_Q, Qt.Key.Key_E,
                Qt.Key.Key_Shift}

    def event(self, e):
        # While flying, W/E/R/Q are movement keys, not the toolbar's Move/Rotate/Scale shortcuts: claim them
        # before Qt turns them into shortcut activations (which swallowed W = forward).
        if e.type() == e.Type.ShortcutOverride and self.fly and e.key() in self.FLY_KEYS:
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if not e.isAutoRepeat():
            self.keys.add(e.key())
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if not e.isAutoRepeat():
            self.keys.discard(e.key())
        super().keyReleaseEvent(e)

    def focusOutEvent(self, e):
        self.keys.clear()
        super().focusOutEvent(e)

    def _tick(self):
        now = time.perf_counter()
        dt, self._t = min(0.1, now - self._t), now
        if not self.fly or not self.keys:
            return
        K = Qt.Key
        sp = (150 if K.Key_Shift in self.keys else 35) * dt
        f = self.forward()
        right = np.cross(f, (0, 1, 0))
        right /= np.linalg.norm(right) or 1
        mv = np.zeros(3, "f4")
        if K.Key_W in self.keys: mv += f
        if K.Key_S in self.keys: mv -= f
        if K.Key_D in self.keys: mv -= right
        if K.Key_A in self.keys: mv += right
        if K.Key_E in self.keys: mv[1] += 1
        if K.Key_Q in self.keys: mv[1] -= 1
        if mv.any():
            self.target = self.target + mv * sp
            self._fly_moved = True
            self.update()
