"""Lighting of custom levels: baked into the vertex colours of the level's geometry, as the game's own levels are.

The game has no light objects in its levels (no Pure3D lights in any package): its rooms are prelit (vertex
colours), and characters take the colour of the ground under them (CGroundTintLightingBehaviour) next to fixed
default lights in code (CLightManager DefaultDirectionalLight_1/2, DefaultFillLight_1/2). Characters cast stencil
shadow volumes of their own. So a custom level's lighting is baked here, when its rooms are built:

  light(v) = ambient colour * ambient strength
           + sun colour * sun strength * max(0, N.L) * sun visibility
           + sum over point lights: colour * strength * max(0, N.L) * (1 - d / range)^2 * visibility

  sun visibility     an orthographic shadow map seen from the sun (every drawn triangle casts), 3 x 3 soft
                     filter, read at the point moved a little off its surface (no self-shadowing acne)
  light visibility   a 6-face cube shadow map around the light (if the light casts shadows)

Light is only stored at vertices, so triangles are split (longest edge) where the light inside them differs from
the blend of their corners' (shadow edges, light falloff) and where they are much bigger than the detail size,
within a triangle budget. The vertex colours stay within 0..1 like the game's.
"""
import math

import numpy as np

DEFAULTS = {
    "sun_yaw": 53.13,            # degrees around Y, from +Z towards +X: where the sun is (the old fixed sun)
    "sun_elevation": 58.0,       # degrees above the horizon
    "sun_color": [1.0, 1.0, 1.0],
    "sun_strength": 0.4,
    "ambient_color": [1.0, 1.0, 1.0],
    "ambient_strength": 0.6,
    "shadows": True,
    "shadow_strength": 1.0,      # 1 = the sun is fully blocked in shadow
    "detail": 1.0,               # shadow detail size (units): triangles bigger than 12x this are split, and where the
                                 # light changes down to edges of 0.2x this; 0 = light at the model's vertices only
}
LIGHT_DEFAULTS = {"color": [1.0, 0.85, 0.6], "strength": 1.0, "range": 12.0, "shadows": True}
MAX_TRIANGLES = 200000           # the level's drawn triangles after splitting, at most
SHADOW_RES = 4096                # largest sun shadow map side
CUBE_RES = 512
ERROR = 0.06                     # split where the light differs this much from the corners' blend
BIG = 12                         # ... and triangles longer than BIG x detail (a shadow can hide inside one)
PASSES = 10


def settings(spec_lighting):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (spec_lighting or {}).items() if v is not None})
    return out


def sun_direction(s):
    """Unit vector towards the sun (game space, Y up)."""
    yaw, el = math.radians(s["sun_yaw"]), math.radians(s["sun_elevation"])
    return np.array([math.cos(el) * math.sin(yaw), math.sin(el), math.cos(el) * math.cos(yaw)])


def vertex_normals(pos, tris):
    n = np.zeros_like(pos)
    a, b, c = pos[tris[:, 0]], pos[tris[:, 1]], pos[tris[:, 2]]
    fn = np.cross(b - a, c - a)
    for i in range(3):
        np.add.at(n, tris[:, i], fn)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return np.where(ln > 1e-12, n / np.maximum(ln, 1e-12), np.array([0.0, 1.0, 0.0]))


