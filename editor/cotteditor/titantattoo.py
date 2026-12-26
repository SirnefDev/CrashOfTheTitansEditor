"""The studio's Tattoos tab: the titan's skin while Crash controls it, and which parts of it glow (cotlib/tattoo.py)."""
import base64
import math
import time

import moderngl
import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout
from cotlib import tattoo

IMAGES = "Images (*.png *.jpg *.jpeg *.bmp *.tga)"
SLOTS = (("jacked","Jacked texture","The titan's whole texture with the tattoos painted on. It replaces the normal "
                                    "texture while Crash controls the titan."),
         ("mask","Glow mask","Black and white: white = this part glows in and out, black = it stays lit. Without a "
                             "mask, everything the jacked texture changes glows."))


def png(path):
    """An image file as PNG bytes, no larger than the game texture will be."""
    img = QImage(path)
    if img.isNull():
        raise ValueError("This image could not be read.")
    if max(img.width(),img.height())>tattoo.MAX_SIZE:
        img = img.scaled(tattoo.MAX_SIZE,tattoo.MAX_SIZE,Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(out,"PNG")
    return bytes(out.data())


class Overlay:
    """The jacked look over the preview's model: the steady parts, and the glowing ones at the game's pulse."""
    def __init__(self):
        self.on = False
        self.pending = None
        self.textures = []

    def set(self,layers):
        self.pending = layers or ()

    def upload(self,ctx):
        for t in self.textures:
            t.release()
        self.textures = []
        if self.pending:
            _normal,jacked,changed,glow = self.pending
            h,w = changed.shape
            for part in (changed & ~glow,glow):
                rgba = np.dstack([jacked,np.where(part,255,0).astype("u1")])[::-1]
                t = ctx.texture((w,h),4,rgba.tobytes())
                t.build_mipmaps()
                self.textures.append(t)
        self.pending = None

    def draw(self,preview):
        if self.pending is not None:
            self.upload(preview.ctx)
        if not self.on or not self.textures:
            return
        ctx = preview.ctx
        # sub_822212C0: 0.5 + 0.25 * (1 + cos 2t)
        glow = .75+.25*math.cos(2*time.monotonic())
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = (moderngl.SRC_ALPHA,moderngl.ONE_MINUS_SRC_ALPHA,moderngl.ONE,moderngl.ONE_MINUS_SRC_ALPHA)
        ctx.depth_func = "<="
        for texture,alpha in zip(self.textures,(1.,glow)):
            preview.program["u_color"].value = (1,1,1,alpha)
            texture.use(0)
            preview.mesh.render()
        ctx.depth_func = "<"
        ctx.disable(moderngl.BLEND)
        preview.program["u_color"].value = (1,1,1,1)


def refresh(studio):
    """Preview textures of the current images; returns (layers or None, error text)."""
    layers,error = None,""
    if tattoo.active(studio.cfg):
        try:
            layers = tattoo.layers(studio.model.image,studio.cfg["tattoos"])
        except ValueError as e:
            error = str(e)
    studio.preview.tattoos.set(layers)
    studio.preview.update()
    return layers,error


def check(cfg):
    images = cfg.get("tattoos") or {}
    if images.get("mask") and not images.get("jacked"):
        raise ValueError("The glow mask needs a jacked texture too. Add it in the Tattoos tab, or remove the mask.")


def form(studio,f):
    cfg,views = studio.cfg,{}
    status = QLabel()
    status.setWordWrap(True)

    def show():
        images = cfg.get("tattoos") or {}
        for kind,(view,remove) in views.items():
            pix = QPixmap()
            if images.get(kind):
                pix.loadFromData(base64.b64decode(images[kind]))
                view.setPixmap(pix.scaled(150,150,Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
            else:
                view.setText("None" if kind=="jacked" else "None (all changes glow)")
            remove.setEnabled(bool(images.get(kind)))
        layers,error = refresh(studio)
        if error:
            status.setText(error)
        elif layers is None:
            status.setText("The glow mask needs a jacked texture too." if images.get("mask") else
                           "No tattoos: the titan looks the same while Crash controls it.")
        else:
            _n,_j,changed,glow = layers
            text = f"{changed.mean():.0%} of the texture changes when jacked, {glow.mean():.0%} glows in and out."
            if not changed.any():
                text = "The jacked texture is the same as the normal one, so nothing will change in game."
            elif not glow.any():
                text += " The white parts of the glow mask don't touch the tattoos, so nothing will pulse."
            status.setText(text)

    def put(kind,data):
        images = cfg.setdefault("tattoos",{})
        if data is None:
            images.pop(kind,None)
        else:
            images[kind] = base64.b64encode(data).decode()
        if not images:
            cfg.pop("tattoos")
        show()

    def replace(kind,label):
        path,_ = QFileDialog.getOpenFileName(studio,label,"",IMAGES)
        if path:
            try:
                put(kind,png(path))
            except ValueError as e:
                QMessageBox.warning(studio,"Tattoos",str(e))

    def save_normal():
        path,_ = QFileDialog.getSaveFileName(studio,"Save the normal texture","Titan_normal.png","PNG (*.png)")
        if path:
            with open(path,"wb") as out:
                out.write(studio.model.image)

    def button(text,fn):
        b = QPushButton(text)
        b.setAutoDefault(False)
        b.clicked.connect(lambda:fn())
        return b

    intro = QLabel("How the titan looks once Crash has jacked it. Save the normal texture, paint the tattoos over it, "
                   "and load it here with a glow mask in the same layout.")
    intro.setWordWrap(True)
    f.addRow(intro)
    f.addRow(button("Save normal texture…",save_normal))
    for kind,label,tip in SLOTS:
        view = QLabel()
        view.setObjectName("tattoo_"+kind)
        view.setFixedSize(156,156)
        view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        view.setWordWrap(True)
        view.setStyleSheet("border: 1px solid #555;")
        remove = button("Remove",lambda k=kind:put(k,None))
        views[kind] = view,remove
        note = QLabel(tip)
        note.setWordWrap(True)
        side = QVBoxLayout()
        side.addWidget(note)
        side.addWidget(button("Choose image…",lambda k=kind,t=label:replace(k,t)))
        side.addWidget(remove)
        side.addStretch()
        row = QHBoxLayout()
        row.addWidget(view)
        row.addLayout(side,1)
        f.addRow(QLabel(f"<b>{label}</b>"))
        f.addRow(row)
    f.addRow(status)
    always = QCheckBox("Show the tattoos in the preview on the other tabs too")
    always.setChecked(getattr(studio,"tattoos_always",False))
    always.toggled.connect(lambda on:setattr(studio,"tattoos_always",on))
    f.addRow(always)
    studio.set_tattoo = put
    show()
