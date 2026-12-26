"""The Custom Titan window's Passive Effects tab: visual effects that hang on the titan's bones and play all the time, like
the frost on Ratcicle's claws (cotlib/passive.py)."""
import copy
import re

from PySide6.QtWidgets import QCheckBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QPushButton, QSizePolicy, QWidget

from cotlib import passive, titanparts
from . import titanpreview
from .titantimeline import axis_spin, effect_picker, picker, row, spin, tint_buttons

TITLE = "Passive Effects"
SIDE = re.compile(r"(?<=[_\W])(L|R|Left|Right|left|right|l|r)(?=$|[_\W])|(?<=[a-z])(Left|Right)")
OTHER = {"L": "R", "R": "L", "l": "r", "r": "l", "Left": "Right", "Right": "Left", "left": "right", "right": "left"}


def other_side(bone, names):
    """The same bone on the other side of the body, or None."""
    for m in SIDE.finditer(bone):
        name = bone[:m.start()] + OTHER[m[0]] + bone[m.end():]
        if name in names:
            return name
    return None


def new(gd, name, joint):
    pivot, tilt = titanpreview.pivot(gd, name)
    return dict(name=name, joint=joint, center=[0., 0., 0.], rotation=[0., 0., 0.], scale=1., space="titan",
                pivot=list(pivot), tilt=list(tilt))


def hint(text):
    w = QLabel(text)
    w.setWordWrap(True)
    w.setStyleSheet("color:#8a92a3")
    w.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    return w


