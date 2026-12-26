"""Titan Maker: custom titans = copies of a character template with their own stats and repainted textures.

project["titans"] = [{"name": "Characters:MyBattler", "source": "Characters:Battler",
                      "stats": {"m_Behaviour.field": value},          only the changed ones
                      "textures": {"battler.tga": {"mips": [{w, h, png (base64), alpha}]}}}]
Export (core.build_titans) copies the template in script/SpawnableTemplateActor.blua and, for repaints, adds a
renamed copy of the source's model whose materials use the new textures (the source titan is untouched).
"""
import base64
import json
import os
import re

from PySide6.QtCore import Qt, QBuffer, QByteArray, QUrl
from PySide6.QtGui import QImage, QPixmap, QUndoCommand, QDesktopServices, QColor
from PySide6.QtWidgets import QColorDialog
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QLabel, QLineEdit, QComboBox,
    QFormLayout, QGroupBox, QDoubleSpinBox, QCheckBox, QScrollArea, QDialog, QDialogButtonBox, QMessageBox,
    QTreeWidget, QTreeWidgetItem, QHeaderView, QFileDialog, QInputDialog, QSplitter)

from cotlib import geom, p3d, titans as titansmod
from . import core
from .qtsafe import set_scroll_widget

KEY_STATS = [
    ("m_DamageableBehaviour.current_hitpoints_max_number", "Health"),
    ("m_DamageableBehaviour.current_shieldpoints_max_number", "Block strength (shield)"),
    ("m_CombatBehaviour.attack_power_number", "Attack power"),
    ("m_DamagerBehaviour.damage_multiplier_number", "Damage multiplier"),
    ("m_JackingBehaviour.current_staminapoints_max_number", "Stamina (stun resistance)"),
    ("m_JackingBehaviour.stamina_recovery_rate_number", "Stamina recovery rate"),
    ("m_SpecialAttackChargeUpBehaviour.charge_up_rate_number", "Special attack charge rate"),
    ("m_NPCAwarenessBehaviour.aggro_frustum_dist_number", "Sight distance"),
    ("m_SpawnerBehaviour.num_to_generate_1_number", "Mojo dropped"),
    ("m_ProjectileLauncherBehaviour.num_projectiles_number", "Projectiles per attack"),
]
PROJECTILE = "m_ProjectileLauncherBehaviour.projectile_gameobject"
PROJECTILE_STATS = [
    ("m_DamagerBehaviour.damage_multiplier_number", "Damage multiplier"),
    ("m_DamagerBehaviour.damage_modifier_number", "Damage bonus"),
    ("m_DamagerBehaviour.strength_modifier_number", "Hit strength bonus"),
    ("m_ExplosionBehaviour.damage_number", "Explosion damage"),
    ("m_ExplosionBehaviour.strength_number", "Explosion strength"),
    ("m_ExplosionBehaviour.max_size_number", "Explosion size"),
    ("m_ExplosionBehaviour.power_number", "Explosion power"),
    ("m_ExplosionBehaviour.time_number", "Explosion time"),
    ("m_PhysicsBehaviour.gravity_enabled_state", "Falls (gravity)"),
    ("m_PhysicsBehaviour.is_bouncy_state", "Bouncy"),
    ("m_PhysicsBehaviour.dont_slide_downhill_state", "Don't slide downhill"),
]
EFFECT_FIELDS = ("m_DamagerBehaviour.default_hit_effect_entity", "m_ExplosionBehaviour.explosion_effect_entity")


def is_projectile(name):
    return (name or "").startswith("Weapons:")
PROJ_PREFIX = ".:_Templates:"
OUT_DIR = os.path.join(core.ROOT, "Data", "TitanMaker")


class TitansEditCommand(QUndoCommand):
    def __init__(self, win, before, after, text):
        super().__init__(text)
        self.win, self.before, self.after = win, before, after

    def redo(self):
        self.win.set_titans(json.loads(json.dumps(self.after)))

    def undo(self):
        self.win.set_titans(json.loads(json.dumps(self.before)))


def qimage(img):
    """QImage from geom.decode_texture output (PNG bytes or ('rgba', w, h, bytes))."""
    if img is None:
        return None
    if isinstance(img, tuple):
        return QImage(img[3], img[1], img[2], QImage.Format.Format_RGBA8888).copy()
    q = QImage()
    q.loadFromData(img)
    return q


def png_bytes(q):
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    q.save(buf, "PNG")
    return bytes(ba)


