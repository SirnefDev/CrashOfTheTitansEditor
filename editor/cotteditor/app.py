"""Crash of the Titans Level Editor - main window (native Qt desktop application)."""
import hashlib
import json
import os
import sys
import copy
import traceback

from PySide6.QtCore import Qt, QTimer, QSize, QSettings
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPixmap, QKeySequence, QUndoStack, QUndoCommand, QColor, QFont, QImage
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QDockWidget, QTreeWidget, QTreeWidgetItem, QLineEdit, QVBoxLayout, QHBoxLayout,
    QWidget, QLabel, QComboBox, QListWidget, QListWidgetItem, QListView, QPlainTextEdit, QScrollArea, QFormLayout,
    QDoubleSpinBox, QGroupBox, QPushButton, QGridLayout, QMessageBox, QDialog, QDialogButtonBox,
    QFileDialog, QInputDialog, QCheckBox, QSizePolicy, QTabWidget, QHeaderView, QAbstractItemView, QStyleFactory)

from . import core, editops, navigation as ui
from .colorbtn import ColorButton
from .qtsafe import set_scroll_widget
from .objpanel import ObjectivesPanel
from .cutpanel import CutscenesPanel
from .camerapanel import CamerasPanel
from .groupspanel import GroupsPanel
from .titanpanel import TitanPanel
from .customleveldlg import CustomLevelDialog
from .modeldlg import ImportModelDialog
from cotlib import customlevel, lighting, propbuild, teleport
from cotlib import level as levelmod
from cotlib import objectives as objmod
from cotlib import steer as steermod
from .viewport import Viewport, SceneObject

APP_NAME = "Crash of the Titans Level Editor"
BAD_CHARS = '<>:"/\\|?*'
THUMBS = os.path.join(core.CACHE, "thumbs")

# ---------------------------------------------------------------------------------------------------
# classification (every name shown comes from the game data; unknowns are shown raw)

CAT_COLORS = {
    "Gameplay cameras": (1.0, 0.55, 0.85),
    "Enemy spawners": (1.0, 0.3, 0.3), "Collectable spawners": (0.35, 0.85, 0.55), "Gameplay script": (0.7, 0.5, 1.0),
    "Props": (1.0, 1.0, 1.0), "Collectables": (0.4, 1.0, 0.6), "Volumes": (0.3, 0.65, 1.0),
    "Death volumes": (1.0, 0.2, 0.2), "Checkpoints": (0.3, 1.0, 0.45), "Level end": (1.0, 0.85, 0.15),
    "Mask grind zones": (0.75, 0.4, 1.0), "Teleports": (0.2, 1.0, 0.75),
    "Locators": (1.0, 0.82, 0.3), "Actors": (0.6, 0.82, 1.0), "Paths": (0.5, 1.0, 0.83),
    "Models": (0.95, 0.6, 1.0), "Lights": (1.0, 0.92, 0.45), "Path points": (1.0, 0.72, 0.15),
    "Cutscenes": (0.35, 0.9, 1.0), "Titan points": (0.45, 1.0, 0.35), "Shot targets": (1.0, 0.25, 0.3),
}


def species_of(tpl):
    return tpl[11:] if tpl and tpl.startswith("Characters:") else (tpl or "Unknown")


def category(o):
    if o.get("deleted"):
        return "Deleted (removed on export)", base_category(o)[0]
    return base_category(o)


def base_category(o):
    if o["cls"] == "DO_SpawnEnemy":
        return "Enemy spawners", species_of(o.get("template"))
    if o["cls"] == "DO_SpawnCollectable":
        return "Collectable spawners", (o.get("template") or "?").split(":")[-1]
    if o["kind"] == "spawn":
        return "Gameplay script", o["cls"].replace("DO_", "")
    if o["kind"] == "prop":
        top = "Collectables" if o["cls"] == "Collectables" else "Props"
        return top, ":".join((o.get("template") or o["cls"]).split(":")[:-1]) or o["cls"]
    if o["kind"] == "volume":
        if o.get("role") == "checkpoint":
            return "Checkpoints", "Checkpoint"
        if o.get("role") == "level_end":
            return "Level end", "LevelEnd"
        if o.get("role") == "mask_grind":
            return "Mask grind zones", "MaskGrindZone"
        if o.get("role") == "teleport":
            return "Teleports", "Teleport"
        return ("Death volumes" if "Death" in o["cls"] else "Volumes"), o["cls"]
    if o["kind"] == "locator":
        return "Locators", o["cls"]
    if o["kind"] == "actor":
        return "Actors", o["cls"]
    if o["kind"] == "path":
        return "Paths", o["cls"]
    if o["kind"] == "model":
        return "Models", "Imported props" if o.get("build_as") == "prop" else "Imported models"
    if o["kind"] == "pathpoint":
        return "Path points", "Moving props"
    if o["kind"] == "teleportdest":
        return "Teleports", "Destination"
    if o["kind"] == "teleportportal":
        return "Teleports", "Portal"
    if o["kind"] == "camera":
        return "Gameplay cameras", o["raw"]["camera"]["mode"].title()
    if o["kind"] == "campoint":
        return "Cutscenes", o.get("cut_name") or "Cutscene"
    if o["kind"] == "steerpoint":
        return "Titan points", f"{o.get('cut_name')} · {o.get('steer_actor')}"
    if o["kind"] == "aimpoint":
        return "Shot targets", f"{o.get('cut_name')} · {o.get('steer_actor')}"
    if o["kind"] == "light":
        return "Lights", "Point lights"
    return "Other", o["kind"]


def display_name(o):
    if o["cls"] == "DO_SpawnEnemy":
        return f"{species_of(o.get('template'))}  @ {o.get('locator')}"
    if o["cls"] == "DO_SpawnCollectable":
        return f"{(o.get('template') or '?').split(':')[-1]}  @ {o.get('locator')}"
    return str(o.get("name") or o["key"])


def fmt(v):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return str(int(v)) if v == int(v) and abs(v) < 1e9 else f"{v:.4f}".rstrip("0").rstrip(".")
    if isinstance(v, dict):
        if "enum" in v:
            return v["enum"]
        if "vec" in v:
            return "(" + ", ".join(fmt(x) for x in v["vec"]) + ")"
        return json.dumps(v)
    return str(v)


# ---------------------------------------------------------------------------------------------------


class TransformCommand(QUndoCommand):
    def __init__(self, win, key, before, after, text):
        super().__init__(text)
        self.win, self.key, self.before, self.after = win, key, before, after

    def redo(self):
        self.win.apply_fields(self.key, self.after)

    def undo(self):
        self.win.apply_fields(self.key, self.before)


class LevelEditCommand(QUndoCommand):
    """Undoable structural edit: snapshot of the level's project edits before and after."""

    def __init__(self, win, before, after, text, select=None):
        super().__init__(text)
        self.win, self.before, self.after, self.sel = win, before, after, select

    def redo(self):
        self.win.project.setdefault("levels", {})[self.win.level] = json.loads(json.dumps(self.after))
        self.win.rebuild_objects(self.sel)

    def undo(self):
        self.win.project.setdefault("levels", {})[self.win.level] = json.loads(json.dumps(self.before))
        self.win.rebuild_objects()


class TemplatePicker(QDialog):
    """Pick a replacement asset; shows real model thumbnails."""

    def __init__(self, win, title, templates, current=None):
        super().__init__(win)
        self.setWindowTitle(title)
        self.win = win
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        self.search = QLineEdit(placeholderText="Search…")
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setIconSize(QSize(96, 96))
        self.list.setGridSize(QSize(120, 136))
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setWordWrap(True)
        lay.addWidget(self.list)
        for t in templates:
            it = QListWidgetItem(t["name"].split(":")[-1])
            it.setToolTip(t["name"])
            it.setData(Qt.ItemDataRole.UserRole, t["name"])
            path = win._thumb_path(t["package"]) if t.get("package") else None
            if path and os.path.exists(path):
                it.setIcon(QIcon(path))
            elif t.get("package"):
                img = win.view.thumbnail(t["package"], 96)
                if img is not None:
                    it.setIcon(QIcon(QPixmap.fromImage(img)))
            if t["name"] == current:
                it.setText(it.text() + "\n(current)")
            self.list.addItem(it)
        self.search.textChanged.connect(self._filter)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _filter(self, q):
        q = q.strip().lower()
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(bool(q) and q not in it.data(Qt.ItemDataRole.UserRole).lower())

    def chosen(self):
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None


class ModExportDialog(QDialog):
    def __init__(self, parent, meta, levels):
        super().__init__(parent)
        self.setWindowTitle("Export mod (.cott)")
        lay = QFormLayout(self)
        self.name = QLineEdit(meta.get("name", ""))
        self.author = QLineEdit(meta.get("author", ""))
        self.version = QLineEdit(meta.get("version", "1.0"))
        self.desc = QPlainTextEdit(meta.get("description", ""))
        self.desc.setFixedHeight(110)
        lay.addRow("Name", self.name)
        lay.addRow("Author", self.author)
        lay.addRow("Version", self.version)
        lay.addRow("Description", self.desc)
        lay.addRow(QLabel("Levels changed: " + (", ".join(levels) if levels else "none")))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)
        self.resize(520, 300)

    def _ok(self):
        if not self.name.text().strip():
            QMessageBox.warning(self, "Export mod", "Please enter a name.")
            return
        self.accept()

    def meta(self):
        return {"name": self.name.text().strip(), "author": self.author.text().strip(),
                "version": self.version.text().strip() or "1.0", "description": self.desc.toPlainText().strip()}


class VecEdit(QWidget):
    def __init__(self, values, enabled, step, on_change):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.boxes = []
        for i, v in enumerate(values):
            b = QDoubleSpinBox()
            b.setRange(-1e6, 1e6)
            b.setDecimals(4)
            b.setSingleStep(step)
            b.setValue(v)
            b.setEnabled(enabled)
            b.setPrefix("XYZ"[i] + " ")
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            b.setMinimumWidth(60)
            b.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            b.editingFinished.connect(lambda i=i, b=b: on_change(i, b.value()))
            lay.addWidget(b)
            self.boxes.append(b)

    def set_values(self, vals):
        for b, v in zip(self.boxes, vals):
            if not b.hasFocus():
                b.blockSignals(True)
                b.setValue(v)
                b.blockSignals(False)


class DefinitiveEditionDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Definitive Edition Settings")
        cfg = core.get_config()
        lay = QFormLayout(self)
        self.de = QLineEdit(cfg.get("de_dir", ""))
        db = QPushButton("Browse…")
        db.clicked.connect(lambda: self._pick_dir(self.de))
        drow = QHBoxLayout()
        drow.addWidget(self.de)
        drow.addWidget(db)
        lay.addRow("Definitive Edition folder", drow)
        self.de_skip = QCheckBox("Skip cutscenes when testing")
        self.de_skip.setChecked(bool(cfg.get("de_skip_cinematics", True)))
        lay.addRow(self.de_skip)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._validate)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)
        self.resize(600, self.sizeHint().height())

    def _pick_dir(self, edit):
        p = QFileDialog.getExistingDirectory(self, "Definitive Edition install folder (with CrashOTTDE.exe)",
                                             edit.text())
        if p:
            edit.setText(os.path.normpath(p))

    def _validate(self):
        if not core.de_exe(self.de.text().strip()):
            QMessageBox.warning(self, APP_NAME, "Select the Definitive Edition folder containing CrashOTTDE.exe or CrashRecomp.exe.")
            return
        self.accept()

    def save(self):
        cfg = core.get_config()
        cfg.update(de_dir=self.de.text().strip(),
                   de_skip_cinematics=self.de_skip.isChecked())
        core.save_config(cfg)


