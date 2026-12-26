"""Tattoos of fully custom titans: how the skin looks while Crash controls the titan (docs/RESEARCH.md §51).

The game draws a titan's skin as a 256-colour texture and changes its *palette*: normal_skin_1 while it is an enemy,
blended to jacked_skin_1 when Crash jacks it. The blend rises to 0.5 in a quarter second, then swings between 0.5 and
1.0 (sub_822212C0) - the tattoos glowing in and out. A custom titan's skin was a plain PNG, which has no palette.

cfg["tattoos"] = {"jacked": PNG (base64): the whole skin with the tattoos on it, "mask": PNG or None: white = this
part glows in and out, black = the jacked texture just replaces the normal one}. No mask: everything the jacked
texture changes glows, as on the game's own titans. Colour slots that must not glow carry alpha 254 in the jacked
palette, which the editor's runtime reads (cott/tattoos.cpp); on another runtime they glow like the rest.
"""
import base64
import struct

import numpy as np

from . import geom, p3d, titans

CHANGED = 12            # a pixel whose colour moves less than this (0-255, any channel) is the same skin
STEADY = 254            # jacked palette alpha of the slots that don't glow (cott/tattoos.cpp)
MAX_SIZE = 1024


def active(cfg):
    return bool((cfg.get("tattoos") or {}).get("jacked"))


def names(key):
    """The texture is found by its normal palette's name (as in the game's data), so they share one."""
    return key+"_normal.bmp",key+"_jacked.bmp"


def image(data):
    from PySide6.QtGui import QImage
    img = QImage.fromData(data)
    if img.isNull():
        raise ValueError("The tattoo image could not be read.")
    return img


def pixels(img,w,h):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    if (img.width(),img.height())!=(w,h):
        img = img.scaled(w,h,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(bytes(img.constBits()),"u1").reshape(h,w,4)[:,:,:3].copy()


def layers(base_png,tattoos):
    """(normal, jacked RGB arrays, changed, glow boolean arrays) at the larger size of the two skins."""
    base,jacked = image(base_png),image(base64.b64decode(tattoos["jacked"]))
    def size(a,b):
        return min(MAX_SIZE,2**round(np.log2(max(a,b,8))))
    w,h = size(base.width(),jacked.width()),size(base.height(),jacked.height())
    normal,jack = pixels(base,w,h),pixels(jacked,w,h)
    changed = np.abs(normal.astype("i2")-jack).max(2)>=CHANGED
    glow = changed.copy()
    if tattoos.get("mask"):
        glow &= pixels(image(base64.b64decode(tattoos["mask"])),w,h).mean(2)>=128
    return normal,jack,changed,glow


def _cluster(x,k):
    """k-means of colours (n, 3 or 6): (centres, label per row). Rare colours keep some weight (sqrt)."""
    uniq,inverse,count = np.unique(x,axis=0,return_inverse=True,return_counts=True)
    inverse = inverse.reshape(-1)
    uniq = uniq.astype("f4")
    if len(uniq)<=k:
        return uniq,inverse
    rng = np.random.default_rng(1)
    weight = np.sqrt(count)
    if len(uniq)>20000:
        pick = rng.choice(len(uniq),20000,replace=False,p=weight/weight.sum())
        fit,fit_weight = uniq[pick],np.ones(20000,"f4")
    else:
        fit,fit_weight = uniq,weight.astype("f4")
    def nearest(points,centres):
        out = np.empty(len(points),"i4")
        for i in range(0,len(points),65536):
            p = points[i:i+65536]
            out[i:i+65536] = ((centres**2).sum(1)-2*p@centres.T).argmin(1)
        return out
    centres = fit[rng.choice(len(fit),k,replace=False,p=fit_weight/fit_weight.sum())].copy()
    for _ in range(16):
        label = nearest(fit,centres)
        total = np.bincount(label,fit_weight,k)
        for c in range(x.shape[1]):
            centres[:,c] = np.where(total>0,np.bincount(label,fit_weight*fit[:,c],k)/np.maximum(total,1e-9),centres[:,c])
        empty = np.flatnonzero(total==0)
        if len(empty):          # an unused centre goes to the worst-served colours
            error = ((fit-centres[label])**2).sum(1)*fit_weight
            centres[empty] = fit[np.argsort(-error)[:len(empty)]]
    return centres,nearest(uniq,centres)[inverse]


def _budget(groups):
    """Colour slots per group (sum 256): everything if it fits, else by size and variety."""
    need = np.array([min(256,len(np.unique(g,axis=0))) for g in groups])
    if need.sum()<=256:
        return need
    weight = np.array([np.sqrt(len(g))*(g.astype("f4").std(0).sum()+1) for g in groups])
    slots = np.minimum(need,np.maximum(np.minimum(need,16),256*weight/weight.sum())).astype(int)
    while slots.sum()>256:
        slots[slots.argmax()] -= 1
    while slots.sum()<256:
        room = np.where(slots<need,weight/np.maximum(slots,1),-1)
        slots[room.argmax()] += 1
    return slots


def build(normal,jacked,changed,glow):
    """(indices, normal palette, jacked palette BGRA) from layers(): one 256-colour texture for both looks."""
    masks = [m.reshape(-1) for m in (~changed,changed&~glow,glow)]
    a,b = normal.reshape(-1,3),jacked.reshape(-1,3)
    parts = [(kind,m) for kind,m in enumerate(masks) if m.any()]
    groups = [a[m] if kind==0 else np.hstack([a[m],b[m]]) for kind,m in parts]
    index = np.zeros(len(a),"u1")
    p0 = np.zeros((256,4),"u1")
    p0[:,3] = 255
    p1 = p0.copy()
    start = 0
    for (kind,m),group,count in zip(parts,groups,_budget(groups)):
        centres,label = _cluster(group,int(count))
        index[m] = start+label
        rgb = np.clip(np.rint(centres),0,255).astype("u1")
        end = start+len(rgb)
        p0[start:end,:3] = rgb[:,2::-1]
        p1[start:end,:3] = rgb[:,-1:-4:-1]
        if kind==1:
            p1[start:end,3] = STEADY
        start = end
    return index.tobytes(),p0.tobytes(),p1.tobytes()


def apply(gd,chunks,key,base_png,tattoos,source):
    """Turn a custom model's PNG skin (customtitan.model_chunks) into a palette skin. Returns its palette chunks,
    which go first in the package. source: the game titan whose indexed texture is the template."""
    normal,jacked,changed,glow = layers(base_png,tattoos)
    h,w = changed.shape
    index,p0,p1 = build(normal,jacked,changed,glow)
    skin,jack = names(key)
    raw = gd.read(gd.template_package(source))
    template = titans.find_texture_chunk(raw,source.split(":")[-1]+"_normal.bmp")
    at = next(i for i,c in enumerate(chunks) if c.id==titans.TEXTURE)
    chunks[at] = titans.indexed_texture_chunk(template,skin,w,h,index,p0)
    for shader in (c for c in chunks if c.id==geom.SHADER):
        for param in shader.find_all(geom.SHADER_TEX):
            if param.data[:4]==b"TEX\0":
                param.data = param.data[:4]+p3d.pack_pstr(skin)
    return [titans.palette_chunk(skin,p0),titans.palette_chunk(jack,p1)]