def make_mips(q):
    """[{w, h, png, alpha}] down to 8x8, like the game's own PNG textures."""
    alpha = q.hasAlphaChannel()
    q = q.convertToFormat(QImage.Format.Format_RGBA8888 if alpha else QImage.Format.Format_RGB888)
    out = []
    while True:
        out.append({"w": q.width(), "h": q.height(), "png": base64.b64encode(png_bytes(q)).decode(), "alpha": alpha})
        if min(q.width(), q.height()) <= 8:
            break
        q = q.scaled(max(1, q.width() // 2), max(1, q.height() // 2), Qt.AspectRatioMode.IgnoreAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)
    return out


def pow2(n):
    p = 8
    while p * 2 <= n and p < 1024:
        p *= 2
    return p


class TitanPanel(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cur = None
        self._fmap = {}
        self._tex_cache = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        custom = QHBoxLayout()
        for label, sample in (("Import custom GLB…",False),("Create Tiny example",True)):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, use_tiny=sample:self.custom_species(use_tiny))
            custom.addWidget(b)
        lay.addLayout(custom)
        bar = QHBoxLayout()
        for text, slot in (("New titan…", self.new_titan), ("New projectile…", lambda: self.new_titan("projectile")),
                           ("Duplicate", self.duplicate), ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
        lay.addLayout(bar)
        split = QSplitter(Qt.Orientation.Vertical)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self._list_changed())
        split.addWidget(self.list)
        self.form = QScrollArea()
        self.form.setWidgetResizable(True)
        split.addWidget(self.form)
        split.setSizes([110, 700])
        lay.addWidget(split)
        self.refresh()

    # -- data -------------------------------------------------------------------------------------
    def titans(self):
        return self.win.project.get("titans", [])

    def current(self):
        return next((t for t in self.titans() if t["name"] == self.cur), None)

    def edit(self, text, fn, rebuild=True):
        before = json.loads(json.dumps(self.titans()))
        after = json.loads(json.dumps(before))
        t = next((x for x in after if x["name"] == self.cur), None)
        if fn(t, after) is False:
            return
        self._keep_form = not rebuild
        try:
            self.win.undo.push(TitansEditCommand(self.win, before, after, text))
        finally:
            self._keep_form = False

    def field_map(self, source):
        if source not in self._fmap:
            script = self.win.gd.read(titansmod.SCRIPT)
            self._fmap[source] = {f"{f['behaviour']}.{f['field']}": f for f in titansmod.field_map(script, source)}
        return self._fmap[source]

    def sources(self, kind="titan"):
        if kind == "projectile":
            return sorted(t["name"] for t in self.win._templates
                          if t["name"].startswith("Weapons:Projectile:") and not t.get("custom"))
        return sorted(t["name"] for t in self.win._templates
                      if t["name"].startswith("Characters:") and t.get("package") and not t.get("custom"))

    def projectiles(self):
        """Every projectile a titan can shoot: the game's and the custom ones."""
        return sorted(t["name"] for t in self.win._templates if t["name"].startswith("Weapons:Projectile:"))

    def effects(self):
        """Hit / explosion effect names the game's projectiles use (they come with those projectiles' packages)."""
        out = set()
        for p in self.sources("projectile"):
            fm = self.field_map(p)
            for k in EFFECT_FIELDS:
                v = fm.get(k, {}).get("value")
                if v:
                    out.add(v)
        return sorted(out)

    def model_info(self, source):
        """(package bytes, drawable, [(shader, texture)])"""
        gd = self.win.gd
        pkg = gd.read(gd.template_package(source))
        drawable = self.field_map(source)["m_RenderBehaviour.drawable_entity"]["value"]
        return pkg, drawable, titansmod.model_textures(pkg, drawable)

    def skin_info(self, source, variant=None):
        """Palette skin of one variant of a titan {w, h, body, glow, mask, texture, variant} or None (no palette
        skin). variant None = the first variant with tattoos (Battler: the purple B variant)."""
        key = ("skin", source, variant)
        if key not in self._tex_cache:
            fm = self.field_map(source)
            pkg = self.win.gd.read(self.win.gd.template_package(source))
            fields = {k.split(".", 1)[1]: f["value"] for k, f in fm.items() if k.startswith("m_RenderBehaviour.")}
            self._tex_cache[key] = titansmod.titan_skin(pkg, fields, variant)
        return self._tex_cache[key][0]

    def skin_variants(self, source):
        self.skin_info(source)
        return self._tex_cache[("skin", source, None)][1]

    def set_skin_variant(self, n):
        t = self.current()
        if t is None or t.get("skin_variant") == n:
            return

        def fn(x, L):
            x["skin_variant"] = n
            for k in ("body", "glow", "mask"):     # images painted on another variant no longer apply
                (x.get("skin") or {}).pop(k, None)
            if not x.get("skin"):
                x.pop("skin", None)
        if t.get("skin") and QMessageBox.question(
                self, "Titan Maker", "Switching the starting skin resets the body / tattoo images. Continue?")                 != QMessageBox.StandardButton.Yes:
            self.build_form()
            return
        self.edit(f"skin variant {n}", fn)

    def skin_images(self, t):
        """{body, mask, glow: QImage} for a custom titan (its own images or the source's)."""
        info = self.skin_info(t["source"], t.get("skin_variant"))
        if info is None:
            return None
        w, h = info["w"], info["h"]
        out = {}
        for kind in ("body", "glow", "mask"):
            b64 = (t.get("skin") or {}).get(kind)
            if b64:
                q = QImage()
                q.loadFromData(base64.b64decode(b64))
            elif kind == "mask":
                q = QImage(info["mask"], w, h, w, QImage.Format.Format_Grayscale8).copy()
            else:
                q = QImage(info[kind], w, h, QImage.Format.Format_RGBA8888).copy()
            out[kind] = q
        return out

    def _set_skin(self, kind, q, text):
        info = self.skin_info(self.current()["source"])
        if q.width() != info["w"] or q.height() != info["h"]:
            q = q.scaled(info["w"], info["h"], Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
        if kind == "mask":
            q = q.convertToFormat(QImage.Format.Format_Grayscale8)
        b64 = base64.b64encode(png_bytes(q)).decode()

        def fn(x, L):
            sk = x.setdefault("skin", {})
            sk[kind] = b64
            if kind != "body" and "body" not in sk:      # the export rebuilds the skin when a body is present
                imgs = self.skin_images(x)
                sk["body"] = base64.b64encode(png_bytes(imgs["body"])).decode()
        self.edit(text, fn)

    def replace_skin(self, kind):
        label = {"body": "body (normal look)", "mask": "tattoo shape (white = tattoo)",
                 "glow": "tattoo glow colours (used where the shape is white)"}[kind]
        path, _ = QFileDialog.getOpenFileName(self, f"New {label}", OUT_DIR, "Images (*.png *.jpg *.bmp *.tga)")
        if not path:
            return
        q = QImage(path)
        if q.isNull():
            QMessageBox.warning(self, "Titan Maker", "Could not read that image.")
            return
        self._set_skin(kind, q, f"skin {kind}")

    def tattoo_colour(self):
        t = self.current()
        c = QColorDialog.getColor(QColor(255, 0, 255), self, "Tattoo glow colour")
        if not c.isValid():
            return
        imgs = self.skin_images(t)
        orig = imgs["glow"].convertToFormat(QImage.Format.Format_RGBA8888)
        w, h = orig.width(), orig.height()
        src = bytes(orig.constBits())[:w * h * 4]
        out = bytearray(w * h * 4)
        cr, cg, cb = c.red(), c.green(), c.blue()
        for i in range(0, w * h * 4, 4):        # keep the glow's shading, change its colour
            lum = (0.299 * src[i] + 0.587 * src[i + 1] + 0.114 * src[i + 2]) / 255.0
            k = 0.45 + 0.75 * lum
            out[i:i + 4] = bytes((min(255, int(cr * k)), min(255, int(cg * k)), min(255, int(cb * k)), 255))
        q = QImage(bytes(out), w, h, QImage.Format.Format_RGBA8888).copy()
        self._set_skin("glow", q, "tattoo colour")

    def reset_skin(self, kind=None):
        def fn(x, L):
            if not x.get("skin"):
                return False
            if kind is None:
                x.pop("skin")
            else:
                x["skin"].pop(kind, None)
                if set(x["skin"]) <= {"body"} and kind == "body":
                    x.pop("skin")
        self.edit("reset skin", fn)

    def texture_image(self, source, name):
        key = (source, name)
        if key not in self._tex_cache:
            pkg = self.win.gd.read(self.win.gd.template_package(source))
            best = None
            for c in p3d.load(pkg).children:
                if c.id == geom.TEXTURE:
                    n, img = geom.decode_texture(c)
                    q = qimage(img) if n == name else None
                    if q is not None and (best is None or q.width() * q.height() > best.width() * best.height()):
                        best = q
            self._tex_cache[key] = best
        return self._tex_cache[key]

    # -- actions ----------------------------------------------------------------------------------
    def custom_species(self, use_tiny=False, existing=None):
        from .titanstudio import Studio
        from cotlib import customtitan, tiny, rig
        from pathlib import Path
        try:
            if existing is None:
                if use_tiny:
                    data = rig.glb(tiny.animate(tiny.extract(self.win.gd)))
                    suggested = "TinyTitan"
                else:
                    path,_ = QFileDialog.getOpenFileName(self,"Import a rigged titan",OUT_DIR,"Binary glTF (*.glb)")
                    if not path:
                        return
                    data = Path(path).read_bytes()
                    suggested = Path(path).stem
                name,ok = QInputDialog.getText(self,"New species","Unique template name",text=suggested)
                if not ok:
                    return
                if not re.fullmatch(r"[a-zA-Z0-9_]{1,40}",name):
                    raise ValueError("Use 1–40 letters, numbers or underscores.")
                if any(t["name"].lower()=="characters:"+name.lower() for t in self.win._templates):
                    raise ValueError("A character already uses this name.")
                record = customtitan.create(name,data,tiny_preset=use_tiny)
            else:
                record = existing
            dialog = Studio(self.win,record)
            accepted = dialog.exec()
            dialog.timer.stop()
            dialog.deleteLater()
            if accepted:
                self.cur = record["name"]
                if existing is None:
                    record.update(custom_rig=dialog.cfg,stats=dialog.stats)
                    self.edit("add custom species",lambda _,items:items.append(record))
                else:
                    self.edit("edit custom species",lambda t,_:t.update(custom_rig=dialog.cfg,stats=dialog.stats))
        except Exception as e:
            QMessageBox.warning(self,"Custom titan",str(e))

    def new_titan(self, kind="titan"):
        proj = kind == "projectile"
        d = QDialog(self)
        d.setWindowTitle("New projectile" if proj else "New titan")
        f = QFormLayout(d)
        src = QComboBox()
        src.addItems(self.sources(kind))
        src.setCurrentText("Weapons:Projectile:BattlerSpecial" if proj else "Characters:Battler")
        name = QLineEdit()
        name.setPlaceholderText("e.g. BigTornado" if proj else "e.g. RedBattler")
        f.addRow("Copy of", src)
        f.addRow("New name", name)
        f.addRow(QLabel("The copy keeps the source's look and flight; you change its damage and explosion." if proj else
                        "The copy uses the source's model, animations, moves and sounds; you change its stats and "
                        "paint its textures."))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if not d.exec():
            return
        short = re.sub(r"[^A-Za-z0-9_]", "", name.text().strip()) or src.currentText().split(":")[-1] + "Copy"
        full = f"Weapons:Projectile:{short}" if proj else f"Characters:{short}"
        if full in {t["name"] for t in self.win._templates} or full in {t["name"] for t in self.titans()}:
            QMessageBox.warning(self, "Titan Maker", f"{full} already exists.")
            return
        self.cur = full
        self.edit(f"new {kind} {short}", lambda t, L: L.append({"name": full, "source": src.currentText(),
                                                                 "stats": {}, "textures": {}}))
        self.win.log(f"projectile {full}: copy of {src.currentText()}. Pick it as a titan's projectile in the "
                     "Titan Maker." if proj else
                     f"titan {full}: copy of {src.currentText()}. Use it like any enemy (Objectives > + Enemy, "
                     "Replace…).")

    def duplicate(self):
        t = self.current()
        if t is None:
            return
        short, ok = QInputDialog.getText(self, "Duplicate titan", "Name of the copy:",
                                         text=t["name"].split(":")[-1] + "2")
        short = re.sub(r"[^A-Za-z0-9_]", "", short or "")
        if not ok or not short:
            return
        full = f"Characters:{short}"
        if full in {x["name"] for x in self.win._templates}:
            QMessageBox.warning(self, "Titan Maker", f"{full} already exists.")
            return
        c = json.loads(json.dumps(t))
        c["name"] = full
        self.cur = full
        self.edit(f"duplicate titan {t['name']}", lambda _t, L: L.append(c))

    def delete(self):
        t = self.current()
        if t is None:
            return
        users = [lvl for lvl, L in self.win.project.get("levels", {}).items()
                 if t["name"] in json.dumps(L)]
        if users and QMessageBox.question(self, "Titan Maker", f"{t['name']} is used in {', '.join(users)}. "
                                          "Delete it anyway? (those enemies will fail to spawn)") \
                != QMessageBox.StandardButton.Yes:
            return
        name = t["name"]
        self.cur = None
        self.edit(f"delete titan {name}", lambda _t, L: L.remove(next(x for x in L if x["name"] == name)))

    def set_stat(self, key, value):
        t = self.current()
        if t is None:
            return
        orig = self.field_map(t["source"]).get(key, {}).get("value")

        def fn(x, L):
            same = (value == orig) or (isinstance(value, float) and isinstance(orig, float) and abs(value - orig) < 1e-6)
            if same:
                if key not in x["stats"]:
                    return False
                x["stats"].pop(key)
            else:
                if x["stats"].get(key) == value:
                    return False
                x["stats"][key] = value
        self.edit(f"{t['name'].split(':')[-1]}: {key.split('.')[-1]}", fn, rebuild=False)

    def replace_texture(self, tex):
        t = self.current()
        path, _ = QFileDialog.getOpenFileName(self, f"New image for {tex}", OUT_DIR, "Images (*.png *.jpg *.bmp *.tga)")
        if not path:
            return
        q = QImage(path)
        if q.isNull():
            QMessageBox.warning(self, "Titan Maker", "Could not read that image.")
            return
        orig = self.texture_image(t["source"], tex)
        w, h = q.width(), q.height()
        if (w & (w - 1)) or (h & (h - 1)) or max(w, h) > 1024:     # the game's textures are powers of two
            w, h = (orig.width(), orig.height()) if orig is not None else (pow2(w), pow2(h))
            q = q.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.win.log(f"{os.path.basename(path)} resized to {w}x{h} (textures must be powers of two)")
        mips = make_mips(q)
        self.edit(f"repaint {tex}", lambda x, L: x["textures"].__setitem__(tex, {"mips": mips, "file": path}))

    def reset_texture(self, tex):
        self.edit(f"reset {tex}", lambda x, L: x["textures"].pop(tex, None) is not None or False)

    def dump_textures(self):
        """Write the source titan's textures as PNG: model textures (what you repaint) + its skin palettes
        rendered over the skin texture (normal / jacked = tattoo markings) + a tattoo mask."""
        t = self.current()
        if t is None:
            return
        src = t["source"]
        short = src.split(":")[-1]
        out = os.path.join(OUT_DIR, short)
        os.makedirs(out, exist_ok=True)
        pkg, drawable, texs = self.model_info(src)
        written = []
        for _shader, tex in texs:
            q = self.texture_image(src, tex)
            if q is not None:
                p = os.path.join(out, f"{tex.rsplit('.', 1)[0]}.png")
                q.save(p)
                written.append(p)
        fm = self.field_map(src)
        skins = [fm[k]["value"] for k in sorted(fm) if k.startswith("m_RenderBehaviour.") and "_skin_" in k]
        pals = titansmod.palettes(pkg)
        sname, info = titansmod.skin_texture(pkg, [s for s in skins if s])
        if info and pals:
            w, h, idx, _pal = info
            normal = {n: p for n, p in pals.items() if "jack" not in n.lower()}
            jacked = {n: p for n, p in pals.items() if "jack" in n.lower()}
            for n, pal in pals.items():
                q = QImage(titansmod.render(idx, pal), w, h, QImage.Format.Format_RGBA8888).copy()
                p = os.path.join(out, f"skin_{n.rsplit('.', 1)[0]}.png")
                q.save(p)
                written.append(p)
            for jn, jp in jacked.items():      # tattoo mask: where the jacked palette differs from its normal one
                base = jn.lower().replace("jacked", "normal")
                np_ = next((p for n, p in normal.items() if n.lower() == base), None)
                if np_ is None:
                    continue
                diff = {i for i in range(256) if jp[i * 4:i * 4 + 3] != np_[i * 4:i * 4 + 3]}
                mask = bytes(255 if i in diff else 0 for i in idx)
                q = QImage(mask, w, h, w, QImage.Format.Format_Grayscale8).copy()
                p = os.path.join(out, f"tattoo_mask_{jn.rsplit('.', 1)[0]}.png")
                q.save(p)
                written.append(p)
        info = self.skin_info(src)
        if info:
            w, h = info["w"], info["h"]
            for kind, fmt, bpl in (("body", QImage.Format.Format_RGBA8888, w * 4),
                                   ("glow", QImage.Format.Format_RGBA8888, w * 4),
                                   ("mask", QImage.Format.Format_Grayscale8, w)):
                p = os.path.join(out, {"body": "SKIN_body.png", "glow": "SKIN_tattoo_glow.png",
                                       "mask": "SKIN_tattoo_shape.png"}[kind])
                QImage(info[kind], w, h, bpl, fmt).copy().save(p)
                written.append(p)
        self.win.log(f"dumped {len(written)} texture(s) of {src} to {out}  (SKIN_*.png = the three skin images)")
        QDesktopServices.openUrl(QUrl.fromLocalFile(out))

    # -- UI ---------------------------------------------------------------------------------------
    def select(self, name):
        self.cur = name
        self.refresh()

    def _list_changed(self):
        it = self.list.currentItem()
        name = it.data(Qt.ItemDataRole.UserRole) if it else None
        if name != self.cur:
            self.cur = name
            self.build_form()

    def refresh(self):
        self.list.blockSignals(True)
        self.list.clear()
        for t in self.titans():
            n = len(t.get("stats", {})) + len(t.get("textures", {})) + (1 if t.get("skin") else 0)
            it = QListWidgetItem(f"{t['name'].split(':')[-1]}   (copy of {t['source'].split(':')[-1]}, {n} change(s))")
            if t.get("custom_rig"):
                it.setText(t["name"].split(":")[-1]+"   ·   Custom species")
            it.setData(Qt.ItemDataRole.UserRole, t["name"])
            self.list.addItem(it)
            if t["name"] == self.cur:
                self.list.setCurrentItem(it)
        if self.cur not in {t["name"] for t in self.titans()}:
            self.cur = None
        self.list.blockSignals(False)
        if not getattr(self, "_keep_form", False):
            self.build_form()

    def _stat_widget(self, key, f, value):
        kind = f["kind"]
        if kind == "number":
            w = QDoubleSpinBox()
            w.setRange(-1e7, 1e7)
            w.setDecimals(3)
            w.setValue(float(value))
            w.editingFinished.connect(lambda k=key, w=w: self.set_stat(k, float(w.value())))
        elif kind == "bool":
            w = QCheckBox()
            w.setChecked(bool(value))
            w.toggled.connect(lambda b, k=key: self.set_stat(k, bool(b)))
        else:
            if isinstance(value, dict):
                value = value.get("enum", "")
            w = QLineEdit(str(value))
            w.editingFinished.connect(lambda k=key, w=w, kind=kind: self.set_stat(
                k, w.text() if kind == "string" else {"enum": w.text()}))
        return w

    def _all_stats(self, t, fm, lay, val):
        stats = t.get("stats", {})
        # all stats
        g = QGroupBox("All stats")
        gv = QVBoxLayout(g)
        tree = QTreeWidget()
        tree.setHeaderLabels(["Field", "Value", "Original"])
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        groups = {}
        for key, fdef in fm.items():
            b, field = key.split(".", 1)
            gi = groups.get(b)
            if gi is None:
                gi = QTreeWidgetItem([b.removeprefix("m_").removesuffix("Behaviour"), "", ""])
                tree.addTopLevelItem(gi)
                groups[b] = gi
            it = QTreeWidgetItem([field, "", titan_fmt(fdef["value"])])
            gi.addChild(it)
            tree.setItemWidget(it, 1, self._stat_widget(key, fdef, val(key)))
            if key in stats:
                it.setForeground(0, Qt.GlobalColor.yellow)
                gi.setExpanded(True)
        tree.setMinimumHeight(360)
        gv.addWidget(tree)
        lay.addWidget(g)

    def _projectile_form(self, t, fm, lay, val):
        stats = t.get("stats", {})
        head = QLabel(f"<h3 style='margin:0'>{t['name']}</h3><span style='color:#8a92a3'>copy of {t['source']}</span>")
        lay.addWidget(head)
        g = QGroupBox("Projectile")
        f = QFormLayout(g)
        for key, label in PROJECTILE_STATS:
            if key not in fm:
                continue
            row = QHBoxLayout()
            row.addWidget(self._stat_widget(key, fm[key], val(key)), 1)
            o = QLabel(f"original {titan_fmt(fm[key]['value'])}")
            o.setStyleSheet("color:#f28c28" if key in stats else "color:#8a92a3")
            row.addWidget(o)
            f.addRow(label, row)
        for key, label in ((EFFECT_FIELDS[0], "Hit effect"), (EFFECT_FIELDS[1], "Explosion effect")):
            if key not in fm:
                continue
            c = QComboBox()
            c.setEditable(True)
            c.addItems([""] + self.effects())
            c.setCurrentText(val(key) or "")
            c.setToolTip("Effects used by the game's projectiles. Effects of other projectiles are loaded with "
                         "them only if a titan in the level uses that projectile.")
            c.activated.connect(lambda _i, k=key, c=c: self.set_stat(k, c.currentText()))
            f.addRow(label, c)
        size = QDoubleSpinBox()
        size.setRange(.1, 10)
        size.setSingleStep(.1)
        size.setDecimals(2)
        size.setSuffix(" ×")
        size.setKeyboardTracking(False)
        size.setValue(float(t.get("size", 1.)))
        size.setToolTip("Scales the projectile's look (particles, glow, mesh) and the sphere it hits with. "
                        "Its physics size and the hit effect stay the game's.")

        def set_size(v):
            def fn(x, _L):
                if abs(x.get("size", 1.) - v) < 1e-6:
                    return False
                if abs(v - 1.) < 1e-6:
                    x.pop("size", None)
                else:
                    x["size"] = round(v, 3)
            self.edit(f"{t['name'].split(':')[-1]}: size", fn, rebuild=False)
        size.valueChanged.connect(set_size)
        f.addRow("Size", size)
        # Launcher fields, set before each shot of this projectile (customtitan.ammo_settings, runtime command)
        from cotlib import customtitan
        ammo = customtitan.ammo_settings(t)

        def set_launcher(field, v):
            def fn(x, _L):
                cur = dict(x.get("launcher") or {})
                if cur.get(field, customtitan.SHOT_AMMO_DEFAULTS[field]) == v:
                    return False
                if v == customtitan.SHOT_AMMO_DEFAULTS[field]:
                    cur.pop(field, None)
                else:
                    cur[field] = v
                if cur:
                    x["launcher"] = cur
                else:
                    x.pop("launcher", None)
            self.edit(f"{t['name'].split(':')[-1]}: {field}", fn, rebuild=False)
        stop = QCheckBox()
        stop.setChecked(bool(ammo["stop_on_damage"]))
        stop.setToolTip("On: the shot ends when it hits something it damages (Parafox, Stinky). "
                        "Off: it goes on through (Battler's).")
        stop.toggled.connect(lambda v: set_launcher("stop_on_damage", bool(v)))
        f.addRow("Stop on damage", stop)
        life = QDoubleSpinBox()
        life.setRange(.1, 99.9)
        life.setSingleStep(.5)
        life.setDecimals(1)
        life.setSuffix(" s")
        life.setKeyboardTracking(False)
        life.setValue(float(ammo["lifetime"]))
        life.setToolTip("How long a shot stays in the world (a held shot's delay is added).")
        life.valueChanged.connect(lambda v: set_launcher("lifetime", round(v, 1)))
        f.addRow("Lifetime", life)
        n = QLabel("Use it on a titan: Titan Maker > the titan > Projectile.")
        n.setWordWrap(True)
        n.setStyleSheet("color:#8a92a3")
        f.addRow(n)
        lay.addWidget(g)
        # effect (VFX) textures: the projectile's own look, and its hit effect
        self._effect_section(t, lay, "fx")
        self._effect_section(t, lay, "hit")

    EFFECT_KINDS = {"fx": ("Effect textures (the projectile's look)", "fx_textures", "fx_colour", "Projectile colour"),
                    "hit": ("Hit effect (when it hits something)", "hit_textures", "hit_colour", "Hit effect colour")}

    def _fx_source(self, t, kind):
        """Template whose packages hold the effect of this kind."""
        return t["source"]

    def _effect_section(self, t, lay, kind):
        title, tkey, ckey, _ptitle = self.EFFECT_KINDS[kind]
        g = QGroupBox(title)
        gv = QVBoxLayout(g)
        try:
            texs = self.fx_textures_of(self._fx_source(t, kind), kind)
        except Exception as e:  # noqa: BLE001
            texs = []
            gv.addWidget(QLabel(f"Could not read the effect: {e}"))
        if kind == "hit":
            n = QLabel(f"Effect {self.hit_effect_of(t['source'])}: your projectile gets its own copy when you change it "
                       "(the original projectile keeps the game's effect).")
            n.setWordWrap(True)
            n.setStyleSheet("color:#8a92a3")
            gv.addWidget(n)
        top = QHBoxLayout()
        tint = QPushButton("Colour…")
        tint.setToolTip("Recolour the whole effect: textures keep their shape, brightness and transparency, and the "
                        "effect's own particle colours change too")
        tint.clicked.connect(lambda: self.tint_fx(None, kind=kind))
        top.addWidget(tint)
        if t.get(tkey) or t.get(ckey):
            ra = QPushButton("Reset all")
            ra.clicked.connect(lambda: self.edit(f"reset {kind}", lambda x, L: (x.pop(tkey, None), x.pop(ckey, None))
                                                 != (None, None) or False))
            top.addWidget(ra)
        dump = QPushButton("Dump textures")
        dump.clicked.connect(lambda: self.dump_fx(t, kind))
        top.addWidget(dump)
        gv.addLayout(top)
        own = t.get(tkey) or {}
        for name in texs:
            row = QHBoxLayout()
            new = own.get(name)
            if new and new.get("mips"):
                q = QImage()
                q.loadFromData(base64.b64decode(new["mips"][0]["png"]))
            else:
                q = self.fx_image(self._fx_source(t, kind), name)
            pic = QLabel()
            pic.setFixedSize(72, 72)
            pic.setStyleSheet("background:#000")
            if q is not None and not q.isNull():
                pic.setPixmap(QPixmap.fromImage(q.scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatio,
                                                         Qt.TransformationMode.SmoothTransformation)))
            row.addWidget(pic)
            col = QVBoxLayout()
            col.addWidget(QLabel(name + ("   <span style='color:#f28c28'>(changed)</span>" if new else "")))
            brow = QHBoxLayout()
            b = QPushButton("Replace with image…")
            b.clicked.connect(lambda _=False, n=name: self.replace_fx(n, kind))
            brow.addWidget(b)
            cb = QPushButton("Colour…")
            cb.clicked.connect(lambda _=False, n=name: self.tint_fx(n, kind=kind))
            brow.addWidget(cb)
            col.addLayout(brow)
            if new:
                r = QPushButton("Back to original")
                r.clicked.connect(lambda _=False, n=name: self.edit(f"reset {n}", lambda x, L, n=n:
                                                                     x[tkey].pop(n, None) is not None or False))
                col.addWidget(r)
            row.addLayout(col, 1)
            gv.addLayout(row)
        if kind == "fx":
            hint = QLabel("Particle textures are usually white/grey shapes tinted by the effect, or coloured glows; "
                          "keep the size and transparency (alpha) for the best result. Sprite-sheet textures "
                          "(e.g. elecball_sequence) hold animation frames side by side - keep the layout.")
            hint.setWordWrap(True)
            hint.setStyleSheet("color:#8a92a3")
            gv.addWidget(hint)
        lay.addWidget(g)

    # -- effect textures ----------------------------------------------------------------------------
    def _fx_index(self, source):
        key = ("fxidx", source)
        if key not in self._tex_cache:
            from cotlib import fx as fxmod, build
            gd = self.win.gd
            groups = build.read_groups(gd.read("levels/GlobalPackages.p3d"))
            pk = {r: gd.read(f"package/{r}.p3d") or gd.read(f"fx/{r}.p3d") for r in groups.get(source, [])}
            self._tex_cache[key] = fxmod.index({k: v for k, v in pk.items() if v})
        return self._tex_cache[key]

    def hit_effect_of(self, source):
        return self.field_map(source).get("m_DamagerBehaviour.default_hit_effect_entity", {}).get("value") or ""

    def fx_textures_of(self, source, kind="fx"):
        from cotlib import fx as fxmod
        idx = self._fx_index(source)
        if kind == "hit":
            hit = self.hit_effect_of(source)
            return fxmod.textures_of_effect(idx, hit) if hit else []
        drawable = self.field_map(source)["m_StatePropBehaviour.drawable_entity"]["value"]
        out = []
        for e in fxmod.stateprop_effects(idx, drawable):
            out += [n for n in fxmod.textures_of_effect(idx, e) if n not in out]
        return out

    def fx_image(self, source, name):
        from cotlib import fx as fxmod
        hit = self._fx_index(source).get((fxmod.TEXTURE, name))
        if hit is None:
            return None
        return qimage(geom.decode_texture(hit[1])[1])

    @staticmethod
    def tinted(q, colour):
        """Recolour an image: hue/saturation from `colour`, brightness from the image, alpha kept."""
        q = q.convertToFormat(QImage.Format.Format_RGBA8888)
        w, h = q.width(), q.height()
        src = bytes(q.constBits())[:w * h * 4]
        cr, cg, cb = colour.red(), colour.green(), colour.blue()
        cm = max(cr, cg, cb, 1)
        out = bytearray(len(src))
        for i in range(0, len(src), 4):
            lum = max(src[i], src[i + 1], src[i + 2]) / 255.0
            k = lum * 255.0 / cm
            out[i] = min(255, int(cr * k))
            out[i + 1] = min(255, int(cg * k))
            out[i + 2] = min(255, int(cb * k))
            out[i + 3] = src[i + 3]
        return QImage(bytes(out), w, h, QImage.Format.Format_RGBA8888).copy()

    def tint_fx(self, name=None, colour=None, kind="fx"):
        """Colour picker: recolour one effect texture, or the whole effect (name None) as one undo step."""
        _title, tkey, ckey, ptitle = self.EFFECT_KINDS[kind]
        t = self.current()
        if colour is None:
            colour = QColorDialog.getColor(QColor(255, 60, 60), self, ptitle)
            if not colour.isValid():
                return
        src = self._fx_source(t, kind)
        names = [name] if name else self.fx_textures_of(src, kind)
        made = {}
        for n in names:
            orig = self.fx_image(src, n)          # always tint the original, so colours don't stack
            if orig is not None:
                made[n] = {"mips": make_mips(self.tinted(orig, colour))}
        rgb = [colour.red(), colour.green(), colour.blue()]

        def fn(x, L):
            x.setdefault(tkey, {}).update(made)
            if name is None:                 # whole effect: the effect's own particle/glow colours too
                x[ckey] = rgb
        self.edit(f"{kind} colour", fn)

    def replace_fx(self, name, kind="fx"):
        path, _ = QFileDialog.getOpenFileName(self, f"New image for {name}", OUT_DIR, "Images (*.png *.jpg *.bmp *.tga)")
        if not path:
            return
        q = QImage(path)
        if q.isNull():
            QMessageBox.warning(self, "Titan Maker", "Could not read that image.")
            return
        self.set_fx_image(name, q, kind)

    def set_fx_image(self, name, q, kind="fx"):
        tkey = self.EFFECT_KINDS[kind][1]
        orig = self.fx_image(self._fx_source(self.current(), kind), name)
        if orig is not None and (q.width(), q.height()) != (orig.width(), orig.height()):
            q = q.scaled(orig.width(), orig.height(), Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
        if not q.hasAlphaChannel() and orig is not None and orig.hasAlphaChannel():
            q = q.convertToFormat(QImage.Format.Format_RGBA8888)
        mips = make_mips(q)
        self.edit(f"{kind} texture {name}", lambda x, L: x.setdefault(tkey, {}).__setitem__(name, {"mips": mips}))

    def dump_fx(self, t, kind="fx"):
        src = self._fx_source(t, kind)
        out = os.path.join(OUT_DIR, src.split(":")[-1] + ("_" + kind if kind != "fx" else ""))
        os.makedirs(out, exist_ok=True)
        n = 0
        for name in self.fx_textures_of(src, kind):
            q = self.fx_image(src, name)
            if q is not None:
                q.save(os.path.join(out, name.rsplit(".", 1)[0] + ".png"))
                n += 1
        self.win.log(f"dumped {n} effect texture(s) of {src} to {out}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(out))

    def build_form(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        t = self.current()
        if t is None:
            lab = QLabel("<b>Titan Maker</b><br><br><b>Custom species</b> · Definitive Edition<br>"
                         "Start with Tiny or import a GLB using the Strong rig names, one skinned mesh and an embedded PNG. "
                         "Assign clips, combo inputs, hit volumes and a tutorial in the custom window.<br><br>"
                         "Make your own titan from an existing one: <b>New titan…</b>, pick "
                         "the titan to copy (e.g. Battler), then change its stats and repaint its textures.<br><br>"
                         "The copy keeps the original's model, animations, moves and sounds, and appears in every "
                         "enemy list (Objectives &gt; + Enemy, Replace…). The original titan is never changed.")
            lab.setWordWrap(True)
            lay.addWidget(lab)
            set_scroll_widget(self.form, w)
            return
        fm = self.field_map(t["source"])
        stats = t.get("stats", {})

        def val(key):
            return stats.get(key, fm[key]["value"]) if key in fm else None

        head = QLabel(f"<h3 style='margin:0'>{t['name']}</h3><span style='color:#8a92a3'>copy of {t['source']}</span>")
        lay.addWidget(head)
        if t.get("custom_rig"):
            head.setText(f"<h3>{t['name']}</h3>Custom species · Strong")
            b = QPushButton("Edit titan…")
            b.setToolTip("Main settings (stats, scale, body and hurtboxes), animations, attacks, behavior and sounds")
            b.clicked.connect(lambda:self.custom_species(existing=t))
            lay.addWidget(b)
            n = QLabel("Its main stats, scale and hurtbox sizes are in this window under Main Settings.")
            n.setWordWrap(True)
            n.setStyleSheet("color:#8a92a3")
            lay.addWidget(n)
            set_scroll_widget(self.form, w)
            return
        if is_projectile(t["name"]):
            self._projectile_form(t, fm, lay, val)
            self._all_stats(t, fm, lay, val)
            set_scroll_widget(self.form, w)
            return
        # key stats
        g = QGroupBox("Main stats")
        f = QFormLayout(g)
        for key, label in KEY_STATS:
            if key not in fm:
                continue
            row = QHBoxLayout()
            ww = self._stat_widget(key, fm[key], val(key))
            row.addWidget(ww, 1)
            o = QLabel(f"original {titan_fmt(fm[key]['value'])}")
            o.setStyleSheet("color:#f28c28" if key in stats else "color:#8a92a3")
            row.addWidget(o)
            f.addRow(label, row)
        if PROJECTILE in fm:
            pc = QComboBox()
            projs = self.projectiles()
            cur = val(PROJECTILE) or ""
            pc.addItems([PROJ_PREFIX + p for p in projs])
            if cur and pc.findText(cur) < 0:
                pc.addItem(cur)
            pc.setCurrentText(cur)
            pc.setToolTip("What the titan's special attack shoots (custom projectiles from New projectile… too). "
                          "Another titan's projectile is loaded with it.")
            pc.activated.connect(lambda _i, pc=pc: self.set_stat(PROJECTILE, pc.currentText()))
            f.addRow("Projectile", pc)
        note = QLabel("Health/damage numbers are the game's own species values; their exact in-game effect per stat "
                      "has not all been measured yet.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a92a3")
        f.addRow(note)
        lay.addWidget(g)
        # skin & tattoos
        info = self.skin_info(t["source"], t.get("skin_variant"))
        g = QGroupBox("Skin && tattoos")
        gv = QVBoxLayout(g)
        if info is None:
            n = QLabel(f"{t['source'].split(':')[-1]} has no tattoo skin in the game data (its model uses a plain "
                       "texture), so only the Textures below can be repainted.")
            n.setWordWrap(True)
            n.setStyleSheet("color:#8a92a3")
            gv.addWidget(n)
        else:
            imgs = self.skin_images(t)
            own = t.get("skin") or {}
            variants = self.skin_variants(t["source"])
            if len(variants) > 1:
                vrow = QHBoxLayout()
                vrow.addWidget(QLabel("Start from skin"))
                vc = QComboBox()
                for v in variants:
                    vc.addItem(f"{v['normal'].rsplit('.', 1)[0]}" + (f"  ({v['tattoos']} tattoo colours)" if v["tattoos"]
                                                                    else "  (no tattoos)"), v["n"])
                vc.setCurrentIndex(max(0, vc.findData(info["variant"])))
                vc.setToolTip("Titans come in colour variants; only some have tattoos when jacked (Battler: the "
                              "purple one). Your titan always uses the skin you make here.")
                vc.activated.connect(lambda _i, vc=vc: self.set_skin_variant(vc.currentData()))
                vrow.addWidget(vc, 1)
                gv.addLayout(vrow)
            prev = QHBoxLayout()
            for title, jacked in (("normal", False), ("jacked (tattoos on)", True)):
                body = imgs["body"].convertToFormat(QImage.Format.Format_RGBA8888)
                if jacked:
                    glow = imgs["glow"].convertToFormat(QImage.Format.Format_RGBA8888)
                    mask = imgs["mask"].convertToFormat(QImage.Format.Format_Grayscale8)
                    from PySide6.QtGui import QPainter
                    glow.setAlphaChannel(mask)
                    p = QPainter(body)
                    p.drawImage(0, 0, glow)
                    p.end()
                col = QVBoxLayout()
                pic = QLabel()
                pic.setPixmap(QPixmap.fromImage(body.scaled(150, 150, Qt.AspectRatioMode.KeepAspectRatio,
                                                            Qt.TransformationMode.SmoothTransformation)))
                col.addWidget(pic)
                col.addWidget(QLabel(title))
                prev.addLayout(col)
            gv.addLayout(prev)
            for kind, label in (("body", "Body (normal look)"), ("mask", "Tattoo shape (white = tattoo)"),
                                ("glow", "Tattoo glow (colours when jacked)")):
                row = QHBoxLayout()
                pic = QLabel()
                pic.setFixedSize(64, 64)
                pic.setPixmap(QPixmap.fromImage(imgs[kind].scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                                                  Qt.TransformationMode.SmoothTransformation)))
                row.addWidget(pic)
                row.addWidget(QLabel(label + ("   <span style='color:#f28c28'>(changed)</span>" if kind in own else "")), 1)
                b = QPushButton("Replace…")
                b.clicked.connect(lambda _=False, k=kind: self.replace_skin(k))
                row.addWidget(b)
                if kind in own:
                    r = QPushButton("Reset")
                    r.clicked.connect(lambda _=False, k=kind: self.reset_skin(k))
                    row.addWidget(r)
                gv.addLayout(row)
            row = QHBoxLayout()
            cb = QPushButton("Tattoo colour…")
            cb.setToolTip("Recolour the glow in one go (keeps its shading)")
            cb.clicked.connect(self.tattoo_colour)
            row.addWidget(cb)
            if own:
                rb = QPushButton("Reset whole skin")
                rb.clicked.connect(lambda: self.reset_skin(None))
                row.addWidget(rb)
            gv.addLayout(row)
            n = QLabel("Dump textures, then paint SKIN_body.png / SKIN_tattoo_shape.png (white = marking) / "
                       "SKIN_tattoo_glow.png and Replace. The game shows the body normally and lights up the shape "
                       "in the glow colours while Crash controls the titan. The skin is rebuilt as 256 colours "
                       "(64 reserved for tattoos).")
            n.setWordWrap(True)
            n.setStyleSheet("color:#8a92a3")
            gv.addWidget(n)
        lay.addWidget(g)
        # textures
        g = QGroupBox("Textures")
        gv = QVBoxLayout(g)
        try:
            _pkg, drawable, texs = self.model_info(t["source"])
        except Exception as e:  # noqa: BLE001
            texs, drawable = [], "?"
            gv.addWidget(QLabel(f"Could not read the model: {e}"))
        dump = QPushButton("Dump textures (body, skins, tattoos) to a folder")
        dump.clicked.connect(self.dump_textures)
        gv.addWidget(dump)
        for _shader, tex in texs:
            if info is not None and tex and tex.lower() == info["texture"].lower():
                continue                       # the palette skin is edited above (keeps the tattoos working)
            if not tex:
                continue
            row = QHBoxLayout()
            new = (t.get("textures") or {}).get(tex)
            q = None
            if new and new.get("mips"):
                q = QImage()
                q.loadFromData(base64.b64decode(new["mips"][0]["png"]))
            else:
                q = self.texture_image(t["source"], tex)
            pic = QLabel()
            pic.setFixedSize(96, 96)
            if q is not None and not q.isNull():
                pic.setPixmap(QPixmap.fromImage(q.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                                         Qt.TransformationMode.SmoothTransformation)))
            row.addWidget(pic)
            col = QVBoxLayout()
            lab = QLabel(f"{tex}" + ("   <span style='color:#f28c28'>(repainted)</span>" if new else ""))
            col.addWidget(lab)
            b = QPushButton("Replace with image…")
            b.clicked.connect(lambda _=False, tex=tex: self.replace_texture(tex))
            col.addWidget(b)
            if new:
                r = QPushButton("Back to original")
                r.clicked.connect(lambda _=False, tex=tex: self.reset_texture(tex))
                col.addWidget(r)
            row.addLayout(col, 1)
            gv.addLayout(row)
        hint = QLabel("Other textures of the model (e.g. Tech_Pack, extra parts). Dump, paint over the PNG (keep "
                      "the layout: it is wrapped onto the model), then Replace.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8a92a3")
        gv.addWidget(hint)
        lay.addWidget(g)
        self._all_stats(t, fm, lay, val)
        set_scroll_widget(self.form, w)

def titan_fmt(v):
    if isinstance(v, float):
        return str(int(v)) if v == int(v) else f"{v:.4g}"
    if isinstance(v, dict):
        return v.get("enum", json.dumps(v))
    return str(v)