class MainWindow(QMainWindow):
    def __init__(self, project_path=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        screen = self.screen().availableGeometry()
        self.resize(min(1680, screen.width() - 24), min(1000, screen.height() - 48))
        self.gd = core.GameData()
        self.project_path = os.path.abspath(project_path or core.PROJECT)
        self.project = core.load_project(self.project_path)
        self.undo = QUndoStack(self)
        self.undo.cleanChanged.connect(lambda c: self._update_title())
        self.level = None
        self.objects = {}
        self.items = {}
        self.test_start = None
        self._drag_before = None
        self._templates = []
        self.usage = {}
        self._thumb_queue = []

        self.view = Viewport(self.gd, self)
        self.setCentralWidget(self.view)
        self.view.picked.connect(self.select)
        self.view.transformStarted.connect(self._drag_start)
        self.view.transformChanged.connect(self._drag_live)
        self.view.transformFinished.connect(self._drag_end)
        self.view.pickedWorld.connect(self.set_test_start)
        self.view.contextRequested.connect(self._view_menu)
        self.view.status.connect(lambda s: self.statusBar().showMessage(s, 3000))

        self._build_toolbar()
        self._build_docks()
        self.navigation = ui.Navigation(self)
        self.statusBar().showMessage("Ready")
        QTimer.singleShot(50, self._startup)

    # -- UI construction --------------------------------------------------------------------------
    def _build_toolbar(self):
        menu = self.menuBar().addMenu
        files = menu("&File")
        edit = menu("&Edit")
        self.view_menu = menu("&View")
        add = menu("&Add")
        level = menu("&Level")
        self.gameplay_menu = menu("&Gameplay")
        test = menu("&Test")
        add.setToolTipsVisible(True)

        def command(parent, text, slot, key=None, tip="", icon=None):
            action = QAction(text, self)
            action.triggered.connect(lambda _=False: slot())
            if key:
                action.setShortcut(key)
            if tip:
                action.setToolTip(tip)
                action.setStatusTip(tip)
            if icon:
                action.setIcon(ui.icon(icon))
            parent.addAction(action)
            return action

        command(files, "New Project…", self.new_project, "Ctrl+N")
        command(files, "Open Project…", self.open_project, "Ctrl+O")
        self.recent_menu = files.addMenu("Recent Projects")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        files.addSeparator()
        save = command(files, "Save Project", self.save, "Ctrl+S", "Save project (Ctrl+S)", "save")
        command(files, "Save Project As…", self.save_as, "Ctrl+Shift+S")
        files.addSeparator()
        command(files, "Export Mod (.cott)…", self.export_mod, "Ctrl+E")
        export = command(files, "Export Test Build", self.export, tip="Write the modified game to the test folder")
        files.addSeparator()
        command(files, "Exit", self.close, "Alt+F4")

        undo = self.undo.createUndoAction(self, "Undo")
        redo = self.undo.createRedoAction(self, "Redo")
        for action, key, symbol in ((undo, QKeySequence.StandardKey.Undo, "undo"),
                                    (redo, QKeySequence.StandardKey.Redo, "redo")):
            action.setShortcut(key)
            action.setIcon(ui.icon(symbol))
            edit.addAction(action)
        edit.addSeparator()
        command(edit, "Copy", self.copy_selected, QKeySequence.StandardKey.Copy)
        command(edit, "Paste at View Centre", self.paste, QKeySequence.StandardKey.Paste)
        command(edit, "Duplicate", self.duplicate_selected, "Ctrl+D")
        command(edit, "Replace…", self.replace_selected, "Ctrl+R", "Swap the asset while keeping its placement and group")
        command(edit, "Delete", self.delete_selected, QKeySequence.StandardKey.Delete)
        edit.addSeparator()
        modes = QActionGroup(self)
        for label, key, mode in (("Move", "W", "translate"), ("Rotate", "E", "rotate"), ("Scale", "R", "scale")):
            act = command(edit, label, lambda m=mode: self._set_mode(m), key, f"{label} ({key})", mode)
            act.setCheckable(True)
            modes.addAction(act)
            act.setChecked(mode == "translate")
        frame = command(self.view_menu, "Frame Selection", self.frame_selected, "F", "Frame selection (F)", "frame")

        command(add, "Browse Assets", lambda: self.navigation.show_dock(self.dock_assets), icon="assets")
        command(add, "Import Model…", self.import_model, "Ctrl+M", "Place an OBJ, glTF or GLB model at the view centre")
        command(add, "Light", self.add_light, "Ctrl+L", "Place a light for baked custom level lighting")
        add.addSeparator()
        command(add, "Trigger Volume", self.add_volume, "Ctrl+T", "Place a box for objectives or gameplay cameras")
        for label, role, tip in (("Checkpoint", "checkpoint", "Respawn here after dying"),
                                 ("Death Zone", "death", "Crash dies on entering the box"),
                                 ("Level End", "level_end", "Finish the level on entering the box"),
                                 ("Mask Grind Zone", "mask_grind",
                                  "Crash has to mask grind on every floor inside the box"),
                                 ("Teleport", "teleport",
                                  "Moves Crash to an arrow: with a fade to black, or a mojo room portal")):
            command(add, label, lambda r=role: self.add_volume(role=r), tip=tip)
        add.addSeparator()
        command(add, "Gameplay Camera…", lambda: self.navigation.show_dock(self.dock_cameras),
                tip="Choose a trigger and add a camera from the current view", icon="camera")

        command(level, "Choose Level…", self._choose_level, "Ctrl+G")
        level.addSeparator()
        command(level, "New Custom Level…", lambda: self.custom_level_dialog(new=True),
                tip="Make a playable level from a 3D model")
        self.act_cl_settings = command(level, "Custom Level Settings…", self.custom_level_dialog)
        self.relight_act = command(level, "Update Lighting", self.update_lighting, "F6",
                                   "Bake the custom level's lighting and shadows again")
        level.aboutToShow.connect(lambda: self.act_cl_settings.setEnabled(self._custom_spec() is not None))

        play = command(test, "Test Level", self.play, "F5", "Build and test this level (F5)", "play")
        command(test, "Launch Game", self.launch_game, "Ctrl+F5", "Build and start from the title screen")
        test.addSeparator()
        command(test, "Set Test Start", self.test_start_from_center, "T",
                "Place a test marker at the view centre or use Alt+click")
        clear = command(test, "Clear Test Start", self._clear_test_start)
        test.aboutToShow.connect(lambda: clear.setEnabled(self.view.test_start is not None))
        test.addSeparator()
        test.addAction(export)
        command(test, "Definitive Edition Settings…", self.definitive_settings)

        self.level_box = QComboBox()
        self.level_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.level_box.setMinimumContentsLength(12)
        self.level_box.setToolTip("Choose level (Ctrl+G)")
        self.level_box.activated.connect(lambda i: self.open_level(self.level_box.itemText(i)))
        ui.build_toolbar(self, save, undo, redo, modes.actions(), frame, add, play)
        # debug helpers (off by default: Play normally leaves the game to you)
        dbg = self.menuBar().addMenu("&Debug")
        cfg = core.get_config()
        self.act_save100 = QAction("Use 100% save file for tests", self, checkable=True)
        self.act_save100.setChecked(bool(cfg.get("use_save100")))
        self.act_save100.setToolTip("Play/Test starts the game with the 100% save (its own copy; your normal test save "
                                    "is kept). Lets you pick any chapter from the episode menu.")
        self.act_save100.toggled.connect(self._toggle_save100)
        dbg.addAction(self.act_save100)
        dbg.addAction(QAction("Choose 100% save file…", self, triggered=self._choose_save100))
        dbg.addAction(QAction("Use the editor's 100% save", self, triggered=self._bundled_save100,
                              toolTip="The 100% save that comes with the editor (every episode unlocked)"))

    def _choose_level(self):
        self.tools.show()
        self.level_box.setFocus()
        self.level_box.showPopup()

    def _build_docks(self):
        self.setDockNestingEnabled(True)
        self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
        # hierarchy
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        self.search = QLineEdit(placeholderText="Search name, type, template, enemy, ID…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda: self.filter_timer.start(150))
        self.filter_timer = QTimer(self, singleShot=True, timeout=self.apply_filter)
        lay.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Object", "Type"])
        self.tree.header().setStretchLastSection(False)
        self.tree.setColumnWidth(1, 84)
        self.tree.setIndentation(14)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.itemSelectionChanged.connect(self._tree_selected)
        self.tree.itemDoubleClicked.connect(lambda *_: self.frame_selected())
        self.tree.itemChanged.connect(self._tree_check)
        lay.addWidget(self.tree)
        self.dock_tree = self._dock("Level Hierarchy", w, Qt.DockWidgetArea.LeftDockWidgetArea)
        # custom objectives & battles
        self.objpanel = ObjectivesPanel(self)
        self.dock_obj = self._dock("Objectives / Battles", self.objpanel, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.grouppanel = GroupsPanel(self)
        self.dock_groups = self._dock("Groups", self.grouppanel, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.cutpanel = CutscenesPanel(self)
        cuts = QScrollArea()
        cuts.setWidgetResizable(True)
        cuts.setWidget(self.cutpanel)
        self.dock_cuts = self._dock("Cutscenes", cuts, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.camerapanel = CamerasPanel(self)
        self.dock_cameras = self._dock("Gameplay Cameras", self.camerapanel, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.titanpanel = TitanPanel(self)
        self.dock_titans = self._dock("Titan Maker", self.titanpanel, Qt.DockWidgetArea.LeftDockWidgetArea)
        # inspector
        self.insp_scroll = QScrollArea()
        self.insp_scroll.setWidgetResizable(True)
        self.dock_insp = self._dock("Inspector", self.insp_scroll, Qt.DockWidgetArea.RightDockWidgetArea)
        self.show_inspector(None)
        # assets
        aw = QWidget()
        al = QVBoxLayout(aw)
        al.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        self.asset_search = QLineEdit(placeholderText="Search assets (e.g. Spike, crate, mojo)…")
        self.asset_search.setClearButtonEnabled(True)
        self.asset_search.textChanged.connect(lambda: self.asset_timer.start(200))
        self.asset_timer = QTimer(self, singleShot=True, timeout=self.fill_assets)
        self.asset_cat = QComboBox()
        self.asset_cat.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.asset_cat.setMinimumContentsLength(8)
        self.asset_cat.currentIndexChanged.connect(lambda _: self.fill_assets())
        self.asset_count = QLabel()
        bar.addWidget(self.asset_search, 2)
        bar.addWidget(self.asset_cat, 1)
        bar.addWidget(self.asset_count)
        al.addLayout(bar)
        self.assets = QListWidget()
        self.assets.setViewMode(QListView.ViewMode.IconMode)
        self.assets.setIconSize(QSize(84, 84))
        self.assets.setGridSize(QSize(112, 122))
        self.assets.setResizeMode(QListView.ResizeMode.Adjust)
        self.assets.setMovement(QListView.Movement.Static)
        self.assets.setWordWrap(True)
        self.assets.setUniformItemSizes(True)
        self.assets.itemClicked.connect(self._asset_clicked)
        self.assets.itemDoubleClicked.connect(lambda it: self.add_asset(it.data(Qt.ItemDataRole.UserRole)))
        self.assets.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.assets.customContextMenuRequested.connect(self._asset_menu)
        self.assets.verticalScrollBar().valueChanged.connect(lambda _: self._queue_visible_thumbs())
        al.addWidget(self.assets)
        self.dock_assets = self._dock("Asset Browser", aw, Qt.DockWidgetArea.BottomDockWidgetArea)
        # log
        self.log_view = QPlainTextEdit(readOnly=True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setFont(QFont("Consolas", 9))
        self.dock_log = self._dock("Log", self.log_view, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.tabifyDockWidget(self.dock_assets, self.dock_log)
        self.dock_assets.raise_()
        self.thumb_timer = QTimer(self, interval=15, timeout=self._make_thumbs)

    def _dock(self, title, widget, area):
        d = QDockWidget(title, self)
        d.setObjectName(title)
        d.setWidget(widget)
        self.addDockWidget(area, d)
        return d

    def log(self, msg):
        self.log_view.appendPlainText(msg)

    def _update_title(self):
        dirty = "" if self.undo.isClean() else " *"
        self.setWindowTitle(f"{core.project_name(self.project_path)}{dirty} — {self.level or ''} — {APP_NAME}")

    # -- startup / level loading -----------------------------------------------------------------
    def _startup(self):
        if not self.gd.ready():
            QMessageBox.warning(self, APP_NAME, "Game data not found.\nExtract the ISO into Data/Original first:\n"
                                "python tools/xiso.py extract <iso> Data/Original")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.statusBar().showMessage("Indexing game assets (first start only)…")
            QApplication.processEvents()
            self.gd.asset_index()
            self._templates = list(self.gd.templates())
            self.tpl_by_name = {t["name"]: t for t in self._templates}
            self.usage = self.build_usage()
            for name in self.usage:  # templates placed in levels but not defined in the template scripts
                if name not in self.tpl_by_name and ":" in name:
                    t = {"name": name, "category": name.split(":")[0], "spawnable": False,
                         "package": self.gd.template_package(name)}
                    self._templates.append(t)
                    self.tpl_by_name[name] = t
            self._templates.sort(key=lambda t: t["name"].lower())
            self.set_titans(self.project.get("titans", []), refresh=False)
            cats = sorted({t["category"] for t in self._templates})
            self.asset_cat.addItem("All categories", "")
            self.asset_cat.addItem("★ Used in this level", "@level")
            self.asset_cat.addItem("★ Custom titans", "@custom")
            for c in cats:
                self.asset_cat.addItem(c, c)
            self.level_box.addItems(self.gd.levels())
            self.apply_custom_level(reopen=False)
        finally:
            QApplication.restoreOverrideCursor()
        start = os.environ.get("COTT_LEVEL", "L1_E1")
        self.level_box.setCurrentText(start)
        self.open_level(start)
        self.fill_assets()
        sel = os.environ.get("COTT_SELECT")  # automation/testing: preselect and frame an object by key or name
        if sel:
            key = sel if sel in self.objects else next((k for k, o in self.objects.items()
                                                         if sel.lower() in display_name(o).lower()), None)
            if key:
                self.select(key)
                self.frame_selected()

    def open_level(self, name):
        if self.level and not self.undo.isClean():
            self.save()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.statusBar().showMessage(f"Reading {name} level scripts…")
            QApplication.processEvents()
            lvl = self.gd.level(name)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, APP_NAME, f"Failed to read {name}:\n{e}")
            traceback.print_exc()
            return
        self.level = name
        self.undo.clear()
        self.view.clear_scene()
        self.base_objects = lvl["objects"]
        self.objects = editops.overlay(self.base_objects, self.ledits(), self.gd)
        for room in lvl["rooms"]:
            self.view.add_world(room["packages"])
        for o in self.objects.values():
            so = self._scene_object(o)
            if so:
                self.view.add_object(so)
        ps = lvl["level_locators"].get("PlayerSpawnPosition")
        self.view.player_start = ps["position"] if ps else None
        sk = core.start_key(name) if self._custom_spec(name) is not None else None
        self.view.start_key = sk if sk in self.objects else None    # the start handle: moved / turned like a locator
        self.update_view_paths()
        self.view.test_start = self.test_start["position"] if self.test_start and self.test_start["level"] == name else None
        if ps:
            p = ps["position"]
            self.view.frame([p[0] - 40, p[1] - 15, p[2] - 40], [p[0] + 40, p[1] + 25, p[2] + 40])
        self.build_tree()
        self.show_inspector(None)
        self.objpanel.cur = None
        self.objpanel.refresh()
        self.grouppanel.cur = None
        self.grouppanel.refresh()
        self.cutpanel.cur = None
        self.cutpanel.refresh()
        self.camerapanel.refresh()
        self._update_title()
        QApplication.restoreOverrideCursor()
        n_rooms = len(lvl["rooms"])
        self.log(f"opened {name}: {len(lvl['objects'])} objects, {n_rooms} rooms "
                 f"({sum(len(r['packages']) for r in lvl['rooms'])} geometry packages)")
        self.statusBar().showMessage(f"{name}: {len(lvl['objects'])} objects, {n_rooms} rooms")

    def _model_for(self, o):
        template = self.tpl_by_name.get(o.get("template"))
        if template and template.get("custom"):
            return template.get("package")
        if o.get("package"):
            return o["package"]
        if o["cls"] in ("DO_SpawnEnemy", "DO_SpawnCollectable", "TeleportPortal") and o.get("template"):
            t = self.tpl_by_name.get(o["template"])
            return t and t.get("package")
        return None

    def _scene_object(self, o):
        if o.get("deleted"):
            return None
        t = self.target_of(o)
        if not t or not t.get("position"):
            return None
        cat = category(o)[0]
        so = SceneObject(o["key"], cat, CAT_COLORS.get(cat, (0.8, 0.8, 0.8)), model=self._model_for(o),
                         marker={"volume": "box", "teleportdest": "arrow"}.get(o["kind"], "octa"),
                         flip_facing=o["cls"] == "DO_SpawnEnemy")
        self._sync_so(so, o)
        return so

    def _sync_so(self, so, o):
        t = self.target_of(o)
        so.pos = list(t["position"]["v"])
        so.rot = list(t["rotation"]["v"]) if t.get("rotation") else None
        so.scale = list(t["scale"]["v"]) if t.get("scale") else None
        so.draw_scale = o["kind"] in ("prop", "model")
        if o["kind"] == "camera":
            so.camera_volume = o["raw"]["camera"]["volume"]

    def target_of(self, o):
        """Spawners are placed by the locator they reference; editing a spawner moves that locator."""
        return self.objects.get(o["locator_key"]) if o.get("locator_key") else o

    def _relink(self, key):
        for o in self.objects.values():
            if o.get("locator_key") and (key is None or o["locator_key"] == key):
                loc = self.objects[o["locator_key"]]
                o["position"], o["rotation"] = loc.get("position"), loc.get("rotation")

    def ledits(self, create=False):
        """This level's edits in the project (transforms / replace / added)."""
        levels = self.project.setdefault("levels", {})
        if create:
            L = levels.setdefault(self.level, {})
            L.setdefault("transforms", {})
            L.setdefault("replace", {})
            L.setdefault("added", [])
            return L
        return levels.get(self.level, {})

    def rebuild_objects(self, select=None):
        """Re-apply the project overlay after a structural edit (add / delete / replace) and refresh the scene."""
        self.objects = editops.overlay(self.base_objects, self.ledits(), self.gd)
        for key in [k for k in self.view.objects if k not in self.objects or self.objects[k].get("deleted")]:
            del self.view.objects[key]
        for o in self.objects.values():
            so = self.view.objects.get(o["key"])
            model = self._model_for(o)
            if so is None or so.model != model:
                so = self._scene_object(o)
                if so:
                    self.view.add_object(so)
            else:
                self._sync_so(so, o)
        self.update_view_paths()
        self.build_tree()
        keep = select or self.view.selected or getattr(self, "sel_key", None)
        self.camerapanel.refresh()
        self.select(keep if keep in self.objects else None)
        self.objpanel.refresh()
        self.grouppanel.refresh()
        self.cutpanel.refresh()
        self.view.update()

    # -- hierarchy --------------------------------------------------------------------------------
    def build_tree(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        self.items = {}
        groups = {}
        for o in self.objects.values():
            top, sub = category(o)
            groups.setdefault(top, {}).setdefault(sub, []).append(o)
        L = self.ledits()
        edited = set(L.get("transforms", {})) | set(L.get("replace", {})) | \
            {f"added|{a['uid']}" for a in L.get("added", [])} | \
            {k for k in self.objects if k.startswith("cobj|")} | set(L.get("delete", [])) | set(L.get("regroup", {}))
        bold = QFont()
        bold.setBold(True)
        for top in sorted(groups):
            ti = QTreeWidgetItem([top, str(sum(len(v) for v in groups[top].values()))])
            ti.setFlags(ti.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            ti.setCheckState(0, Qt.CheckState.Unchecked if top == "Gameplay script" else Qt.CheckState.Checked)
            ti.setData(0, Qt.ItemDataRole.UserRole, ("cat", top))
            ti.setFont(0, bold)
            self.tree.addTopLevelItem(ti)
            for sub in sorted(groups[top]):
                si = QTreeWidgetItem([sub, str(len(groups[top][sub]))])
                ti.addChild(si)
                for o in sorted(groups[top][sub], key=display_name):
                    it = QTreeWidgetItem([display_name(o), o["kind"]])
                    it.setData(0, Qt.ItemDataRole.UserRole, ("obj", o["key"]))
                    if self.target_of(o) and self.target_of(o)["key"] in edited:
                        it.setForeground(0, QColor("#f28c28"))
                    si.addChild(it)
                    self.items[o["key"]] = it
            if top == "Enemy spawners":
                ti.setExpanded(True)
        self.tree.blockSignals(False)
        self.view.hidden_kinds = {"Gameplay script"}
        self.apply_filter()

    def apply_filter(self):
        q = self.search.text().strip().lower()
        for key, it in self.items.items():
            o = self.objects[key]
            hay = f"{display_name(o)} {key} {o.get('template', '')} {o['cls']} {o.get('group', '')}".lower()
            it.setHidden(bool(q) and q not in hay)
        for i in range(self.tree.topLevelItemCount()):
            ti = self.tree.topLevelItem(i)
            any_top = False
            for j in range(ti.childCount()):
                si = ti.child(j)
                vis = any(not si.child(k).isHidden() for k in range(si.childCount()))
                si.setHidden(not vis)
                si.setExpanded(bool(q) and vis)
                any_top |= vis
            ti.setHidden(not any_top)
            if q:
                ti.setExpanded(any_top)

    def _tree_check(self, item, col):
        d = item.data(0, Qt.ItemDataRole.UserRole)
        if d and d[0] == "cat":
            if item.checkState(0) == Qt.CheckState.Checked:
                self.view.hidden_kinds.discard(d[1])
            else:
                self.view.hidden_kinds.add(d[1])
            self.view.update()

    def _tree_selected(self):
        it = self.tree.currentItem()
        d = it.data(0, Qt.ItemDataRole.UserRole) if it else None
        if d and d[0] == "obj" and d[1] != self.view.selected:
            self.select(d[1], from_tree=True)

    # -- selection / inspector --------------------------------------------------------------------
    def select(self, key, from_tree=False):
        self.sel_key = key if key in self.objects else None    # also objects without a 3D marker (deleted ones)
        self.view.selected = key if key in self.view.objects else None
        if hasattr(self, "cutpanel"):
            self.update_view_paths()                            # the selected camera point's arrow stands out
            self.cutpanel.on_select(key)
            self.camerapanel.on_select(key)
        self.view.update()
        if key and not from_tree and key in self.items:
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(self.items[key])
            self.tree.scrollToItem(self.items[key])
            self.tree.blockSignals(False)
        self.show_inspector(self.objects.get(key) if key else None)

    def frame_selected(self):
        so = self.view.objects.get(self.view.selected)
        if so:
            b = self.view._obj_bounds(so)
            import numpy as np
            p = np.asarray(so.pos, "f4")
            r = max(3.0, float(np.linalg.norm(b[1] - b[0])) * (max(so.scale) if so.scale and so.draw_scale else 1))
            self.view.frame(p - r, p + r)

    def editable(self, o):
        t = self.target_of(o)
        return bool(t and t.get("position") and t["position"].get("src") and all(t["position"]["src"]))

    def show_inspector(self, o):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.vec_edits = {}
        if o is None:
            ui.inspector_guide(lay)
            set_scroll_widget(self.insp_scroll, w)
            return
        title = QLabel(f"<h3 style='margin:0'>{display_name(o)}</h3><span style='color:#8a92a3'>{' › '.join(category(o))}</span>")
        title.setWordWrap(True)
        lay.addWidget(title)

        def box(name, badge=None):
            g = QGroupBox(name + (f"   [{badge}]" if badge else ""))
            f = QFormLayout(g)
            f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
            f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            lay.addWidget(g)
            return f

        def kv(form, pairs):
            for k, v in pairs:
                if v is None:
                    continue
                lab = QLabel(fmt(v))
                lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                lab.setWordWrap(True)
                form.addRow(k, lab)

        if o.get("deleted"):
            n = QLabel("Deleted: this original object is removed from the level when you export.")
            n.setWordWrap(True)
            n.setStyleSheet("color:#f25c5c")
            lay.addWidget(n)
            b = QPushButton("Restore")
            b.clicked.connect(self.restore_selected)
            lay.addWidget(b)
        elif not o["key"].startswith("asset|") and o["kind"] != "camera":
            row = QGridLayout()
            can_replace = o["kind"] == "prop" or o["cls"] in ("DO_SpawnEnemy", "DO_SpawnCollectable")
            for text, slot, en in (("Replace…", self.replace_selected, can_replace),
                                   ("Duplicate", self.duplicate_selected, not o.get("teleport_of")),
                                   ("Copy", self.copy_selected, not o.get("teleport_of")),
                                   ("Delete", self.delete_selected, bool(o.get("added") or o.get("custom_objective")
                                                                         or editops.can_delete_original(o)))):
                b = QPushButton(text)
                b.setEnabled(en)
                b.clicked.connect(lambda _=False, s=slot: s())
                row.addWidget(b, row.count() // 2, row.count() % 2)
            lay.addLayout(row)
            notes = []
            if o.get("custom_objective"):
                notes.append(f"Spawned by custom objective {o.get('objective')} "
                             f"({o['custom_objective'][1].replace('_', ' ')}).")
                b = QPushButton("Open in Objectives / Battles")
                b.clicked.connect(lambda _=False, u=o["custom_objective"][0]: self.open_objective(u))
                lay.addWidget(b)
            if o.get("added"):
                notes.append("Added in the editor.")
            if o.get("original_template"):
                notes.append(f"Replaced: was {o['original_template']}.")
            if notes:
                n = QLabel(" ".join(notes))
                n.setWordWrap(True)
                n.setStyleSheet("color:#f28c28")
                lay.addWidget(n)
        if not o.get("deleted") and o["kind"] == "spawn" and o["cls"] in editops.DELETABLE_CLS:
            g = QGroupBox("Group")
            gl_ = QHBoxLayout(g)
            cb = QComboBox()
            cb.setEditable(True)
            cb.addItems(editops.all_groups(self.objects, self.ledits()))
            cb.setCurrentText(o.get("group") or "")
            cb.setToolTip("Spawn group: objectives count and clear enemies by group (type a new name to make one).")
            apply_b = QPushButton("Set")
            apply_b.clicked.connect(lambda _=False, o=o, cb=cb: self.set_group(o, cb.currentText()))
            cb.lineEdit().returnPressed.connect(lambda o=o, cb=cb: self.set_group(o, cb.currentText()))
            gl_.addWidget(cb, 1)
            gl_.addWidget(apply_b)
            lay.addWidget(g)
            if o.get("original_group"):
                n = QLabel(f"Moved from group {o['original_group']}: the level's own objectives that wait for "
                           f"{o['original_group']} no longer count this one.")
                n.setWordWrap(True)
                n.setStyleSheet("color:#f2b028")
                lay.addWidget(n)
        if not o.get("deleted") and o["kind"] == "prop" and o.get("added"):
            self._moving_box(o, box)
        elif not o.get("deleted") and o["kind"] == "prop" and o.get("template"):
            f = box("Moving", "in game")
            b = QPushButton("Make it move…")
            b.setToolTip("Replace this prop with an editable copy in the same place (the original is removed from the "
                         "level on export) that moves along a path")
            b.clicked.connect(lambda _=False, o=o: self.make_original_move(o))
            f.addRow(b)
            note = QLabel("A prop of the level itself can't be given a path directly: this swaps it for a copy you "
                          "placed, which can.")
            note.setWordWrap(True)
            note.setStyleSheet("color:#8a92a3")
            f.addRow(note)
        if not o.get("deleted") and o["kind"] == "prop" and o.get("name"):
            g = QGroupBox("Groups (for objectives: destroy X from group, open every gate in group...)")
            gv = QVBoxLayout(g)
            mine = [n for n, v in self.ledits().get("groups", {}).items() if o["name"] in v.get("props", [])]
            for n in mine:
                r = QHBoxLayout()
                r.addWidget(QLabel(n), 1)
                b = QPushButton("Remove")
                b.clicked.connect(lambda _=False, o=o, n=n: self.set_prop_groups(o, remove=n))
                r.addWidget(b)
                gv.addLayout(r)
            r = QHBoxLayout()
            cb = QComboBox()
            cb.setEditable(True)
            cb.addItems([n for n in editops.all_groups(self.objects, self.ledits()) if n not in mine])
            cb.setCurrentText("")
            cb.lineEdit().setPlaceholderText("group name (new or existing)")
            b = QPushButton("Add to group")
            b.clicked.connect(lambda _=False, o=o, cb=cb: cb.currentText().strip() and
                              self.set_prop_groups(o, add=cb.currentText().strip()))
            r.addWidget(cb, 1)
            r.addWidget(b)
            gv.addLayout(r)
            lay.addWidget(g)
        if self.view.start_key and o["key"] == self.view.start_key:
            f = box("Level start")
            note = QLabel("Crash starts here, facing the arrow (and respawns here until he reaches a checkpoint). "
                          "Move it with W, turn it with E (or Rotation Y below, in radians).")
            note.setWordWrap(True)
            f.addRow(note)
        if o["kind"] == "light" and not o.get("deleted"):
            self._light_box(o, box)
        if o["kind"] == "camera":
            self.camerapanel.inspector(o["raw"]["camera"], box("Gameplay camera"))
        elif o["kind"] == "campoint":
            self.cutpanel.inspector_box(o, box)
        elif o["kind"] in ("steerpoint", "aimpoint"):
            self.cutpanel.steer_inspector_box(o, box)
        elif o["kind"] == "pathpoint":
            self._path_point_box(o, box)
        elif o["kind"] == "model":
            f = box("Imported model")
            kv(f, [("Name", o.get("name")), ("File", o.get("file") or "(built, from a mod)")])
            build_as = QComboBox()
            build_as.addItem("Part of the level (baked into its geometry)", "level")
            build_as.addItem("Prop (an object of its own: it can move)", "prop")
            build_as.setCurrentIndex(max(0, build_as.findData(o.get("build_as", "level"))))
            build_as.setToolTip("Part of the level: merged into the level's rooms (lit with the level, cheapest). "
                                "Prop: its own object in the game, which can move along a path.")
            build_as.currentIndexChanged.connect(lambda _i, o=o, c=build_as: self.set_model_build_as(o, c.currentData()))
            f.addRow("Build as", build_as)
            cb = QCheckBox("Collision (Crash stands on it and is stopped by it)")
            cb.setChecked(bool(o.get("collision", True)))
            cb.toggled.connect(lambda on, o=o: self.set_model_collision(o, on))
            f.addRow(cb)
            if o.get("build_as") == "prop":
                text = ("Built as a prop on export: its own package and template (a copy of the game's moving "
                        "platform), turned and scaled as placed here. Parts named nocol... have no collision, "
                        "colonly... aren't drawn.")
            else:
                text = ("Built into the level on export: into the custom level's rooms, or into the story "
                        "room around it. Parts named nocol... have no collision, colonly... aren't drawn.")
            note = QLabel(text)
            note.setWordWrap(True)
            note.setStyleSheet("color:#8a92a3")
            f.addRow(note)
            if o.get("build_as") == "prop":
                self._moving_box(o, box)
        elif o.get("role") == "mask_grind":
            self._grind_box(o, box)
        elif o.get("role") == "teleport":
            self._teleport_box(o, box)
        elif o.get("teleport_of"):
            self._teleport_part_box(o, box)
        elif o["cls"] == "DO_SpawnEnemy":
            f = box("Enemy spawner")
            kv(f, [("Enemy", species_of(o.get("template"))), ("Template", o.get("template")), ("Spawn group", o.get("group")),
                   ("Encounter (objective)", o.get("objective")),
                   ("Actor name", o.get("actor_name") or "(none)"), ("Locator", o.get("locator")),
                   ("Opening move", (o["args"][4] or "(none)") if len(o["args"]) > 4 else None),
                   ("Spawn arg 6", o["args"][5] if len(o["args"]) > 5 else None),
                   ("Spawn attacking", o["args"][6] if len(o["args"]) > 6 else None)])
            if o.get("custom_objective"):
                act = (o.get("raw") or {}).get("action") or {}
                see = objmod.sight(act) if act.get("ai", True) else None
                kv(f, [("AI", "on" if act.get("ai", True) else "OFF (stands still until switched on)"),
                       ("Own sight radius", f"{see[0]:g}" if see else None),
                       ("Own radiuses", "yes" if (act.get("radii") or {}).get(act.get("species")) else None)])
            note = QLabel("Opening move = spawn animation (e.g. IntroIdle). Arg 6: a number for "
                          "its combat AI, 5 to 60 for most, 100 for bosses (not its sight). Spawn attacking = engages "
                          "the player straight away.")
            note.setWordWrap(True)
            note.setStyleSheet("color:#8a92a3")
            f.addRow(note)
        elif o["cls"] == "DO_SpawnCollectable":
            kv(box("Collectable spawner"), [("Collectable", o.get("template")), ("Spawn group", o.get("group")),
                                            ("Actor name", o.get("actor_name")), ("Locator", o.get("locator")),
                                            ("Arg 5 (unknown)", o["args"][4] if len(o["args"]) > 4 else None)])
        else:
            kv(box("Object"), [("Name", o.get("name")), ("Type", o["cls"]), ("Kind", o["kind"]), ("Template", o.get("template")),
                               ("Package", self.gd.nice_name(o["package"]) if o.get("package") else None),
                               ("Script", o.get("script"))])
        t = self.target_of(o)
        if t and t.get("position"):
            ed = self.editable(o)
            badge = ("editable" if ed else "read-only") + (f" · via locator {t['name']}" if t is not o else "")
            f = box("Transform", badge)
            f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
            for field, label, step in (("position", "Position", 0.1), ("rotation", "Rotation (rad)", 0.05),
                                       ("scale", "Half size" if t["kind"] == "volume" else "Scale", 0.05)):
                if not t.get(field):
                    continue
                en = ed and bool(t[field].get("src")) and all(t[field]["src"])
                ve = VecEdit(t[field]["v"], en, step, lambda i, v, fld=field: self._numeric_edit(o, fld, i, v))
                self.vec_edits[field] = ve
                f.addRow(label, ve)
            hint = QLabel("Game coordinates (left-handed, Y up). Edits are written into the level script's own constants.")
            hint.setWordWrap(True)
            hint.setStyleSheet("color:#8a92a3")
            f.addRow(hint)
        if o.get("used_by"):
            f = box("Referenced by")
            for k in o["used_by"]:
                b = QPushButton(display_name(self.objects[k]))
                b.setStyleSheet("text-align:left")
                b.clicked.connect(lambda _=False, k=k: self.select(k))
                f.addRow(b)
        if o.get("behaviours"):
            g = QGroupBox("Behaviour data   [instance]")
            gl_ = QVBoxLayout(g)
            tw = self._behaviour_tree(o["behaviours"])
            gl_.addWidget(tw)
            lay.addWidget(g)
        model = self._model_for(o)
        if model:
            g = QGroupBox("Model preview")
            gl_ = QVBoxLayout(g)
            self.preview = QLabel()
            self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.preview.setMinimumHeight(240)
            self._preview_yaw = 0.7
            row = QHBoxLayout()
            for txt, d in (("⟲", -0.5), ("⟳", 0.5)):
                b = QPushButton(txt)
                b.clicked.connect(lambda _=False, d=d, m=model: self._rotate_preview(m, d))
                row.addWidget(b)
            gl_.addWidget(self.preview)
            gl_.addLayout(row)
            lay.addWidget(g)
            QTimer.singleShot(0, lambda m=model: self._rotate_preview(m, 0))
        if o["cls"] == "DO_SpawnEnemy" and o.get("template"):
            sp = self.gd.species(o["template"])
            g = QGroupBox(f"Species stats   [species · shared by every {species_of(o['template'])}]")
            gl_ = QVBoxLayout(g)
            if sp:
                gl_.addWidget(QLabel(f"Defined by {sp['script']} ({sp['class']}). Editing species stats is the next milestone."))
                gl_.addWidget(self._behaviour_tree(sp["behaviours"], expand=("m_DamageableBehaviour", "m_CombatBehaviour",
                                                                                "m_NPCAwarenessBehaviour")))
            else:
                gl_.addWidget(QLabel("No template definition found."))
            lay.addWidget(g)
        g = QGroupBox("Raw data")
        gl_ = QVBoxLayout(g)
        raw = QPlainTextEdit(json.dumps({"key": o["key"], "raw": o.get("raw"),
                                         "position_src": (t or {}).get("position", {}).get("src") if t else None,
                                         "rotation_src": (t or {}).get("rotation", {}).get("src") if t and t.get("rotation") else None},
                                        indent=1), readOnly=True)
        raw.setFont(QFont("Consolas", 8))
        raw.setMinimumHeight(160)
        gl_.addWidget(raw)
        lay.addWidget(g)
        set_scroll_widget(self.insp_scroll, w)

    def _behaviour_tree(self, beh, expand=()):
        tw = QTreeWidget()
        tw.setHeaderLabels(["Field", "Value"])
        tw.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        for b, fields in beh.items():
            bi = QTreeWidgetItem([b.removeprefix("m_").removesuffix("Behaviour"), ""])
            tw.addTopLevelItem(bi)
            for k, v in fields.items():
                bi.addChild(QTreeWidgetItem([k, fmt(v)]))
            bi.setExpanded(b in expand)
        tw.setMinimumHeight(260)
        return tw

    def _rotate_preview(self, model, d):
        self._preview_yaw += d
        img = self.view.thumbnail(model, 256, self._preview_yaw)
        if img is not None and hasattr(self, "preview"):
            try:
                self.preview.setPixmap(QPixmap.fromImage(img))
            except RuntimeError:
                pass

    # -- editing ----------------------------------------------------------------------------------
    def fields_of(self, key):
        t = self.objects[key]
        return {k: list(t[k]["v"]) for k in ("position", "rotation", "scale") if t.get(k)}

    def apply_fields(self, key, fields):
        """Set game-space values on an object (a locator for spawners), update scene, project and UI."""
        t = self.objects[key]
        for k, v in fields.items():
            if t.get(k):
                t[k]["v"] = list(v)
        self._relink(key)
        for o in self.objects.values():
            if (o["key"] == key or o.get("locator_key") == key) and o["key"] in self.view.objects:
                self._sync_so(self.view.objects[o["key"]], o)
        if t.get("custom_objective"):
            _obj, act = editops.find_objective_action(self.ledits(), t["custom_objective"])
            if act is not None:
                for k in ("position", "rotation"):
                    if k in fields:
                        act[k] = list(fields[k])
        elif t.get("camera_uid"):
            camera = t["raw"]["camera"]
            for k in ("position", "rotation"):
                if k in fields:
                    camera[k] = [float(v) for v in fields[k]]
        elif t.get("cut_of"):                  # a cutscene's camera point
            cut = editops.find_cutscene(self.ledits(), t["cut_of"])
            pts = (cut or {}).get("points") or []
            if t["cut_index"] < len(pts):
                for k in ("position", "rotation"):
                    if k in fields:
                        pts[t["cut_index"]][k] = [round(float(v), 5) for v in fields[k]]
                self.cutpanel.point_moved(t["cut_of"], t["cut_index"])
        elif t.get("steer_of"):                # a steered titan's point or its shot target
            _cut, _i, ev = editops.find_steer(self.ledits(), *t["steer_of"])
            pts = (ev or {}).get("points") or []
            if "position" in fields and t["steer_index"] < len(pts):
                field = "target" if t["kind"] == "aimpoint" else "position"
                pts[t["steer_index"]][field] = [round(float(v), 4) for v in fields["position"]]
            if "rotation" in fields and t["kind"] == "steerpoint" and t["steer_index"] < len(pts):
                pts[t["steer_index"]]["yaw"] = round(float(fields["rotation"][1]), 5)    # the way it faces
                self.cutpanel.point_moved(t["steer_of"][0], None)
        elif t.get("path_of"):                 # a path point: stored as the offset from its model
            rec = editops.find_added(self.ledits(), t["path_of"])
            pts = ((rec or {}).get("path") or {}).get("points") or []
            if rec is not None and "position" in fields and t["path_index"] < len(pts):
                pts[t["path_index"]] = [round(float(fields["position"][k]) - float(rec["position"][k]), 4)
                                        for k in range(3)]
        elif t.get("teleport_of"):             # a teleport's destination or portal
            rec = editops.find_added(self.ledits(), t["teleport_of"])
            if rec is not None:
                dest = t["kind"] == "teleportdest"
                if "position" in fields:
                    base = [0.0] * 3 if dest else rec["position"]
                    rec["destination" if dest else "portal"] = [round(float(v) - float(b), 5)
                                                                for v, b in zip(fields["position"], base)]
                if "rotation" in fields:
                    rec["facing" if dest else "portal_turn"] = round(float(fields["rotation"][1]), 5)
        elif t.get("added"):
            rec = editops.find_added(self.ledits(), t["added"])
            if rec is not None:
                for k, v in fields.items():
                    if k in rec:
                        rec[k] = list(v)
                if "position" in fields:       # a prop's path points and a teleport's portal follow
                    for pt in editops.path_points(rec) + editops.teleport_parts(rec):
                        po = self.objects.get(pt["key"])
                        if po is not None:
                            po["position"]["v"] = list(pt["position"]["v"])
                            if pt["key"] in self.view.objects:
                                self._sync_so(self.view.objects[pt["key"]], po)
        else:
            L = self.ledits(create=True)["transforms"]
            L[key] = {k: list(v) for k, v in fields.items() if t.get(k) and t[k].get("src") and all(t[k]["src"])}
        if key in self.items:
            self.items[key].setForeground(0, QColor("#f28c28"))
        for o in self.objects.values():
            if o.get("locator_key") == key and o["key"] in self.items:
                self.items[o["key"]].setForeground(0, QColor("#f28c28"))
        sel = self.objects.get(self.view.selected)
        if sel is not None and self.target_of(sel)["key"] == key:
            for f, ve in getattr(self, "vec_edits", {}).items():
                if t.get(f):
                    ve.set_values(t[f]["v"])
        if t["kind"] in ("model", "prop", "pathpoint", "campoint", "steerpoint", "aimpoint", "camera", "volume",
                         "teleportdest", "teleportportal"):
            self.update_view_paths()
        self.view.update()

    def _numeric_edit(self, o, field, i, value):
        t = self.target_of(o)
        before = self.fields_of(t["key"])
        after = json.loads(json.dumps(before))
        if abs(after[field][i] - value) < 1e-7:
            return
        after[field][i] = value
        self.undo.push(TransformCommand(self, t["key"], before, after, f"{field} {display_name(o)}"))

    def _drag_start(self, key):
        o = self.objects[key]
        if not self.editable(o):
            self._drag_before = None
            self.statusBar().showMessage("This object's transform is not stored as editable constants (read-only).", 4000)
            return
        self._drag_before = self.fields_of(self.target_of(o)["key"])

    def _drag_live(self, key, pos, rot):
        so = self.view.objects[key]
        o = self.objects[key]
        t = self.target_of(o)
        for x in self.objects.values():  # move linked spawners/locator together while dragging
            if x["key"] != key and (x["key"] == t["key"] or x.get("locator_key") == t["key"]) and x["key"] in self.view.objects:
                xs = self.view.objects[x["key"]]
                xs.pos, xs.rot = list(so.pos), so.rot
        for f, val in (("position", so.pos), ("rotation", so.rot), ("scale", so.scale)):
            if f in getattr(self, "vec_edits", {}) and val is not None:
                self.vec_edits[f].set_values(val)

    def _drag_end(self, key):
        so = self.view.objects[key]
        o = self.objects[key]
        if self._drag_before is None:
            self._sync_so(so, o)
            self.view.update()
            return
        t = self.target_of(o)
        after = dict(self._drag_before)
        after["position"] = [round(v, 5) for v in so.pos]
        if t.get("rotation") and so.rot is not None:
            after["rotation"] = [round(v, 5) for v in so.rot]
        if t.get("scale") and so.scale is not None and o["kind"] in ("prop", "volume", "model"):
            after["scale"] = [round(v, 5) for v in so.scale]
        self.undo.push(TransformCommand(self, t["key"], self._drag_before, after,
                                        f"{self.view.mode} {display_name(o)}"))
        self._drag_before = None

    def _set_mode(self, m):
        self.view.mode = m
        self.view.update()

    # -- structural edits (replace / duplicate / copy / paste / delete / add) ---------------------
    def _edit(self, text, mutate, select=None):
        """Run mutate(ledits) on a copy of this level's edits and push it as one undoable command."""
        before = json.loads(json.dumps(self.ledits(create=True)))
        after = json.loads(json.dumps(before))
        result = mutate(after)
        if result is False:
            return False
        self.undo.push(LevelEditCommand(self, before, after, text, select))
        return True

    def selected_object(self):
        key = self.view.selected or getattr(self, "sel_key", None)
        return self.objects.get(key) if key else None

    def compatible_templates(self, o):
        if o["cls"] == "DO_SpawnEnemy" or (o.get("template") or "").startswith("Characters:"):
            return [t for t in self._templates if t["name"].startswith("Characters:") and t.get("package")]
        if o["cls"] == "DO_SpawnCollectable":
            return [t for t in self._templates if t["name"].startswith("Collectables:")]
        return [t for t in self._templates if t.get("package") and not t["name"].startswith(("Characters:", "Accessories:"))]

    def replace_selected(self, template=None):
        o = self.selected_object()
        if o is None or not (o["kind"] == "prop" or o["cls"] in ("DO_SpawnEnemy", "DO_SpawnCollectable")):
            QMessageBox.information(self, APP_NAME, "Select a prop, collectable or enemy spawner to replace.")
            return
        if template is None:
            d = TemplatePicker(self, f"Replace {display_name(o)} with…", self.compatible_templates(o), o.get("template"))
            if not d.exec() or not d.chosen():
                return
            template = d.chosen()
        if template == o.get("template"):
            return
        key = o["key"]

        def mutate(L):
            if o.get("custom_objective"):
                _obj, act = editops.find_objective_action(L, o["custom_objective"])
                if act is None:
                    return False
                act["species"] = template
                act["opening"] = ""          # opening moves are species-specific (a wrong one crashes)
            elif o.get("added"):
                rec = editops.find_added(L, o["added"])
                if rec["type"] == "prop":
                    rec["template"] = template
                else:
                    rec.setdefault("overrides", {})["2"] = template
            else:
                orig = next((b for b in self.base_objects if b["key"] == key), None)
                if orig is not None and orig.get("template") == template:
                    L["replace"].pop(key, None)  # back to the original asset
                else:
                    L["replace"][key] = {"template": template}
        self._edit(f"replace {display_name(o)} -> {template.split(':')[-1]}", mutate, select=key)
        self.log(f"replaced {display_name(o)} with {template} (location, group and encounter unchanged)")

    def _script_refs(self):
        """Names used as arguments anywhere in this level's objectives (gates opened by script, etc.)."""
        cache = getattr(self, "_refs_cache", {})
        if self.level not in cache:
            names = {}
            try:
                import objdump
                for ob in objdump.objectives(self.gd.read(f"levels/{self.level}/objectives.lua") or b""):
                    for _m, args, _pc in ob["steps"]:
                        for a in args:
                            names.setdefault(a.strip("'"), set()).add(ob["name"])
            except Exception:  # noqa: BLE001
                pass
            cache[self.level] = names
            self._refs_cache = cache
        return cache[self.level]

    def delete_original(self, o):
        users = sorted(self._script_refs().get(o.get("name") or "", ()))
        if users and o["kind"] == "prop":
            r = QMessageBox.question(self, APP_NAME, f"{display_name(o)} is used by the level's script "
                                     f"(objective {', '.join(users[:4])}{'...' if len(users) > 4 else ''}).\n"
                                     "Deleting it can break that part of the level. Delete anyway?")
            if r != QMessageBox.StandardButton.Yes:
                return
        key = o["key"]

        def mutate(L):
            if key in L.setdefault("delete", []):
                return False
            L["delete"].append(key)
            L.get("transforms", {}).pop(key, None)
            L.get("replace", {}).pop(key, None)
        self._edit(f"delete {display_name(o)}", mutate)
        self.log(f"deleted {display_name(o)} (original object; removed from the level script on export - "
                 "select it under 'Deleted' in the hierarchy to restore)")

    def make_original_move(self, o):
        """An original prop that should move: delete it and add a copy in its place with a path (a placed prop's
        path works like a model prop's: propbuild moving game props)."""
        users = sorted(self._script_refs().get(o.get("name") or "", ()))
        if users:
            r = QMessageBox.question(self, APP_NAME, f"{display_name(o)} is used by the level's script (objective "
                                     f"{', '.join(users[:4])}{'...' if len(users) > 4 else ''}). The moving copy gets "
                                     "a new name, so that part of the level won't find it. Make it move anyway?")
            if r != QMessageBox.StandardButton.Yes:
                return
        rec = editops.copy_record(o, self.objects, self.level, self.gd)
        rec.pop("level", None)
        uid = editops.new_uid()
        rec.update(uid=uid, name=editops.unique_name(o.get("name") or rec["template"].split(":")[-1], uid),
                   path=json.loads(json.dumps(propbuild.PATH_DEFAULTS)))
        key = o["key"]

        def mutate(L):
            if key not in L.setdefault("delete", []):
                L["delete"].append(key)
            L.get("transforms", {}).pop(key, None)
            L.setdefault("added", []).append(rec)
        self._edit(f"make {display_name(o)} move", mutate, select=f"added|{uid}")
        self.log(f"{display_name(o)} replaced by a moving copy ({rec['name']}); the original is removed on export")

    def restore_selected(self):
        o = self.selected_object()
        if o is None or not o.get("deleted"):
            return
        key = o["key"]

        def mutate(L):
            L["delete"] = [k for k in L.get("delete", []) if k != key]
        self._edit(f"restore {display_name(o)}", mutate, select=key)

    def set_group(self, o, group):
        """Move an enemy/collectable spawner (original, copy or custom-objective enemy) to another spawn group."""
        group = group.strip()
        if not group or group == o.get("group"):
            return
        key = o["key"]

        def mutate(L):
            if o.get("custom_objective"):
                _obj, act = editops.find_objective_action(L, o["custom_objective"])
                if act is None:
                    return False
                act["group"] = group
            elif o.get("added"):
                rec = editops.find_added(L, o["added"])
                rec.setdefault("overrides", {})["0"] = group
            else:
                orig = next((b for b in self.base_objects if b["key"] == key), None)
                if orig is not None and orig.get("group") == group:
                    L.setdefault("regroup", {}).pop(key, None)
                else:
                    L.setdefault("regroup", {})[key] = group
        self._edit(f"group {display_name(o)} -> {group}", mutate, select=key)

    def set_prop_groups(self, o, add=None, remove=None):
        name = o.get("name")

        def mutate(L):
            G = L.setdefault("groups", {})
            if add:
                m = G.setdefault(add, {"props": []})["props"]
                if name in m:
                    return False
                m.append(name)
            if remove:
                m = (G.get(remove) or {}).get("props", [])
                if name not in m:
                    return False
                m.remove(name)
        self._edit(f"{'add' if add else 'remove'} {name} {'to' if add else 'from'} group {add or remove}", mutate,
                   select=o["key"])

    def set_titans(self, titans, refresh=True):
        """Custom titans: register them with the game data and as enemy templates in every picker."""
        self.project["titans"] = titans
        if not titans:
            self.project.pop("titans", None)
        self.gd.set_custom_titans(titans)
        self._templates = [t for t in self._templates if not t.get("custom")]
        from .gfx import Renderer
        for t in titans:
            src = self.tpl_by_name.get(t["source"], {})
            model = src.get("package")
            import base64
            tex = {k: base64.b64decode(v["mips"][0]["png"]) for k, v in (t.get("textures") or {}).items()
                   if v and v.get("mips")}
            if (t.get("skin") or {}).get("body"):          # the palette skin's body image replaces the skin texture
                info = self.titanpanel.skin_info(t["source"]) if hasattr(self, "titanpanel") else None
                if info:
                    tex[info["texture"]] = base64.b64decode(t["skin"]["body"])
            if t.get("custom_rig"):
                from cotlib import customtitan, p3d, titansize
                cfg = t["custom_rig"]
                size = titansize.scale_of(cfg)
                model = "rig/"+hashlib.sha256(f"{size:g}/{cfg['glb']}".encode()).hexdigest()+".p3d"
                if core._vkey(model) not in self.gd.previews:
                    chunks = customtitan.model_chunks(self.gd, titansize.load(cfg), customtitan.identifier(t), [])
                    self.gd.previews[core._vkey(model)] = p3d.dump(p3d.Chunk(p3d.ROOT_ID,b"",chunks))
            elif model and tex:
                h = hashlib.md5(b"".join(k.encode() + v[:4000] + str(len(v)).encode()
                                         for k, v in sorted(tex.items()))).hexdigest()[:12]
                vid = f"{t['name']}|{h}"
                Renderer.VARIANTS[vid] = (model, tex)
                model = f"variant|{vid}"
            rec = {"name": t["name"], "category": t["name"].split(":")[0], "spawnable": True, "package": model,
                   "custom": True, "source": t["source"]}
            self._templates.append(rec)
            self.tpl_by_name[t["name"]] = rec
        self._templates.sort(key=lambda t: t["name"].lower())
        if refresh:
            self.titanpanel.refresh()
            self.rebuild_objects()
            self.fill_assets()

    def open_objective(self, uid):
        self.navigation.show_dock(self.dock_obj)
        self.objpanel.select_objective(uid)

    def copy_selected(self):
        o = self.selected_object()
        if o is None:
            return
        rec = editops.copy_record(o, self.objects, self.level, self.gd)
        if rec is None:
            QMessageBox.information(self, APP_NAME, "This kind of object can't be copied yet "
                                    "(props, enemy/collectable spawners and locators can).")
            return
        self.clip = rec
        core.save_json(os.path.join(core.WORKING, "clipboard.json"), rec, backup=False)
        self.statusBar().showMessage(f"Copied {display_name(o)}", 3000)

    def paste(self, at=None):
        clip = getattr(self, "clip", None) or core.load_json(os.path.join(core.WORKING, "clipboard.json"), None)
        if not clip:
            self.statusBar().showMessage("Clipboard is empty", 3000)
            return
        if at is None:
            if clip.get("level") == self.level:
                at = [clip["position"][0] + 2.0, clip["position"][1], clip["position"][2]]
                clip["position"] = at  # repeated pastes fan out
            else:
                at = self.view.world_point(self.view.width() / 2, self.view.height() / 2) or self.view.target.tolist()
        sel = self.selected_object()
        target = sel if sel is not None and sel["cls"] in ("DO_SpawnEnemy", "DO_SpawnCollectable") else None
        recs, err = editops.paste_records(clip, self.level, self.objects, self.ledits(), at, target)
        if err:
            QMessageBox.information(self, APP_NAME, err)
            return
        new_key = f"added|{recs[-1]['uid']}"

        def mutate(L):
            L["added"].extend(recs)
        self._edit(f"paste {clip.get('template') or clip.get('name')}", mutate, select=new_key)
        self.log(f"pasted {clip.get('template') or clip.get('name')} into {self.level} at "
                 f"{[round(v, 2) for v in at]}" + ("" if clip.get("level") == self.level else f" (from {clip.get('level')})"))

    def duplicate_selected(self):
        o = self.selected_object()
        if o is None:
            return
        if o.get("path_of"):
            self.add_path_point(o["path_of"], o["path_index"])
            return
        if o.get("cut_of"):
            self.cutpanel.add_point(o["cut_of"], after=o["cut_index"])
            return
        if o.get("steer_of"):
            self.cutpanel.add_steer_point(o["steer_of"], after=o["steer_index"])
            return
        if o.get("custom_objective"):
            uid, where, i = o["custom_objective"]

            def mutate_c(L):
                obj, act = editops.find_objective_action(L, o["custom_objective"])
                if act is None:
                    return False
                c = json.loads(json.dumps(act))
                c["locator"] = f"{obj['name']}_L{editops.new_uid()[:6]}"
                c["position"] = [c["position"][0] + 2.0, c["position"][1], c["position"][2]]
                if c.get("actor_name"):
                    c["actor_name"] = f"{c['actor_name']}_{editops.new_uid()[:3]}"
                editops.action_list(obj, where).insert(i + 1, c)
            self._edit(f"duplicate {display_name(o)}", mutate_c, select=f"cobj|{uid}|{where}|{i + 1}")
            return
        saved = getattr(self, "clip", None)
        self.copy_selected()
        if getattr(self, "clip", None) is not saved and self.clip:
            self.paste()
        self.clip = saved if saved is not None else self.clip

    def delete_selected(self):
        o = self.selected_object()
        if o is None:
            return
        if o.get("camera_uid"):
            self.camerapanel.remove(o["camera_uid"])
            return
        if o.get("added") and any(c["volume"] == o["key"] for c in self.ledits().get("cameras", [])):
            QMessageBox.information(self, APP_NAME, "Reassign or delete the gameplay cameras using this volume first.")
            return
        if o.get("custom_objective"):
            uid, where, i = o["custom_objective"]

            def mutate_c(L):
                obj = next((x for x in L.get("objectives", []) if x["uid"] == uid), None)
                acts = editops.action_list(obj, where) if obj else []
                if i >= len(acts):
                    return False
                del acts[i]
            self._edit(f"delete {display_name(o)} from {o.get('objective')}", mutate_c)
            return
        if o.get("path_of"):
            self.remove_path_point(o["path_of"], o["path_index"])
            return
        if o.get("teleport_of"):
            QMessageBox.information(self, APP_NAME, "This belongs to a teleport. To remove the teleport, select and "
                                    "delete its box.")
            return
        if o.get("cut_of"):
            self.cutpanel.remove_point(o["cut_of"], o["cut_index"])
            return
        if o.get("steer_of"):
            if o["kind"] == "aimpoint":
                self.cutpanel.set_steer_target(o["steer_of"], o["steer_index"], False)
            else:
                self.cutpanel.remove_steer_point(o["steer_of"], o["steer_index"])
            return
        if not o.get("added") and editops.can_delete_original(o):
            self.delete_original(o)
            return
        if not o.get("added"):
            QMessageBox.information(self, APP_NAME, "Only objects added in the editor can be deleted for now.\n"
                                    "Props, enemy and collectable spawners can be deleted; locators and trigger "
                                    "volumes can't, because objectives and spawners refer to them by name.")
            return

        def mutate(L):
            rec = editops.find_added(L, o["added"])
            drop = {o["added"]}
            if rec and rec["type"] == "spawn":  # also drop its own added locator if nothing else uses it
                loc = rec.get("overrides", {}).get("3")
                users = [a for a in L["added"] if a["type"] == "spawn" and a.get("overrides", {}).get("3") == loc]
                if len(users) == 1:
                    drop |= {a["uid"] for a in L["added"] if a["type"] == "locator" and a["name"] == loc}
            L["added"] = [a for a in L["added"] if a["uid"] not in drop]
        self._edit(f"delete {display_name(o)}", mutate)

    def add_asset(self, template):
        """Place a new instance of an asset at the surface under the centre of the view."""
        t = self.tpl_by_name.get(template)
        if t is None:
            return
        at = self.view.world_point(self.view.width() / 2, self.view.height() / 2) or self.view.target.tolist()
        if template.startswith("Characters:"):
            sel = self.selected_object()
            if sel is None or sel["cls"] != "DO_SpawnEnemy":
                QMessageBox.information(self, APP_NAME, "To add an enemy, first select an enemy spawner in this level: "
                                        "the new enemy joins its group and encounter.")
                return
            clip = {"type": "spawn", "cls": "DO_SpawnEnemy", "template": template, "actor_name": "",
                    "locator": "Locator", "position": at, "rotation": [0.0, 0.0, 0.0], "level": self.level,
                    "key": sel["key"]}
        else:
            uid = editops.new_uid()
            clip = {"type": "prop", "template": template, "name": template.split(":")[-1], "position": at,
                    "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0], "colour": [255.0, 255.0, 255.0],
                    "level": self.level}
        saved = getattr(self, "clip", None)
        self.clip = clip
        self.paste(at=at)
        self.clip = saved

    ROLE_NAMES = {"checkpoint": "Checkpoint", "death": "DeathZone", "level_end": "LevelEnd", "mask_grind": "MaskGrind",
                  "teleport": "Teleport"}

    def import_model(self):
        """Add > Import Model…: place a 3D model at the centre of the view (it stands there on its base)."""
        if not self.level:
            return
        d = ImportModelDialog(self, self.project.get("last_model_dir", ""))
        if not d.exec():
            return
        at = self.view.world_point(self.view.width() / 2, self.view.height() / 2) or self.view.target.tolist()
        try:
            rec = core.model_record(d.path, at, d.scale_value, d.collision)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, APP_NAME, f"Can't read the model:\n{e}")
            return
        rec["name"] = editops.unique_name(rec["name"], rec["uid"])
        self.project["last_model_dir"] = os.path.dirname(d.path)

        def mutate(L):
            L["added"].append(rec)
        self._edit(f"import model {rec['name']}", mutate, select=f"added|{rec['uid']}")
        drawn, col = d.counts()
        self.log(f"imported model {rec['name']} ({drawn} triangles, {col} with collision) at "
                 f"{[round(v, 2) for v in at]}, scale {d.scale_value} — move / turn / scale it with W / E / R; "
                 "it is built into the level on export")

    def is_custom_level(self):
        return self.level in {c["level"] for c in core.custom_levels(self.project)}

    def add_light(self):
        """Add > Light: a point light a little above the surface at the centre of the view."""
        if not self.level:
            return
        if not self.is_custom_level():
            QMessageBox.information(self, APP_NAME, "Lights are baked into custom levels' geometry; the story "
                                    "levels' lighting is already baked into their own rooms. Open a custom level.")
            return
        at = self.view.world_point(self.view.width() / 2, self.view.height() / 2) or self.view.target.tolist()
        uid = editops.new_uid()
        rec = {"type": "light", "uid": uid, "name": editops.unique_name("Light", uid),
               "position": [round(at[0], 3), round(at[1] + 3.0, 3), round(at[2], 3)],
               **{k: (list(v) if isinstance(v, list) else v) for k, v in lighting.LIGHT_DEFAULTS.items()}}

        def mutate(L):
            L["added"].append(rec)
        self._edit(f"add light {rec['name']}", mutate, select=f"added|{uid}")
        self.log(f"added light {rec['name']} at {rec['position']} — move it with W; colour, strength, range and "
                 "shadows in the panel; Update Lighting (F6) shows it in the view")

    def set_light(self, o, **fields):
        uid = o["added"]

        def mutate(L):
            rec = editops.find_added(L, uid)
            if rec is None or all(rec.get(k) == v for k, v in fields.items()):
                return False
            rec.update(fields)
        self._edit(f"light {o['name']}: {', '.join(fields)}", mutate, select=o["key"])

    def update_lighting(self):
        """Rebuild the custom level's view with its lighting baked (it takes a few seconds on big levels)."""
        if not self.is_custom_level():
            self.log("Update Lighting: open a custom level first")
            return
        self.statusBar().showMessage("baking the level's lighting…")
        if self.apply_custom_level(reopen=True) is not None:
            self.log(f"{self.level}: lighting baked (sun, shadows, {len(core.placed_lights(self.project, self.level))} "
                     "light(s))")

    def _grind_box(self, o, box):
        """Inspector: a mask grind zone's slide surface."""
        f = box("Mask grind zone", "Definitive Edition")
        surface = QComboBox()
        for key, (label, _row) in levelmod.GRIND_SURFACES.items():
            surface.addItem(label, key)
        surface.setCurrentIndex(surface.findData(o.get("surface") or levelmod.GRIND_DEFAULT))
        surface.setToolTip("What the mask kicks up. Crash moves the same on both.")
        surface.activated.connect(lambda _i, o=o, c=surface: self.set_grind_surface(o, c.currentData()))
        f.addRow("Surface", surface)
        note = QLabel("Crash hops onto Aku Aku on every floor inside the box and can't get off until he leaves it. "
                      "Cover the whole slide, also below its floor, and make the box longer than 10 units: the hop "
                      "takes about 9. It works best on a slope.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a92a3")
        f.addRow(note)

    def set_grind_surface(self, o, surface):
        uid = o["added"]

        def mutate(L):
            rec = editops.find_added(L, uid)
            if rec is None or (rec.get("surface") or levelmod.GRIND_DEFAULT) == surface:
                return False
            rec["surface"] = surface
        self._edit(f"slide surface of {o['name']}", mutate, select=o["key"])

    def _teleport_box(self, o, box):
        """Inspector: a teleport's mode and destination."""
        rec = editops.find_added(self.ledits(), o["added"]) or {}
        f = box("Teleport")
        mode = QComboBox()
        for key, label in teleport.MODES.items():
            mode.addItem(label, key)
        mode.setCurrentIndex(max(0, mode.findData(rec.get("mode"))))
        mode.activated.connect(lambda _i, o=o, c=mode: self.set_teleport(o["added"], mode=c.currentData()))
        f.addRow("Mode", mode)
        lab = QLabel(", ".join(fmt(round(float(v), 2)) for v in rec.get("destination") or ()))
        f.addRow("Destination", lab)
        self._teleport_buttons(o["added"], f, portal=teleport.is_mojo(rec))
        if teleport.is_mojo(rec):
            text = ("The mojo rooms' portal stands in the box. Next to it the button prompt shows, and the press sends "
                    "Crash to the arrow through a fade to black. It works on foot only: on a titan the game asks him "
                    "to get off. Keep the portal inside the box, on the ground.")
        else:
            text = ("As soon as Crash walks into the box the screen fades to black, and he comes out at the arrow. "
                    "A titan he rides comes along.")
        self._note(f, text + " The arrow points the way he will face. He can walk back only through a second "
                             "teleport. Keep the box away from the place where the level starts.")

    def _teleport_part_box(self, o, box):
        """Inspector: a teleport's destination arrow or portal."""
        dest = o["kind"] == "teleportdest"
        f = box("Teleport destination" if dest else "Teleport portal")
        self._note(f, "Crash comes out here and faces the way the arrow points. Move it with W, turn it with E (or "
                      "Rotation Y below, in radians). Keep it on the ground." if dest else
                      "Crash presses the button next to it. Keep it inside the teleport's box, on the ground; it moves "
                      "along with the box.")
        self._teleport_buttons(o["teleport_of"], f, dest=not dest, box=True)

    def _teleport_buttons(self, uid, f, dest=True, portal=False, box=False):
        row = QHBoxLayout()
        for text, part, on in (("Select box", "", box), ("Select arrow", "|dest", dest), ("Select portal", "|portal", portal)):
            if on:
                b = QPushButton(text)
                b.clicked.connect(lambda _=False, k=f"added|{uid}{part}": (self.select(k), self.frame_selected()))
                row.addWidget(b)
        f.addRow(row)
        b = QPushButton("Bring arrow to view centre")
        b.setToolTip("Puts the destination on the surface at the centre of the view")
        b.clicked.connect(lambda _=False: self.set_teleport(uid, destination=self._view_centre()))
        f.addRow(b)

    @staticmethod
    def _note(f, text):
        note = QLabel(text)
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a92a3")
        f.addRow(note)

    def _view_centre(self):
        at = self.view.world_point(self.view.width() / 2, self.view.height() / 2) or self.view.target.tolist()
        return [round(float(v), 3) for v in at]

    def set_teleport(self, uid, **fields):
        """Change a teleport's record (mode, destination)."""
        def mutate(L):
            rec = editops.find_added(L, uid)
            if rec is None or all(rec.get(k) == v for k, v in fields.items()):
                return False
            rec.update(fields)
        self._edit(f"teleport {', '.join(fields)}", mutate, select=getattr(self, "sel_key", None))

    def _light_box(self, o, box):
        """Inspector: a light's colour, strength, range and shadows."""
        f = box("Light", "baked into the level")
        d = lighting.LIGHT_DEFAULTS
        col = ColorButton(o.get("color") or d["color"], "Light colour")
        col.changed.connect(lambda rgb, o=o: self.set_light(o, color=[round(c, 4) for c in rgb]))
        f.addRow("Colour", col)
        for field, label, lo, hi, step, tip in (
                ("strength", "Strength", 0.0, 10.0, 0.1, "How bright it is at its centre (1 = a white sun at noon)"),
                ("range", "Range", 0.5, 500.0, 1.0, "How far it reaches (units; Crash is about 1.5 tall): it fades "
                                                    "to nothing there")):
            sb = QDoubleSpinBox()
            sb.setRange(lo, hi)
            sb.setSingleStep(step)
            sb.setDecimals(2)
            sb.setValue(float(o.get(field) if o.get(field) is not None else d[field]))
            sb.setToolTip(tip)
            sb.editingFinished.connect(lambda sb=sb, o=o, field=field: self.set_light(o, **{field: sb.value()}))
            f.addRow(label, sb)
        cb = QCheckBox("Casts shadows")
        cb.setChecked(bool(o.get("shadows", True)))
        cb.toggled.connect(lambda on, o=o: self.set_light(o, shadows=bool(on)))
        f.addRow(cb)
        note = QLabel("Lights are baked into the custom level's vertex colours on export (the game has no "
                      "dynamic lights; characters take the colour of the ground they stand on). "
                      "Update Lighting (F6) shows the result in the view.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a92a3")
        f.addRow(note)

    def set_model_collision(self, o, on):
        uid = o["added"]

        def mutate(L):
            rec = editops.find_added(L, uid)
            if rec is None or rec.get("collision", True) == on:
                return False
            rec["collision"] = bool(on)
        self._edit(f"{'collision on' if on else 'collision off'} for {o['name']}", mutate, select=o["key"])

    # -- imported models as props, and their paths ---------------------------------------------------------
    def set_model_build_as(self, o, how):
        uid = o["added"]

        def mutate(L):
            rec = editops.find_added(L, uid)
            if rec is None or rec.get("build_as", "level") == how:
                return False
            if how == "prop":
                rec["build_as"] = "prop"
            else:
                rec.pop("build_as", None)
        self._edit(f"{o['name']}: build as {'a prop' if how == 'prop' else 'part of the level'}", mutate,
                   select=o["key"])

    def set_model_path(self, o, **changes):
        """Change a model prop's moving settings (record "path", propbuild.PATH_DEFAULTS). moving=False drops the
        path, moving=True gives it the default two points (the model's place and one 4 units along X)."""
        uid = o["added"]

        def mutate(L):
            rec = editops.find_added(L, uid)
            if rec is None:
                return False
            if changes.get("moving") is False:
                if not rec.get("path"):
                    return False
                rec.pop("path")
                return
            path = rec.setdefault("path", json.loads(json.dumps(propbuild.PATH_DEFAULTS)))
            if changes.get("moving") is True:
                return
            if all(path.get(k) == v for k, v in changes.items()):
                return False
            path.update(changes)
        self._edit(f"{o['name']}: moving {', '.join(changes)}", mutate, select=o["key"])

    def add_path_point(self, uid, after=None):
        """A new path point after stored point `after` (None = at the end): halfway to the next one, or past the
        last one in the direction the path was going."""
        made = []

        def mutate(L):
            rec = editops.find_added(L, uid)
            if rec is None:
                return False
            pts = rec.setdefault("path", json.loads(json.dumps(propbuild.PATH_DEFAULTS))).setdefault("points", [])
            full = [[0.0, 0.0, 0.0]] + pts
            i = len(pts) - 1 if after is None else after        # stored index the new point follows
            a = full[i + 1]
            if i + 2 < len(full):
                b = full[i + 2]
                new = [(a[k] + b[k]) / 2 for k in range(3)]
            else:
                prev = full[i] if i >= 0 else [a[0] - 4.0, a[1], a[2]]
                d = [a[k] - prev[k] for k in range(3)]
                if sum(v * v for v in d) < 1e-6:
                    d = [4.0, 0.0, 0.0]
                new = [a[k] + d[k] for k in range(3)]
            pts.insert(i + 1, [round(v, 4) for v in new])
            made.append(f"added|{uid}|pt{i + 1}")
        if self._edit("add path point", mutate) and made:
            self.select(made[0])

    def remove_path_point(self, uid, i):
        def mutate(L):
            rec = editops.find_added(L, uid)
            pts = ((rec or {}).get("path") or {}).get("points") or []
            if i >= len(pts) or len(pts) <= 1:
                return False                     # a path keeps its second point (untick Moving to drop it)
            del pts[i]
        if self._edit("remove path point", mutate, select=f"added|{uid}") is False:
            QMessageBox.information(self, APP_NAME, "A path needs at least two points: the model itself and one "
                                    "more. Untick 'Moves along a path' to make it stand still.")

    def _moving_box(self, o, box):
        """Inspector: a moving prop's path (a model prop or a placed game prop; its points are objects of their own,
        under Path points)."""
        rec = editops.find_added(self.ledits(), o["added"]) or {}
        path = rec.get("path")
        f = box("Moving", "in game")
        mv = QCheckBox("Moves along a path")
        mv.setChecked(bool(path))
        mv.toggled.connect(lambda on, o=o: self.set_model_path(o, moving=bool(on)))
        f.addRow(mv)
        if not path:
            note = QLabel("Tick to give it a path: two points to start with (the model itself and one more), "
                          "joined by a line in the view. Drag the points with the gizmo, add more for a longer route.")
            note.setWordWrap(True)
            note.setStyleSheet("color:#8a92a3")
            f.addRow(note)
            return
        p = dict(propbuild.PATH_DEFAULTS, **path)
        mode = QComboBox()
        mode.addItem("Back and forth, again and again", "back_and_forth")
        mode.addItem("Once (stops at the last point)", "once")
        mode.setCurrentIndex(max(0, mode.findData(p["mode"])))
        mode.currentIndexChanged.connect(lambda _i, o=o, c=mode: self.set_model_path(o, mode=c.currentData()))
        f.addRow("Movement", mode)
        start = QComboBox()
        start.addItem("When the level starts", "level")
        start.addItem("On a message (objective action 'Start / stop a moving model')", "message")
        start.setCurrentIndex(max(0, start.findData(p["start"])))
        start.currentIndexChanged.connect(lambda _i, o=o, c=start: self.set_model_path(o, start=c.currentData()))
        f.addRow("Starts", start)
        for field, label, lo, hi, step, tip in (
                ("pause", "Pause at each point (s)", 0.0, 60.0, 0.5,
                 "How long it stops at every point of the path. It moves at the game's own platform pace "
                 "(the game has no speed setting for it)"),):
            sb = QDoubleSpinBox()
            sb.setRange(lo, hi)
            sb.setSingleStep(step)
            sb.setDecimals(2)
            sb.setValue(float(p[field]))
            sb.setToolTip(tip)
            sb.editingFinished.connect(lambda sb=sb, o=o, field=field: self.set_model_path(o, **{field: sb.value()}))
            f.addRow(label, sb)
        pts = p.get("points") or []
        lst = QLabel("Point 1: the model itself<br>" + "<br>".join(
            f"Point {i + 2}: {', '.join(f'{v:+.2f}' for v in off)} from it" for i, off in enumerate(pts)))
        lst.setStyleSheet("color:#c9cfdb")
        f.addRow("Path", lst)
        row = QHBoxLayout()
        b = QPushButton("+ Add point")
        b.setToolTip("Add a point after the last one (select a point to add one after it, or to remove it)")
        b.clicked.connect(lambda _=False, uid=o["added"]: self.add_path_point(uid))
        row.addWidget(b)
        b = QPushButton("Select point 2")
        b.clicked.connect(lambda _=False, uid=o["added"]: self.select(f"added|{uid}|pt0"))
        row.addWidget(b)
        f.addRow(row)
        note = QLabel("The orange line in the view is the route it takes. Its points move with the model when you "
                      "move the model. On a message: it stands still until an objective sends 'Start moving'.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a92a3")
        f.addRow(note)

    def _path_point_box(self, o, box):
        uid, i = o["path_of"], o["path_index"]
        rec = editops.find_added(self.ledits(), uid) or {}
        n = len(((rec.get("path") or {}).get("points") or [])) + 1
        f = box("Path point", f"point {i + 2} of {n}")
        note = QLabel(f"A point on the route of {rec.get('name', '?')}. Move it with the gizmo (W) or the "
                      "Position fields below. Ctrl+D adds a point after it, Delete removes it.")
        note.setWordWrap(True)
        f.addRow(note)
        row = QHBoxLayout()
        for text, slot in (("+ Add point after", lambda: self.add_path_point(uid, i)),
                           ("Remove point", lambda: self.remove_path_point(uid, i)),
                           ("Select the model", lambda: self.select(f"added|{uid}"))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            row.addWidget(b)
        f.addRow(row)

    def update_view_paths(self):
        """The lines of the model props' paths in the view: [(points, colour)]."""
        paths = []
        for o in self.objects.values():
            moving = (o["kind"] == "model" and o.get("build_as") == "prop") or (o["kind"] == "prop" and o.get("added"))
            if not moving or o.get("deleted"):
                continue
            pts = sorted((p for p in self.objects.values() if p.get("path_of") == o["added"]),
                         key=lambda p: p["path_index"])
            if pts:
                paths.append(([list(o["position"]["v"])] + [list(p["position"]["v"]) for p in pts],
                              (1.0, 0.72, 0.15)))
        cams, facings = [], []
        for cut in self.ledits().get("cutscenes", []):
            keys = [f"cut|{cut['uid']}|{i}" for i in range(len(cut.get("points") or []))]
            objs = [self.objects[k] for k in keys if k in self.objects]
            if len(objs) > 1:
                paths.append(([list(c["position"]["v"]) for c in objs], (0.35, 0.9, 1.0)))
            for c in objs:
                cams.append((list(c["position"]["v"]), list(c["rotation"]["v"]), c["key"] == self.view.selected))
            # steered titans: their route (green) and each ranged shot's line to its target (red)
            for p in cut.get("points") or []:
                for ev in p.get("events") or []:
                    if ev.get("type") != "steer" or not ev.get("uid"):
                        continue
                    route, shots = [], []
                    _obj, spawn = steermod.spawn_of(self.ledits().get("objectives", []), ev)
                    for j, sp in enumerate(ev.get("points") or []):      # from the data: an unturned point follows
                        facings.append((list(sp["position"]), steermod.point_yaw(ev, j, (spawn or {}).get("position"))))
                    for j, _sp in enumerate(ev.get("points") or []):
                        so = self.objects.get(f"steer|{cut['uid']}|{ev['uid']}|{j}")
                        ao = self.objects.get(f"aim|{cut['uid']}|{ev['uid']}|{j}")
                        if so is not None:
                            route.append(list(so["position"]["v"]))
                            if ao is not None:
                                shots.append([list(so["position"]["v"]), list(ao["position"]["v"])])
                    if len(route) > 1:
                        paths.append((route, (0.45, 1.0, 0.35)))
                    for line in shots:
                        paths.append((line, (1.0, 0.25, 0.3)))
        for o in self.objects.values():        # a teleport's box to its destination
            dest = self.objects.get(o["key"] + "|dest") if o.get("role") == "teleport" else None
            if dest is not None:
                paths.append(([list(o["position"]["v"]), list(dest["position"]["v"])], CAT_COLORS["Teleports"]))
        self.view.paths = paths
        self.view.cameras = cams
        self.view.facings = facings

    def add_volume(self, name=None, size=None, role=None):
        """Place a new trigger box on the surface at the centre of the view; returns its name.
        role: None (objectives can start in it), "checkpoint", "death", "level_end", "mask_grind" or "teleport"."""
        # half-extents: an 8 x 6 x 8 box. Mask grind zones are longer: Crash's hop onto the mask alone takes 9 units.
        size = size or ((6.0, 4.0, 15.0) if role == "mask_grind" else (4.0, 3.0, 4.0))
        at = self.view.world_point(self.view.width() / 2, self.view.height() / 2) or self.view.target.tolist()
        uid = editops.new_uid()
        name = editops.unique_name(name or self.ROLE_NAMES.get(role, "TriggerVolume"), uid)
        rec = {"type": "volume", "uid": uid, "name": name, "position": [round(at[0], 3), round(at[1] + size[1] / 2, 3),
               round(at[2], 3)], "rotation": [0.0, 0.0, 0.0], "scale": list(size)}
        if role:
            rec["role"] = role
        if role == "teleport":                 # the arrow starts just outside the box, pointing away from it
            rec.update(mode="fade", destination=[round(at[0], 3), round(at[1], 3), round(at[2] + size[2] + 4, 3)],
                       facing=0.0, portal=teleport.default_portal(size), portal_turn=0.0)

        def mutate(L):
            L["added"].append(rec)
        self._edit(f"add trigger volume {name}", mutate, select=f"added|{uid}")
        self.log(f"added trigger volume {name} at {rec['position']} size {rec['scale']} — scale it with R / the "
                 "Size fields; " + {"mask_grind": "Crash mask grinds on every floor inside it (Definitive Edition)",
                                    "teleport": "it sends Crash to the arrow; choose the mode in the Inspector"}.get(
                                        role, "objectives can start when the player enters it"))
        return name

    def _asset_menu(self, pos):
        it = self.assets.itemAt(pos)
        if it is None:
            return
        name = it.data(Qt.ItemDataRole.UserRole)
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addAction("Add to level at view centre", lambda: self.add_asset(name))
        if self.tpl_by_name.get(name, {}).get("custom"):
            m.addAction("Edit in Titan Maker", lambda: (self.navigation.show_dock(self.dock_titans), self.titanpanel.select(name)))
        sel = self.selected_object()
        if sel is not None and (sel["kind"] == "prop" or sel["cls"] in ("DO_SpawnEnemy", "DO_SpawnCollectable")):
            m.addAction(f"Replace selected ({display_name(sel)}) with this", lambda: self.replace_selected(name))
        m.exec(self.assets.viewport().mapToGlobal(pos))

    def export_mod(self):
        L = core.strip_project(self.project)
        if not L["levels"] and not L.get("titans") and not L.get("custom_levels"):
            QMessageBox.information(self, APP_NAME, "There are no edits to export yet.")
            return
        d = ModExportDialog(self, self.project.get("mod_meta", {}), sorted(L["levels"]))
        if not d.exec():
            return
        meta = d.meta()
        self.project["mod_meta"] = meta
        self.save()
        mods = os.path.join(core.ROOT, "Mods")
        os.makedirs(mods, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in " -_." else "_" for c in meta["name"]).strip() or "mod"
        path, _ = QFileDialog.getSaveFileName(self, "Save mod", os.path.join(mods, safe + ".cott"),
                                              "Crash of the Titans mod (*.cott)")
        if not path:
            return
        # validate: the edits must apply cleanly to the original data before we hand them out
        try:
            lines = []
            core.build_replacements(self.gd, L, None, log=lines.append)
            for ln in lines:
                if ln.startswith("warning"):
                    self.log(ln)
        except Exception as e:
            QMessageBox.critical(self, APP_NAME, f"The edits could not be applied:\n{e}")
            return
        info = core.write_mod(path, meta, self.project, self.gd)
        self.log(f"mod saved: {path} ({info['name']} v{info['version']} by {info['author'] or 'unknown'}; "
                 f"levels {', '.join(info['levels'])})")
        self.statusBar().showMessage(f"Mod saved: {os.path.basename(path)}", 5000)

    # -- assets -----------------------------------------------------------------------------------
    def _asset_haystack(self, t):
        """Searchable text for a template: its name, package file name, and every instance name / level that
        uses it (so 'FallingTree' finds StateProps:L1:sp_Whumpa_strongTree)."""
        u = self.usage.get(t["name"], {})
        pkg = self.gd.nice_name(t["package"]) if t["package"] else ""
        return " ".join([t["name"], pkg, " ".join(u.get("names", [])), " ".join(u.get("levels", []))]).lower()

    def fill_assets(self):
        q = self.asset_search.text().strip().lower()
        cat = self.asset_cat.currentData() or ""
        self.assets.clear()
        n = 0
        level_tpls = {o.get("template") for o in self.objects.values() if isinstance(o.get("template"), str)}
        for t in self._templates:
            if cat == "@level":
                if t["name"] not in level_tpls:
                    continue
            elif cat == "@custom":
                if not t.get("custom"):
                    continue
            elif cat and t["category"] != cat:
                continue
            if q and not all(w in self._asset_haystack(t) for w in q.split()):
                continue
            u = self.usage.get(t["name"], {})
            label = t["name"].split(":")[-1] + ("  ★" if t.get("custom") else "")
            uses = u.get("count", 0)
            it = QListWidgetItem(f"{label}\n{uses} use{'s' if uses != 1 else ''}" if uses else label)
            examples = ", ".join(u.get("names", [])[:6])
            it.setToolTip((f"{t['name']}\ncustom titan (Titan Maker), copy of {t['source']}" if t.get("custom") else
                           f"{t['name']}\n{self.gd.nice_name(t['package']) if t['package'] else '(no model package found)'}")
                          + (f"\nused in: {', '.join(u.get('levels', []))}\ne.g. {examples}" if uses else "\nnot placed in any level"))
            it.setData(Qt.ItemDataRole.UserRole, t["name"])
            if t["package"]:
                cached = self._thumb_path(t["package"])
                if os.path.exists(cached):
                    it.setIcon(QIcon(cached))
            else:
                it.setIcon(self._no_model_icon())
            it.setSizeHint(QSize(132, 160))
            self.assets.addItem(it)
            n += 1
        self.asset_count.setText(f"{n} assets")
        QTimer.singleShot(50, self._queue_visible_thumbs)

    def _no_model_icon(self):
        if not hasattr(self, "_nomodel"):
            pm = QPixmap(112, 112)
            pm.fill(QColor("#1b1e25"))
            from PySide6.QtGui import QPainter
            p = QPainter(pm)
            p.setPen(QColor("#8a92a3"))
            p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "no model\n(script object)")
            p.end()
            self._nomodel = QIcon(pm)
        return self._nomodel

    def build_usage(self):
        """template -> {count, levels, names} over every level; cached (levels never change on disk)."""
        cpath = os.path.join(core.CACHE, "template_usage.json")
        if os.path.exists(cpath):
            return json.load(open(cpath))
        usage = {}
        for lvl in self.gd.levels():
            self.statusBar().showMessage(f"Indexing asset usage: {lvl}…")
            QApplication.processEvents()
            try:
                objs = self.gd.level(lvl)["objects"]
            except Exception:
                continue
            for o in objs:
                t = o.get("template")
                if isinstance(t, str):
                    u = usage.setdefault(t, {"count": 0, "levels": [], "names": []})
                    u["count"] += 1
                    if lvl not in u["levels"]:
                        u["levels"].append(lvl)
                    nm = o.get("actor_name") or o.get("name")
                    if isinstance(nm, str) and nm and nm not in u["names"] and len(u["names"]) < 40:
                        u["names"].append(nm)
        os.makedirs(core.CACHE, exist_ok=True)
        json.dump(usage, open(cpath, "w"))
        return usage

    def show_in_assets(self, template):
        self.navigation.show_dock(self.dock_assets)
        self.asset_cat.setCurrentIndex(0)
        self.asset_search.setText("")
        self.fill_assets()
        for i in range(self.assets.count()):
            it = self.assets.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == template:
                self.assets.setCurrentItem(it)
                self.assets.scrollToItem(it)
                self._queue_visible_thumbs()
                return

    def _thumb_path(self, pkg):
        return os.path.join(THUMBS, hashlib.md5(pkg.encode()).hexdigest() + ".png")

    def _queue_visible_thumbs(self):
        import shiboken6
        # items of an earlier fill of the list (project switch, category change) are deleted: drop them
        self._thumb_queue = [it for it in self._thumb_queue if shiboken6.isValid(it)]
        vp = self.assets.viewport().rect()
        for i in range(self.assets.count()):
            it = self.assets.item(i)
            if it.icon().isNull() and self.assets.visualItemRect(it).intersects(vp.adjusted(0, -200, 0, 600)):
                if it not in self._thumb_queue:
                    self._thumb_queue.append(it)
        if self._thumb_queue:
            self.thumb_timer.start()

    def _make_thumbs(self):
        if not self._thumb_queue:
            self.thumb_timer.stop()
            return
        it = self._thumb_queue.pop(0)
        try:
            name = it.data(Qt.ItemDataRole.UserRole)
        except RuntimeError:
            return
        pkg = self.tpl_by_name[name]["package"]
        path = self._thumb_path(pkg)
        try:
            img = self.view.thumbnail(pkg, 112)
        except Exception as e:
            self.log(f"thumbnail {name}: {e}")
            img = None
        if img is not None:
            os.makedirs(THUMBS, exist_ok=True)
            img.save(path)
            try:
                it.setIcon(QIcon(QPixmap.fromImage(img)))
            except RuntimeError:
                pass

    def _asset_clicked(self, it):
        name = it.data(Qt.ItemDataRole.UserRole)
        t = self.tpl_by_name[name]
        uses = [o for o in self.objects.values() if o.get("template") == name]
        fake = {"key": f"asset|{name}", "kind": "asset", "cls": t["category"], "name": name.split(":")[-1],
                "template": name, "package": t["package"], "raw": {"template": name, "spawnable": t["spawnable"]}}
        self.view.selected = None
        self.view.update()
        self.show_inspector(fake)
        w = self.insp_scroll.widget()
        g = QGroupBox(f"Instances in {self.level} ({len(uses)})")
        f = QVBoxLayout(g)
        for o in uses[:60]:
            b = QPushButton(display_name(o))
            b.setStyleSheet("text-align:left")
            b.clicked.connect(lambda _=False, k=o["key"]: (self.select(k), self.frame_selected()))
            f.addWidget(b)
        note = QLabel("Double-click or right-click > Add to place it (enemies join the selected spawner's group); "
                      "custom titans can also be added in Objectives > + Enemy.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a92a3")
        f.addWidget(note)
        w.layout().insertWidget(2, g)
        if t.get("custom"):
            b = QPushButton(f"Edit {name.split(':')[-1]} in Titan Maker")
            b.clicked.connect(lambda _=False: (self.navigation.show_dock(self.dock_titans), self.titanpanel.select(name)))
            w.layout().insertWidget(2, b)
        if t["category"] == "Characters":
            sp = self.gd.species(name)
            if sp:
                g2 = QGroupBox("Species stats   [species]")
                l2 = QVBoxLayout(g2)
                l2.addWidget(self._behaviour_tree(sp["behaviours"], expand=("m_DamageableBehaviour", "m_CombatBehaviour")))
                w.layout().insertWidget(3, g2)

    # -- test start / export / play ---------------------------------------------------------------
    def set_test_start(self, pos):
        pos = [round(v, 4) for v in pos]
        pos[1] += 1.0
        self.test_start = {"level": self.level, "position": pos}
        self.view.test_start = pos
        self.view.update()
        self.log(f"test start: {self.level} {pos}")
        self.statusBar().showMessage(f"Test start set at {pos}", 5000)

    def _clear_test_start(self):
        self.test_start = self.view.test_start = None
        self.view.update()
        self.statusBar().showMessage("Test start cleared", 3000)

    def test_start_from_center(self):
        p = self.view.world_point(self.view.width() / 2, self.view.height() / 2)
        if p is None:
            self.set_test_start(self.view.target.tolist())
        else:
            self.set_test_start(p)

    def save(self):
        core.save_project(self.project, self.project_path)
        self.undo.setClean()
        self._update_title()
        self.log(f"project saved to {self.project_path} (previous version backed up in Data/Backups)")
        self.statusBar().showMessage("Saved", 3000)

    # -- projects ---------------------------------------------------------------------------------
    def _maybe_save(self):
        """Ask to save unsaved changes before switching project. False = the user cancelled."""
        if self.undo.isClean():
            return True
        r = QMessageBox.question(self, APP_NAME, f"Save changes to {core.project_name(self.project_path)}?",
                                 QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                 QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Cancel:
            return False
        if r == QMessageBox.StandardButton.Save:
            self.save()
        return True

    def switch_project(self, path, project=None):
        """Make `path` the current project (loading it unless `project` is given) and reload the view."""
        self.project_path = os.path.abspath(path)
        self.project = project if project is not None else core.load_project(self.project_path)
        if not os.path.exists(self.project_path):
            core.save_project(self.project, self.project_path)
        core.remember_project(self.project_path)
        self.undo.clear()
        self.test_start = None
        self.set_titans(self.project.get("titans", []), refresh=False)
        self.apply_custom_level(reopen=False)
        if self.level and self.level not in self.gd.levels():
            self.level = None                          # a custom level of the previous project
            self.level_box.setCurrentText("L1_E1")
            self.open_level("L1_E1")
        elif self.level:
            self.open_level(self.level)
        self.titanpanel.cur = None
        self.titanpanel.refresh()
        self.fill_assets()
        self.undo.setClean()
        self._update_title()
        self.log(f"project: {self.project_path}")

    def _project_dialog_dir(self):
        os.makedirs(core.PROJECTS, exist_ok=True)
        return core.PROJECTS

    def new_project(self, path=None):
        """File > New Project…: a save dialog picks the folder and the name of the new (empty) project."""
        if not isinstance(path, str):                  # QAction.triggered passes a bool
            path = None
        if not self._maybe_save():
            return
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "New project – choose where to save it and its name",
                os.path.join(self._project_dialog_dir(), "New Project" + core.PROJECT_EXT),
                f"Projects (*{core.PROJECT_EXT})")
            if not path:
                return
        folder, name = os.path.split(path)
        if name.lower().endswith(core.PROJECT_EXT):
            name = name[:-len(core.PROJECT_EXT)]
        name = "".join(c for c in name.strip() if c not in BAD_CHARS).strip()
        if not name:
            QMessageBox.warning(self, APP_NAME, "Please give the project a name.")
            return
        path = os.path.abspath(os.path.join(folder or self._project_dialog_dir(), name + core.PROJECT_EXT))
        # the save dialog already asked before replacing an existing file; its old content goes to Data/Backups
        os.makedirs(os.path.dirname(path), exist_ok=True)
        core.save_project(core.new_project(), path)
        self.switch_project(path, core.new_project())

    def open_project(self, path=None):
        if not self._maybe_save():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open project", self._project_dialog_dir(),
                                                  f"Projects (*{core.PROJECT_EXT} *.json)")
        if not path:
            return
        if not os.path.exists(path):
            QMessageBox.warning(self, APP_NAME, f"Project not found:\n{path}")
            return
        self.switch_project(path)

    def save_as(self, path=None):
        if not isinstance(path, str):                  # QAction.triggered passes a bool
            path = None
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "Save project as", os.path.join(self._project_dialog_dir(),
                                                      core.project_name(self.project_path) + " copy" + core.PROJECT_EXT),
                f"Projects (*{core.PROJECT_EXT})")
        if not path:
            return
        if not path.lower().endswith(core.PROJECT_EXT):
            path += core.PROJECT_EXT
        self.project_path = os.path.abspath(path)
        core.remember_project(self.project_path)
        self.save()

    def _fill_recent(self):
        self.recent_menu.clear()
        recent = [p for p in core.get_config().get("recent_projects", []) if os.path.exists(p)]
        for p in recent:
            a = self.recent_menu.addAction(core.project_name(p) +
                                           ("   (open)" if os.path.abspath(p) == self.project_path else ""))
            a.setToolTip(p)
            a.triggered.connect(lambda _=False, p=p: self.open_project(p))
        if not recent:
            self.recent_menu.addAction("(none)").setEnabled(False)

    def _run_export(self, test=None, test_level=None):
        self.save()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._game_dir = core.export(self.gd, self.project, test, log=self.log, test_level=test_level)
            return True
        except Exception as e:
            self.log("export failed: " + "".join(traceback.format_exception_only(e)).strip())
            QMessageBox.critical(self, APP_NAME, f"Export failed:\n{e}")
            return False
        finally:
            QApplication.restoreOverrideCursor()

    def export(self):
        if self._run_export():
            self.statusBar().showMessage("Exported", 4000)

    def _view_menu(self, pos, global_pos):
        if not self.level:
            return
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        here = m.addAction("▶ Play test here")
        mark = m.addAction("Set test start here")
        spawn = None
        if self._custom_spec() is not None:
            spawn = m.addAction("Set custom level start here")
            spawn.setToolTip("Where Crash starts when the custom level is played")
        if pos is None:                                # clicked the sky / empty space: nothing to stand on
            for a in (here, mark, spawn):
                if a is None:
                    continue
                a.setEnabled(False)
                a.setToolTip("Right-click on the level's ground")
            m.setToolTipsVisible(True)
        chosen = m.exec(global_pos)
        if chosen is here:
            p = [round(v, 4) for v in pos]
            p[1] += 1.0                                # stand on the surface, not inside it
            self.play({"level": self.level, "position": p})
        elif chosen is mark:
            self.set_test_start(pos)
        elif spawn is not None and chosen is spawn:
            spec = self._custom_spec()
            _p, yaw = core.custom_start(self.project, spec)
            spec["spawn"] = [round(pos[0], 4), round(pos[1] + 1.0, 4), round(pos[2], 4)]
            spec["spawn_yaw"] = yaw                       # keeps the way Crash faces
            self.project.get("levels", {}).get(self.level, {}).get("transforms", {}).pop(core.start_key(self.level), None)
            self.save()
            self.apply_custom_level()
            self.log(f"{spec['name']}: Crash now starts at {spec['spawn']}")

    # -- custom levels (imported models played as new levels) ---------------------------------------------
    def _custom_spec(self, level=None):
        level = level or self.level
        return next((c for c in core.custom_levels(self.project) if c["level"] == level), None)

    def custom_level_dialog(self, new=False):
        spec = None if new else self._custom_spec()
        if not new and spec is None:
            QMessageBox.information(self, APP_NAME, "Open a custom level first (or make one with Level > New "
                                    "Custom Level…).")
            return
        d = CustomLevelDialog(self, spec)
        if not d.exec():
            return
        if d.result_spec and not d.removed and not self._custom_level_builds(d.result_spec):
            return                                     # a model that can't be built is never added or saved
        before = copy.deepcopy(self.project)
        levels = core.custom_levels(self.project)
        if d.removed:
            levels.remove(spec)
            self.project.get("levels", {}).pop(spec["level"], None)
            if not levels:
                self.project.pop("custom_levels", None)
            target = "L1_E1"
        elif d.result_spec:
            res = d.result_spec
            if spec is None:
                taken = [c["level"] for c in levels] + self.gd.levels()
                res["level"] = customlevel.level_id(res["name"], taken)
                self.project.setdefault("custom_levels", []).append(res)
            else:
                res["level"] = spec["level"]
                levels[levels.index(spec)] = res
            target = res["level"]
        else:
            return
        if self.apply_custom_level(reopen=False) is None:
            self.project.clear()                       # put the project back as it was; nothing is saved
            self.project.update(before)
            self.apply_custom_level(reopen=False)
            return
        self.save()
        self.level_box.setCurrentText(target)
        self.open_level(target)
        if not d.removed:
            self.log(f"custom level '{d.result_spec['name']}' ({target}) from {d.result_spec['model']}: F5 plays it "
                     "(right-click the floor to move Crash's start)")

    def _custom_level_builds(self, spec):
        """Build the level's room from its model before it goes into the project. Shows why when it can't."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            core.custom_level_room(spec)
            return True
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self.log("custom level not made: " + "".join(traceback.format_exception_only(e)).strip())
            QMessageBox.critical(self, APP_NAME, f"'{spec.get('name')}' could not be made into a level, so it was "
                                 f"not added:\n{e}")
            return False
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()

    def apply_custom_level(self, reopen=True):
        """Show the project's custom levels in the editor (they join the level list). Returns the changed paths,
        or None when a model could not be built."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            changed = core.apply_custom_level_view(self.gd, self.project)
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self.log("custom level failed: " + "".join(traceback.format_exception_only(e)).strip())
            QMessageBox.critical(self, APP_NAME, f"A custom level could not be built:\n{e}")
            self.gd.set_virtual({})
            changed = None
        QApplication.restoreOverrideCursor()
        r = getattr(self.view, "r", None)
        if r is not None and changed:                  # drop what the viewport cached from the changed files
            for k in list(r.models):
                if core._vkey(k) in changed:
                    del r.models[k]
            for k in list(r.textures):
                if core._vkey(k[1]) in changed:
                    del r.textures[k]
        cur = self.level_box.currentText()
        self.level_box.blockSignals(True)
        self.level_box.clear()
        self.level_box.addItems(self.gd.levels())
        for c in core.custom_levels(self.project):
            i = self.level_box.findText(c["level"])
            if i >= 0:
                self.level_box.setItemData(i, f"Custom level: {c['name']}", Qt.ItemDataRole.ToolTipRole)
        if cur and self.level_box.findText(cur) >= 0:
            self.level_box.setCurrentText(cur)
        self.level_box.blockSignals(False)
        if reopen and self._custom_spec() is not None:
            self.open_level(self.level)
        return changed

    def launch_game(self):
        """Ctrl+F5: the game with the project's edits, started normally (title screen, menus, episode select)."""
        self.play(normal=True)

    def play(self, test=None, normal=False):
        """F5 (Test Level) starts the game in this level, at the test marker if set in it; the right-click
        'Play test here' passes a one-off start position instead, which leaves the marker and the level's real
        spawn point untouched. normal (Launch Game): the same build, but the game starts at its title screen."""
        if normal:
            test = None
        elif not isinstance(test, dict):               # QAction.triggered passes a bool
            test = self.test_start if self.test_start and self.test_start["level"] == self.level else None
        if not self._run_export(test, None if normal else self.level):
            return
        try:
            pid, args = core.launch(None if normal else self.level,
                                    test["position"] if test else None, self.gd,
                                    game_dir=self._game_dir, log=self.log)
            self.log(f"launched (pid {pid}): {' '.join(args)}")
            if normal:
                self.log("Definitive Edition: started normally (title screen) with your edits"
                         + (" - custom levels aren't in the episode select: use Test Level for them"
                            if core.custom_levels(self.project) else ""))
            else:
                self.log(f"Definitive Edition: straight into {self.level}"
                         + (f", Crash starts at {test['position']}" if test else ""))
            if test:
                self.log(f"{self.level} will start at {test['position']} when the level is loaded.")
        except Exception as e:
            QMessageBox.critical(self, APP_NAME, f"Launch failed:\n{e}")

    def _set_cfg(self, key, value):
        cfg = core.get_config()
        cfg[key] = value
        core.save_config(cfg)

    def _toggle_save100(self, on):
        cfg = core.get_config()
        if on:
            try:
                core.save100_root(cfg)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, APP_NAME, f"Can't use the 100% save:\n{e}\n\nUse Debug > Choose 100% save "
                                    "file… to pick the save package (e.g. 'CrashOTT GameSlot 1').")
                self.act_save100.setChecked(False)
                return
        self._set_cfg("use_save100", bool(on))
        self.log("tests now use the 100% save" if on else "tests now use the normal test save")

    def _bundled_save100(self):
        import shutil
        shutil.rmtree(os.path.join(core.SAVE_CACHE, "saves_100"), ignore_errors=True)   # our copies only
        shutil.rmtree(os.path.join(core.DE_USERDATA + "_100", "content"), ignore_errors=True)
        cfg = core.get_config()
        cfg["save100_custom"] = False
        core.save_config(cfg)
        self.act_save100.setChecked(True)
        self.log("100% save: the editor's own (Data/Saves/100percent)")

    def _choose_save100(self):
        path, _ = QFileDialog.getOpenFileName(self, "100% save package (Xbox 360 save file)",
                                              os.path.dirname(core.get_config().get("save100_package") or ""))
        if not path:
            return
        import shutil
        root = os.path.join(core.SAVE_CACHE, "saves_100")
        shutil.rmtree(root, ignore_errors=True)        # our unpacked copies only; the package is never touched
        shutil.rmtree(os.path.join(core.DE_USERDATA + "_100", "content"), ignore_errors=True)
        cfg = core.get_config()
        cfg["save100_package"] = path
        cfg["save100_custom"] = True                   # instead of the editor's bundled 100% save
        try:
            core.save100_root(cfg)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"Not a usable save package:\n{e}")
            return
        core.save_config(cfg)
        self.act_save100.setChecked(True)
        self.log(f"100% save: {path}")

    def definitive_settings(self):
        d = DefinitiveEditionDialog(self)
        if d.exec():
            d.save()
            self.log("Definitive Edition settings saved")

    def closeEvent(self, e):
        if not self.undo.isClean():
            r = QMessageBox.question(self, APP_NAME, f"Save changes to {core.project_name(self.project_path)}?",
                                     QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                     QMessageBox.StandardButton.Cancel)
            if r == QMessageBox.StandardButton.Cancel:
                e.ignore()
                return
            if r == QMessageBox.StandardButton.Save:
                self.save()
        e.accept()


def dark_palette(app):
    app.setStyle(QStyleFactory.create("Fusion"))
    from PySide6.QtGui import QPalette
    p = QPalette()
    c = {QPalette.ColorRole.Window: "#1d2027", QPalette.ColorRole.WindowText: "#d9dde6", QPalette.ColorRole.Base: "#15171c",
         QPalette.ColorRole.AlternateBase: "#242833", QPalette.ColorRole.Text: "#d9dde6", QPalette.ColorRole.Button: "#2a2f3a",
         QPalette.ColorRole.ButtonText: "#d9dde6", QPalette.ColorRole.Highlight: "#2f6bb0",
         QPalette.ColorRole.HighlightedText: "#ffffff", QPalette.ColorRole.ToolTipBase: "#242833",
         QPalette.ColorRole.ToolTipText: "#d9dde6", QPalette.ColorRole.PlaceholderText: "#7a8292"}
    for role, col in c.items():
        p.setColor(role, QColor(col))
    app.setPalette(p)
    app.setStyleSheet("QGroupBox{border:1px solid #313644;border-radius:4px;margin-top:14px;padding-top:6px;}"
                      "QGroupBox::title{subcontrol-origin:margin;left:8px;color:#4aa3ff;}"
                      "QDockWidget::title{background:#272d39;padding:7px 10px;color:#e4e9f2;}"
                      "QMainWindow::separator{background:#12151b;width:5px;height:5px;}"
                      "QMainWindow::separator:hover{background:#4984bd;}"
                      "QMenuBar{background:#191d25;padding:2px;}"
                      "QMenuBar::item{padding:5px 10px;}"
                      "QMenuBar::item:selected,QMenu::item:selected{background:#325678;}"
                      "QMenu{background:#232935;border:1px solid #414a59;padding:5px;}"
                      "QMenu::item{padding:6px 26px;}"
                      "QMenu::separator{height:1px;background:#414a59;margin:5px 8px;}"
                      "QToolBar{border:0;background:#222834;spacing:4px;padding:5px;}"
                      "QToolBar::separator{width:1px;background:#414958;margin:5px 6px;}"
                      "QToolBar QToolButton{padding:6px 8px;border:1px solid transparent;border-radius:4px;}"
                      "QToolBar QToolButton:hover{background:#353f50;}"
                      "QToolBar QToolButton:checked{background:#2a4564;border-color:#4874a0;color:white;}"
                      "QToolBar#panels{background:#171b23;padding:4px;spacing:4px;}"
                      "QToolBar#panels QToolButton{padding:7px 4px;color:#b9c3d4;border-left:3px solid transparent;}"
                      "QToolBar#panels QToolButton:checked{color:#fff;border-left:3px solid #65b6ff;}"
                      "QToolButton#run{background:#984817;color:white;font-weight:bold;padding:6px 12px;}"
                      "QToolButton#run:hover{background:#bb5d21;}"
                      "QTreeWidget::item{padding:3px 0;}"
                      "QPushButton:disabled{color:#838c9c;}"
                      "QDockWidget QLineEdit{padding:3px;}"
                      "QTabBar::tab{background:#222834;padding:6px 14px;}"
                      "QTabBar::tab:selected{background:#30445e;color:#fff;}")


def main():
    from .updates import VERSION, check_on_start
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    dark_palette(app)
    w = MainWindow(core.last_project_path())
    w.show()
    check_on_start(w, "Level Editor")
    sys.exit(app.exec())
