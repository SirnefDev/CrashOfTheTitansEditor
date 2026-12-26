"""Add > Import Model…: a 3D model (OBJ / glTF / GLB) placed in the open level like a prop.

The model becomes an object you can move, turn and scale. On export it is built into the level: into the custom
level's rooms, or, in a story level, into the room around it (its look added to the room, its collision added to
the room's collision).
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from cotlib import modelimport

from .customleveldlg import MODEL_FILTER

MAX_COLLISION = 65535


class ImportModelDialog(QDialog):
    """After exec(): .path, .scale, .collision."""

    def __init__(self, parent, start_dir=""):
        super().__init__(parent)
        self.setWindowTitle("Import Model")
        self.path, self.scale_value, self.collision = None, 1.0, True
        self._scene = None
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Places a 3D model in this level at the centre of the view. Move, turn and scale it like any other "
            "object (W / E / R, or the Transform fields).\n"
            "On export it is built into the level: Crash walks on it and is stopped by it unless you untick "
            "Collision. Parts named nocol... are drawn without collision, parts named colonly... are collision "
            "only.\n"
            "Models are read as Y-up, right-handed (Blender's glTF/OBJ export defaults); 1 unit = about 1 metre, "
            "Crash is about 1.5 units tall.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        row = QHBoxLayout()
        self.model = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(lambda: self._browse(start_dir))
        row.addWidget(self.model, 1)
        row.addWidget(browse)
        form.addRow("Model file", row)
        self.scale = QDoubleSpinBox()
        self.scale.setRange(0.001, 1000.0)
        self.scale.setDecimals(3)
        self.scale.setValue(1.0)
        self.scale.setToolTip("Multiplies the model's size (e.g. 0.01 for a model made in centimetres). You can "
                              "change it later with the Scale fields or the R gizmo")
        self.scale.valueChanged.connect(lambda _v: self._show())
        form.addRow("Scale", self.scale)
        self.coll = QCheckBox("Collision (Crash stands on it and is stopped by it)")
        self.coll.setChecked(True)
        self.coll.toggled.connect(lambda _v: self._show())
        form.addRow("", self.coll)
        lay.addLayout(form)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#8a92a3")
        lay.addWidget(self.info)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(520, 0)

    def _browse(self, start_dir):
        start = os.path.dirname(self.model.text()) if self.model.text() else start_dir
        path, _ = QFileDialog.getOpenFileName(self, "Choose a model", start, MODEL_FILTER)
        if path:
            self.model.setText(path)
            self._load()

    def _load(self):
        path = self.model.text().strip()
        if not path or not os.path.exists(path):
            QMessageBox.warning(self, "Import Model", "Choose a model file (.obj, .gltf or .glb).")
            return None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            from . import core
            self._scene = core.load_model_file(path)
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Import Model", f"Can't read the model:\n{e}")
            self._scene = None
            return None
        QApplication.restoreOverrideCursor()
        self._show()
        return self._scene

    def counts(self):
        """(drawn triangles, collision triangles) of the loaded model with the current settings."""
        sc = self._scene
        roles = [modelimport.part_role(m) for m in sc["meshes"]]
        drawn = sum(len(m["tris"]) for m, r in zip(sc["meshes"], roles) if r != modelimport.COLONLY)
        col = sum(len(m["tris"]) for m, r in zip(sc["meshes"], roles) if r != modelimport.NOCOL) \
            if self.coll.isChecked() else 0
        return drawn, col

    def _show(self):
        if self._scene is None:
            return
        lo, hi = modelimport.bounds(self._scene)
        s = self.scale.value()
        size = [round((hi[a] - lo[a]) * s, 1) for a in range(3)]
        drawn, col = self.counts()
        text = (f"{drawn} triangles drawn, {col} with collision. Size {size[0]} × {size[1]} × {size[2]} units.")
        if col > MAX_COLLISION:
            text += ("\nToo much collision for a story level: there the model joins one room, and a room holds "
                     "65,535 collision triangles at most (with the room's own). Untick Collision, or name detailed "
                     "parts nocol... and add a simple colonly... part. (A custom level splits it into rooms.)")
        self.info.setText(text)

    def _ok(self):
        if self._scene is None and self._load() is None:
            return
        self.path = os.path.abspath(self.model.text().strip())
        self.scale_value = self.scale.value()
        self.collision = self.coll.isChecked()
        self.accept()
