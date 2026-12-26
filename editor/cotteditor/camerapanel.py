"""Trigger-driven gameplay cameras. Pose is authored with Crash at the box centre."""

from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QVBoxLayout, QWidget)

from cotlib.cutscenes import rotation_of
from . import editops


def button(text, fn):
    b = QPushButton(text)
    b.clicked.connect(lambda: fn())
    return b


def modes():
    combo = QComboBox()
    combo.addItems(["Follow", "Stick"])
    return combo


class CamerasPanel(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        layout = QVBoxLayout(self)
        info = QLabel("Gameplay cameras · Definitive Edition\n"
                      "Frame the shot with Crash imagined at the trigger centre. Follow moves with Crash "
                      "at a fixed offset. Stick stays in place. Both keep the chosen rotation.")
        info.setWordWrap(True)
        layout.addWidget(info)
        layout.addWidget(QLabel("New camera"))
        self.volume = QComboBox()
        self.mode = modes()
        form = QFormLayout()
        form.addRow("Trigger", self.volume)
        form.addRow("Mode", self.mode)
        layout.addLayout(form)
        self.create = button("Add camera from view", self.add)
        layout.addWidget(self.create)
        layout.addWidget(button("+ Trigger volume", lambda: win.add_volume()))
        layout.addWidget(QLabel("Select a camera to edit it in the Inspector."))
        layout.addWidget(QLabel("First matching camera wins"))
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self.choose)
        layout.addWidget(self.list)
        row = QHBoxLayout()
        for label, step in (("Move up", -1), ("Move down", 1)):
            row.addWidget(button(label, lambda step=step: self.move(step)))
        layout.addLayout(row)
        self.setEnabled(False)

    def cameras(self):
        return self.win.ledits().get("cameras", [])

    def fill_boxes(self, combo, key):
        combo.clear()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for o in self.boxes:
            combo.addItem(o["name"], o["key"])
        combo.setCurrentIndex(max(0, combo.findData(key)))

    def refresh(self):
        self.setEnabled(bool(self.win.level))
        self.boxes = sorted((o for o in self.win.objects.values() if o["cls"] == "TriggerVolumeBox"
                             and o.get("position") and o.get("scale") and not o.get("deleted")),
                            key=lambda o: o["name"].lower())
        self.fill_boxes(self.volume, self.volume.currentData())
        self.create.setEnabled(bool(self.boxes))
        self.list.blockSignals(True)
        self.list.clear()
        for c in self.cameras():
            name = self.win.objects.get(c["volume"], {}).get("name", "Missing trigger")
            self.list.addItem(f"{c['name']}  ·  {c['mode'].title()}  ·  {name}")
        self.list.blockSignals(False)
        self.on_select(self.win.view.selected)

    def on_select(self, key):
        idx = self.volume.findData(key)
        if idx >= 0:
            self.volume.setCurrentIndex(idx)
        self.list.blockSignals(True)
        self.list.setCurrentRow(next((i for i, c in enumerate(self.cameras())
                                      if "camera|" + c["uid"] == key), -1))
        self.list.blockSignals(False)

    def choose(self, i):
        if 0 <= i < len(self.cameras()):
            self.win.select("camera|" + self.cameras()[i]["uid"])

    def pose(self):
        view = self.win.view
        return dict(position=view.eye().tolist(), rotation=rotation_of(view.forward()))

    def add(self):
        if not self.volume.currentData():
            return
        names = {c["name"] for c in self.cameras()}
        n = next(i for i in range(1, len(names) + 2) if f"Camera {i}" not in names)
        c = dict(uid=editops.new_uid(), name=f"Camera {n}", volume=self.volume.currentData(),
                 mode=self.mode.currentText().lower(), **self.pose())
        self.win._edit("add gameplay camera", lambda L: L.setdefault("cameras", []).append(c),
                       select="camera|" + c["uid"])

    def move(self, step):
        i = self.list.currentRow()
        if i >= 0 and 0 <= i + step < len(self.cameras()):
            def reorder(L):
                cams = L["cameras"]
                cams.insert(i + step, cams.pop(i))
            self.win._edit("reorder gameplay cameras", reorder)

    def remove(self, uid):
        def drop(L):
            L["cameras"] = [c for c in L["cameras"] if c["uid"] != uid]
        self.win._edit("delete gameplay camera", drop)

    def inspector(self, camera, form):
        def change(**fields):
            def mutate(L):
                c = next(c for c in L["cameras"] if c["uid"] == camera["uid"])
                c.update(fields)
            self.win._edit("edit gameplay camera", mutate, select="camera|" + camera["uid"])

        name = QLineEdit(camera["name"])
        name.returnPressed.connect(lambda: change(name=name.text().strip() or camera["name"]))
        form.addRow("Name (Enter)", name)
        mode = modes()
        mode.setCurrentText(camera["mode"].title())
        mode.activated.connect(lambda i: change(mode=mode.itemText(i).lower()))
        form.addRow("Mode", mode)
        volume = QComboBox()
        self.fill_boxes(volume, camera["volume"])
        volume.setCurrentIndex(volume.findData(camera["volume"]))
        volume.activated.connect(lambda i: change(volume=volume.itemData(i)))
        form.addRow("Trigger", volume)
        form.addRow(button("Select trigger", lambda: self.win.select(camera["volume"])),
                    button("Use current view", lambda: change(**self.pose())))
        form.addRow(button("Delete camera", lambda: self.remove(camera["uid"])))