# -- rasterising depth -------------------------------------------------------------------------------------------
def rasterize_max(depth, xs, ys, ds, tris):
    """Into depth[h, w], the largest value of ds (interpolated over each triangle in screen space) per pixel
    centre covered. xs / ys in pixels."""
    h, w = depth.shape
    flat = depth.reshape(-1)
    x, y, d = xs[tris], ys[tris], ds[tris]                       # (n, 3)
    x0 = np.clip(np.floor(x.min(1) - 0.5).astype(np.int64), 0, w - 1)
    y0 = np.clip(np.floor(y.min(1) - 0.5).astype(np.int64), 0, h - 1)
    x1 = np.clip(np.ceil(x.max(1) - 0.5).astype(np.int64), 0, w - 1)
    y1 = np.clip(np.ceil(y.max(1) - 0.5).astype(np.int64), 0, h - 1)
    span = np.maximum(x1 - x0, y1 - y0) + 1
    onscreen = (x.max(1) >= 0) & (x.min(1) < w) & (y.max(1) >= 0) & (y.min(1) < h)
    area = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (x[:, 2] - x[:, 0]) * (y[:, 1] - y[:, 0])
    ok = onscreen & (np.abs(area) > 1e-12)
    size = 1
    while True:
        lo = size // 2 if size > 1 else 0
        sel = np.nonzero(ok & (span <= size) & (span > lo))[0]
        if len(sel):
            per = max(1, 4_000_000 // (size * size))
            gy, gx = np.mgrid[0:size, 0:size]
            gx, gy = gx.reshape(-1), gy.reshape(-1)
            for s in range(0, len(sel), per):
                i = sel[s:s + per]
                px = x0[i, None] + gx[None, :]
                py = y0[i, None] + gy[None, :]
                cx, cy = px + 0.5, py + 0.5
                X, Y, D, A = x[i], y[i], d[i], area[i][:, None]
                w0 = ((X[:, 1, None] - cx) * (Y[:, 2, None] - cy) - (X[:, 2, None] - cx) * (Y[:, 1, None] - cy)) / A
                w1 = ((X[:, 2, None] - cx) * (Y[:, 0, None] - cy) - (X[:, 0, None] - cx) * (Y[:, 2, None] - cy)) / A
                w2 = 1.0 - w0 - w1
                inside = ((w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
                          & (px <= x1[i, None]) & (py <= y1[i, None]))
                val = w0 * D[:, 0, None] + w1 * D[:, 1, None] + w2 * D[:, 2, None]
                np.maximum.at(flat, (py * w + px)[inside], val[inside])
        if not (ok & (span > size)).any():
            break
        size *= 2


# -- shadow maps (built once from the level's drawn triangles, then read for any point) -----------------------------
def _basis(d):
    a = np.array([0.0, 1.0, 0.0]) if abs(d[1]) < 0.95 else np.array([1.0, 0.0, 0.0])
    u = np.cross(a, d)
    u /= np.linalg.norm(u)
    return u, np.cross(d, u)


class SunShadow:
    """Orthographic shadow map seen from the sun: depth along d, the largest (nearest the sun) per texel."""

    def __init__(self, occ_pos, occ_tris, d, texel):
        self.d = d
        self.u, self.v = _basis(d)
        su, sv, sd = occ_pos @ self.u, occ_pos @ self.v, occ_pos @ d
        self.lo_u, self.lo_v = su.min() - 4 * texel, sv.min() - 4 * texel
        self.w = int(min(SHADOW_RES, max(16, math.ceil((su.max() - self.lo_u) / texel) + 8)))
        self.h = int(min(SHADOW_RES, max(16, math.ceil((sv.max() - self.lo_v) / texel) + 8)))
        self.tu = max((su.max() - self.lo_u + 8 * texel) / self.w, 1e-6)
        self.tv = max((sv.max() - self.lo_v + 8 * texel) / self.h, 1e-6)
        self.t = max(self.tu, self.tv)
        self.depth = np.full((self.h, self.w), -np.inf)
        rasterize_max(self.depth, (su - self.lo_u) / self.tu, (sv - self.lo_v) / self.tv, sd, occ_tris)

    def visibility(self, pts, nrm):
        """Fraction 0..1 of the sun each point sees (3 x 3 filter), read a little off the surface."""
        t = self.t
        q = pts + nrm * (1.5 * t) + self.d * (0.5 * t)
        qx, qy, qd = (q @ self.u - self.lo_u) / self.tu, (q @ self.v - self.lo_v) / self.tv, q @ self.d
        lit = np.zeros(len(q))
        for oy in (-1, 0, 1):
            for ox in (-1, 0, 1):
                ix = np.clip(np.floor(qx).astype(np.int64) + ox, 0, self.w - 1)
                iy = np.clip(np.floor(qy).astype(np.int64) + oy, 0, self.h - 1)
                lit += qd >= self.depth[iy, ix] - 0.25 * t
        return lit / 9.0


_FACES = [(np.array(f, float), np.array(r, float), np.array(up, float)) for f, r, up in (
    ((1, 0, 0), (0, 0, -1), (0, 1, 0)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
    ((0, 1, 0), (1, 0, 0), (0, 0, -1)), ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
    ((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (-1, 0, 0), (0, 1, 0)))]
NEAR = 0.05


class CubeShadow:
    """Six perspective shadow maps around a point light (depth 1/z, the largest = nearest the light)."""

    def __init__(self, occ_pos, occ_tris, centre, rng, res=CUBE_RES):
        self.c, self.res = centre, res
        rel = occ_pos - centre
        dist = np.linalg.norm(rel, axis=1)
        tris = occ_tris[(dist[occ_tris].min(1) < rng * 1.5)]
        self.maps = []
        for f, r, up in _FACES:
            depth = np.full((res, res), -np.inf)
            z = rel @ f
            t = tris[(z[tris] > NEAR).all(1)] if len(tris) else tris
            if len(t):
                zz = np.maximum(z, NEAR)
                rasterize_max(depth, ((rel @ r) / zz + 1) * 0.5 * res, ((rel @ up) / zz + 1) * 0.5 * res,
                              1.0 / zz, t)
            self.maps.append(depth)

    def visibility(self, pts, nrm):
        qr = pts + nrm * 0.05 - self.c
        ax = np.abs(qr).argmax(1)
        face = ax * 2 + (qr[np.arange(len(qr)), ax] < 0)
        vis = np.ones(len(pts))
        for fi, (f, r, up) in enumerate(_FACES):
            on = np.nonzero(face == fi)[0]
            if not len(on):
                continue
            q = qr[on]
            qz = np.maximum(q @ f, NEAR)
            ix = np.clip((((q @ r) / qz + 1) * 0.5 * self.res).astype(np.int64), 0, self.res - 1)
            iy = np.clip((((q @ up) / qz + 1) * 0.5 * self.res).astype(np.int64), 0, self.res - 1)
            occ = self.maps[fi][iy, ix]
            occ_z = np.where(np.isfinite(occ), 1.0 / np.maximum(occ, 1e-9), np.inf)
            vis[on] = (qz <= occ_z * 1.02 + 0.05).astype(float)
        return vis


class Lighter:
    """Light at any point of the level (with its normal): ambient + sun (shadowed) + point lights (shadowed)."""

    def __init__(self, s, lights, occ_pos, occ_tris):
        self.amb = np.asarray(s["ambient_color"], np.float64) * float(s["ambient_strength"])
        self.sun_rgb = np.asarray(s["sun_color"], np.float64) * float(s["sun_strength"])
        self.d = sun_direction(s)
        self.shadow_k = float(s["shadow_strength"]) if s["shadows"] else 0.0
        self.sun = None
        if self.shadow_k > 0 and len(occ_tris) and float(s["sun_strength"]) > 0:
            ext = (occ_pos.max(0) - occ_pos.min(0)).max()
            self.sun = SunShadow(occ_pos, occ_tris, self.d, max(ext / SHADOW_RES, 0.1))
        self.lights = []
        for L in lights:
            L = dict(LIGHT_DEFAULTS, **{k: v for k, v in L.items() if v is not None})
            c = np.asarray(L["position"], np.float64)
            rng = max(float(L["range"]), 0.01)
            cube = CubeShadow(occ_pos, occ_tris, c, rng) if L.get("shadows", True) and len(occ_tris) else None
            self.lights.append((c, rng, np.asarray(L["color"], np.float64) * float(L["strength"]), cube))

    def __call__(self, P, N):
        light = np.tile(self.amb, (len(P), 1))
        sun = np.maximum(0.0, N @ self.d)
        if self.sun is not None:
            on = np.nonzero(sun > 0)[0]
            if len(on):
                sun[on] *= 1 - self.shadow_k * (1 - self.sun.visibility(P[on], N[on]))
        light += np.outer(sun, self.sun_rgb)
        for c, rng, rgb, cube in self.lights:
            rel = c - P
            dist = np.linalg.norm(rel, axis=1)
            near = np.nonzero(dist < rng)[0]
            if not len(near):
                continue
            k = (np.maximum(0.0, (N[near] * rel[near]).sum(1) / np.maximum(dist[near], 1e-9))
                 * (1 - dist[near] / rng) ** 2)
            if cube is not None:
                hit = np.nonzero(k > 0)[0]
                if len(hit):
                    k[hit] *= cube.visibility(P[near[hit]], N[near[hit]])
            light[near] += np.outer(k, rgb)
        return np.clip(light, 0.0, 1.0)


# -- adaptive subdivision --------------------------------------------------------------------------------------
def _split(attrs, tris, which, longest):
    """Longest-edge bisection of tris[which] (shared midpoints). Returns (attrs, tris, index of first new vertex)."""
    p = attrs["pos"]
    t = tris[which]
    k = longest[which]
    r = np.arange(len(t))
    a, b, c = t[r, k], t[r, (k + 1) % 3], t[r, (k + 2) % 3]
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    keys = lo * (len(p) + 1) + hi
    _uk, first, inv = np.unique(keys, return_index=True, return_inverse=True)
    ea, eb = lo[first], hi[first]
    base = len(p)
    for key_, arr in list(attrs.items()):
        mid = (arr[ea] + arr[eb]) / 2
        if key_ == "nrm":
            mid /= np.maximum(np.linalg.norm(mid, axis=1, keepdims=True), 1e-9)
        attrs[key_] = np.concatenate([arr, mid])
    m = base + inv.reshape(-1)
    new = np.concatenate([np.stack([a, m, c], 1), np.stack([m, b, c], 1)])
    keep = np.ones(len(tris), bool)
    keep[which] = False
    return attrs, np.concatenate([tris[keep], new]), base


def light_scene(scene, spec_lighting=None, lights=(), drawn=None, log=None):
    """The scene with each drawn mesh's vertices lit ("_light", rgb 0..1), its triangles split where the light
    changes across them (shadow edges, light falloff) so the baked colours can follow.
    drawn(mesh) -> bool: the meshes that are drawn (they cast shadows and get light); others are kept as they are.
    lights: [{"position", "color", "strength", "range", "shadows"}]."""
    s = settings(spec_lighting)
    meshes = list(scene["meshes"])
    drawn = drawn or (lambda m: True)
    lit = [i for i, m in enumerate(meshes) if drawn(m) and m["tris"]]
    if not lit:
        return dict(scene, meshes=meshes)
    # every drawn mesh in one set of arrays (their vertices aren't shared, so splits stay inside a mesh)
    has = {k: any(meshes[i].get(k) for i in lit) for k in ("uv", "col")}
    fill = {"uv": (0.0, 0.0), "col": (1.0, 1.0, 1.0, 1.0)}
    cols = {"pos": [], "nrm": [], "uv": [], "col": []}
    tri_list, tri_mesh, vbase = [], [], 0
    for j, i in enumerate(lit):
        m = meshes[i]
        p = np.asarray(m["pos"], np.float64)
        t = np.asarray(m["tris"], np.int64).reshape(-1, 3)
        n = np.asarray(m["nrm"], np.float64) if m.get("nrm") else vertex_normals(p, t)
        cols["pos"].append(p)
        cols["nrm"].append(n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9))
        for k in ("uv", "col"):
            if has[k]:
                cols[k].append(np.asarray(m[k], np.float64) if m.get(k) else np.tile(fill[k], (len(p), 1)))
        tri_list.append(t + vbase)
        tri_mesh.append(np.full(len(t), j))
        vbase += len(p)
    attrs = {k: np.concatenate(v) for k, v in cols.items() if v}
    tris = np.concatenate(tri_list)
    tmesh = np.concatenate(tri_mesh)
    lighter = Lighter(s, lights, attrs["pos"], tris)
    budget = max(0, int(s.get("max_triangles") or MAX_TRIANGLES) - sum(len(m["tris"]) for m in meshes))
    detail = float(s["detail"] or 0)
    light = lighter(attrs["pos"], attrs["nrm"])
    for _ in range(PASSES if detail > 0 else 0):
        if budget <= 0:
            break
        p, n = attrs["pos"], attrs["nrm"]
        e = np.stack([np.linalg.norm(p[tris[:, (i + 1) % 3]] - p[tris[:, i]], axis=1) for i in range(3)], 1)
        emax = e.max(1)
        longest = e.argmax(1)
        cand = np.nonzero(emax > 0.2 * detail)[0]
        if not len(cand):
            break
        t = tris[cand]
        # sample the centre and the edge midpoints; compare with the corners' blend
        pts, nrms, ref = [], [], []
        for wts in ((1 / 3, 1 / 3, 1 / 3), (0.5, 0.5, 0.0), (0.0, 0.5, 0.5), (0.5, 0.0, 0.5)):
            pts.append(sum(wts[j] * p[t[:, j]] for j in range(3)))
            nn = sum(wts[j] * n[t[:, j]] for j in range(3))
            nrms.append(nn / np.maximum(np.linalg.norm(nn, axis=1, keepdims=True), 1e-9))
            ref.append(sum(wts[j] * light[t[:, j]] for j in range(3)))
        got = lighter(np.concatenate(pts), np.concatenate(nrms))
        err = np.abs(got - np.concatenate(ref)).max(1).reshape(4, -1).max(0)
        which = np.unique(np.concatenate([cand[err > ERROR], cand[emax[cand] > detail * BIG]]))
        if not len(which):
            break
        if len(which) > budget:
            which = which[np.argsort(-emax[which])][:budget]
        keep = np.ones(len(tris), bool)
        keep[which] = False
        attrs, tris, base = _split(attrs, tris, which, longest)
        tmesh = np.concatenate([tmesh[keep], tmesh[which], tmesh[which]])
        light = np.concatenate([light, lighter(attrs["pos"][base:], attrs["nrm"][base:])])
        budget -= len(which)
    # back into the scene's meshes
    order = np.argsort(tmesh, kind="stable")
    bounds = np.searchsorted(tmesh[order], np.arange(len(lit) + 1))
    total_v = 0
    for j, i in enumerate(lit):
        t = tris[order[bounds[j]:bounds[j + 1]]]
        used, inv = np.unique(t.reshape(-1), return_inverse=True)
        m = dict(meshes[i])
        m["pos"] = [tuple(x) for x in attrs["pos"][used].tolist()]
        if meshes[i].get("nrm"):
            m["nrm"] = [tuple(x) for x in attrs["nrm"][used].tolist()]
        for k in ("uv", "col"):
            if meshes[i].get(k):
                m[k] = [tuple(x) for x in attrs[k][used].tolist()]
        m["tris"] = [tuple(x) for x in inv.reshape(-1, 3).tolist()]
        m["_light"] = [tuple(x) for x in light[used].tolist()]
        meshes[i] = m
        total_v += len(used)
    if log:
        log(f"lighting: {total_v} vertices, {len(tris)} triangles, {len(lights)} light(s)"
            + (", sun shadows" if s["shadows"] else ""))
    return dict(scene, meshes=meshes)