class PassiveEffects:
    def __init__(self, studio, form):
        self.studio, self.cfg = studio, studio.cfg
        self.items = self.cfg.setdefault("passive_effects", [])
        form.addRow(hint("Effects that play all the time, like the frost on Ratcicle's claws: while the titan stands, walks, "
                         "fights and while Crash rides it. They change no attack, timing or sound."))
        self.list = QListWidget()
        self.list.setMaximumHeight(150)
        self.list.currentRowChanged.connect(self.select)
        form.addRow(self.list)
        self.add_button = self.button("+ Add effect", self.add)
        self.mirror_button = self.button("Copy to other side", self.mirror)
        self.mirror_button.setToolTip("Puts the same effect on the bone of the other hand, foot, ...")
        self.copy_button = self.button("Duplicate", self.duplicate)
        self.remove_button = self.button("Remove", self.remove)
        form.addRow(row(self.add_button, self.mirror_button, self.copy_button, self.remove_button))
        self.details = QHBoxLayout()
        self.details.setContentsMargins(0, 0, 0, 0)
        form.addRow(self.details)
        self.panel = None
        self.other_tabs = QCheckBox("Show them in the preview on the other tabs too")
        self.other_tabs.setChecked(getattr(studio, "passive_always", True))
        self.other_tabs.toggled.connect(lambda on: setattr(studio, "passive_always", on))
        form.addRow(self.other_tabs)
        form.addRow(hint("Effects made for one moment (slashes, flashes, impacts) start over each time they end. "
                         f"A titan can have up to {passive.LIMIT}."))
        rest = QWidget()
        rest.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        form.addRow(rest)
        self.fill(0)

    def button(self, text, fn):
        b = QPushButton(text)
        b.setAutoDefault(False)
        b.clicked.connect(lambda: fn())
        return b

    # -- the list ---------------------------------------------------------------------------------
    @property
    def item(self):
        i = self.list.currentRow()
        return self.items[i] if 0 <= i < len(self.items) else None

    def label(self, item):
        return f"{item['name'].removeprefix('cha_fx_')}   on   {item['joint']}"

    def fill(self, index):
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems([self.label(i) for i in self.items])
        index = min(index, len(self.items) - 1)
        self.list.setCurrentRow(index)
        self.list.blockSignals(False)
        self.select(index)

    def insert(self, item, index):
        self.items.insert(index, item)
        self.fill(index)

    def add(self):
        names = self.studio.model.names
        last = self.item
        bone = last["joint"] if last else next((n for n in ("Middle_Base_L", "Wrist_L") if n in names), names[0])
        self.insert(new(self.studio.gd, last["name"] if last else passive.DEFAULT, bone), len(self.items))

    def duplicate(self):
        self.insert(copy.deepcopy(self.item), self.list.currentRow() + 1)

    def mirror(self):
        item = copy.deepcopy(self.item)
        item["joint"] = other_side(item["joint"], self.studio.model.names)
        x, y, z = item["center"]
        item["center"] = [-x + 0., y, z]
        x, y, z = item["rotation"]
        item["rotation"] = [x, -y + 0., -z + 0.]
        self.insert(item, self.list.currentRow() + 1)

    def remove(self):
        index = self.list.currentRow()
        del self.items[index]
        self.fill(index)

    # -- the chosen effect ------------------------------------------------------------------------
    def select(self, _index):
        k, names = self.item, self.studio.model.names
        room = len(self.items) < passive.LIMIT
        self.add_button.setEnabled(room)
        self.copy_button.setEnabled(room and k is not None)
        self.mirror_button.setEnabled(room and k is not None and other_side(k["joint"], names) is not None)
        self.remove_button.setEnabled(k is not None)
        self.mark()
        if self.panel is not None:              # hidden now, deleted later: its own control may have caused this
            self.panel.hide()
            self.details.removeWidget(self.panel)
            self.panel.deleteLater()
        self.panel = QWidget()
        self.details.addWidget(self.panel)
        f = QFormLayout(self.panel)
        f.setContentsMargins(0, 0, 0, 0)
        if k is None:
            f.addRow(hint("No effects yet. Add one, then pick the effect and the bone it hangs on."))
            return
        gd = self.studio.gd

        def shown():
            self.list.currentItem().setText(self.label(k))
            self.mirror_button.setEnabled(len(self.items) < passive.LIMIT and other_side(k["joint"], names) is not None)
            self.mark()

        def effect(name):
            pivot, tilt = titanpreview.pivot(gd, name)
            k.update(name=name, rotation=titanparts.swap_tilt(k["rotation"], k["tilt"], tilt), pivot=list(pivot), tilt=list(tilt))
            for w, v in zip(self.turns, k["rotation"]):
                w.blockSignals(True)
                w.setValue(v)
                w.blockSignals(False)
            shown()

        def bone(i):
            if i >= 0:
                k["joint"] = bones[i]
                shown()
        self.effect_box = effect_picker(gd, k["name"], effect)
        f.addRow("Effect", self.effect_box)
        bones = names if k["joint"] in names else [*names, k["joint"]]
        self.bone_box = picker(bones, bones.index(k["joint"]), bone)
        f.addRow("Bone", self.bone_box)

        def scale(v):
            k["scale"] = v
            self.studio.preview.update()
        self.scale_box = spin(k["scale"], .05, 50, scale, .1)
        f.addRow("Scale", self.scale_box)
        f.addRow(tint_buttons(self.studio, k, self.studio.preview.update))
        self.places, self.turns = [], []
        for label, field, limit, boxes, tip in (
                ("Position", "center", 100, self.places, "Where the middle of the effect sits, from the bone along the titan's own "
                                                         "directions. 0 / 0 / 0 is right on the bone."),
                ("Rotation (°)", "rotation", 360, self.turns, "Turns the effect about its own middle.")):
            for i, axis in enumerate("XYZ"):
                def change(v, j=i, name=field):
                    k[name][j] = v
                    self.studio.preview.update()
                w = axis_spin(k[field][i], -limit, limit, change)
                w.setPrefix(axis + " ")
                w.setToolTip(tip)
                boxes.append(w)
            f.addRow(label, row(*boxes))

    def mark(self):
        """The cyan mark on the chosen effect, while this tab is open."""
        studio = self.studio
        if studio.tabs.tabText(studio.tabs.currentIndex()) == TITLE and not getattr(studio, "building", False):
            k = self.item
            studio.preview.effect = k if k and k["joint"] in studio.model.names else None
        studio.preview.update()

    def opened(self):
        if hasattr(self.studio, "timer"):
            self.studio.watch(self.cfg["actions"]["Idle"], "Idle")
        self.mark()
