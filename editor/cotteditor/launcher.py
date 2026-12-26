"""Crash of the Titans Mod Launcher for Definitive Edition."""
import os
import shutil
import subprocess
import sys
import threading
import traceback

from PySide6.QtCore import Qt, Signal, QObject, QSize
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QListWidget, QListWidgetItem,
    QLineEdit, QFileDialog, QMessageBox, QComboBox, QStackedWidget, QPlainTextEdit, QFormLayout, QGroupBox,
    QAbstractItemView, QSplitter)

from . import core, modcheck
from .app import dark_palette

APP = "Crash of the Titans Mod Launcher"
DATA = os.path.join(core.ROOT, "ModLauncherData")
SETTINGS = os.path.join(DATA, "settings.json")
MODS = os.path.join(DATA, "mods")
REQUIRED = ("default.xex", "default.rcf")
DE_MODS = os.path.join(DATA, "de_mods")        # --mods folder for Definitive Edition sessions
DE_GAME = os.path.join(DATA, "de_game")        # --game folder when a mod has a custom level (new archive files)
MAX_REASONS = 4                                # shown in red; the log has them all
MOD_ROOMS = os.path.join(DATA, "mod_rooms")    # custom levels' rooms unpacked from the mods


def de_game(settings):
    """The Definitive Edition's own copy of the game (the game folder next to its exe), or None."""
    exe = settings.get("runtime_exe") or ""
    if not os.path.isfile(exe) or os.path.basename(exe).lower() not in {n.lower() for n in core.DE_EXECUTABLES}:
        return None
    g = os.path.join(os.path.dirname(exe), "game")
    return g if all(os.path.isfile(os.path.join(g, f)) for f in REQUIRED) else None

def ready(settings):
    return bool(de_game(settings))


def load_settings():
    s = core.load_json(SETTINGS, {})
    s.setdefault("mods", [])          # [{"file": name in mods/, "enabled": bool}]
    s.pop("source", None)
    s["runtime"] = "definitive"
    if not ready(s):
        s["runtime_exe"] = core.de_exe(core.get_config()["de_dir"]) or ""
    return s


def save_settings(s):
    core.save_json(SETTINGS, s, backup=False)


class Worker(QObject):
    progress = Signal(str)
    done = Signal(bool, str)

    def run(self, fn):
        def go():
            try:
                fn(self.progress.emit)
                self.done.emit(True, "")
            except Exception as e:
                traceback.print_exc()
                self.done.emit(False, f"{type(e).__name__}: {e}")
        threading.Thread(target=go, daemon=True).start()


# ------------------------------------------------------------------------------------------------- setup


class SetupPage(QWidget):
    finished = Signal()

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 30, 40, 30)
        t = QLabel(f"<h2>{APP}</h2>Choose your Definitive Edition installation.")
        t.setWordWrap(True)
        lay.addWidget(t)
        g2 = QGroupBox("Definitive Edition")
        f2 = QFormLayout(g2)
        n2 = QLabel("Select CrashOTTDE.exe or CrashRecomp.exe next to the game folder. "
                    "Mods are built separately from your installed game files.")
        n2.setWordWrap(True)
        n2.setStyleSheet("color:#8a92a3")
        f2.addRow(n2)
        self.exe = QLineEdit(settings.get("runtime_exe", ""))
        r2 = QHBoxLayout()
        r2.addWidget(self.exe)
        b_exe = QPushButton("Browse…")
        b_exe.clicked.connect(lambda: self._pick_file(self.exe, "Definitive Edition (CrashOTTDE.exe CrashRecomp.exe)"))
        r2.addWidget(b_exe)
        f2.addRow("Executable", r2)
        lay.addWidget(g2)
        lay.addStretch(1)
        self.go = QPushButton("Continue")
        self.go.setMinimumHeight(36)
        self.go.clicked.connect(self._continue)
        lay.addWidget(self.go, alignment=Qt.AlignmentFlag.AlignRight)

    def _pick_file(self, edit, filt):
        p, _ = QFileDialog.getOpenFileName(self, "Select", edit.text(), filt)
        if p:
            edit.setText(os.path.normpath(p))

    def _continue(self):
        exe = os.path.normpath(self.exe.text().strip())
        if not ready({"runtime_exe": exe}):
            QMessageBox.warning(self, APP, "Select CrashOTTDE.exe or CrashRecomp.exe next to a game folder "
                                "containing default.xex and default.rcf.")
            return
        self.s.update(runtime="definitive", runtime_exe=exe)
        save_settings(self.s)
        self.finished.emit()


# ------------------------------------------------------------------------------------------------- mods


class ModsPage(QWidget):
    want_setup = Signal()

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        self.proc = None
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel(f"<h2 style='margin:0'>{APP}</h2>"))
        top.addStretch(1)
        b_set = QPushButton("Settings…")
        b_set.clicked.connect(self.want_setup.emit)
        top.addWidget(b_set)
        lay.addLayout(top)
        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel("Mods (tick to enable · drag to change load order · later mods win conflicts)"))
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.itemChanged.connect(lambda *_: self._sync())
        self.list.model().rowsMoved.connect(lambda *_: self._sync())
        self.list.currentItemChanged.connect(lambda *_: self._details())
        ll.addWidget(self.list)
        row = QHBoxLayout()
        for text, fn in (("Add mod (.cott)…", self.add), ("Remove", self.remove), ("▲", lambda: self.move(-1)),
                         ("▼", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        ll.addLayout(row)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.meta = QLabel()
        self.meta.setStyleSheet("color:#8a92a3")
        self.desc = QPlainTextEdit(readOnly=True)
        rl.addWidget(self.title)
        rl.addWidget(self.meta)
        rl.addWidget(self.desc, 1)
        split.addWidget(right)
        split.setSizes([460, 420])
        lay.addWidget(split, 1)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setFont(QFont("Consolas", 9))
        self.log.setMaximumHeight(130)
        lay.addWidget(self.log)
        self.problem = QLabel()                 # why the game can't be started with these mods
        self.problem.setTextFormat(Qt.TextFormat.PlainText)
        self.problem.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet("color:#ff5555;font-weight:bold")
        self.problem.hide()
        lay.addWidget(self.problem)
        bottom = QHBoxLayout()
        self.info = QLabel()
        self.info.setStyleSheet("color:#8a92a3")
        bottom.addWidget(self.info, 1)
        bottom.addWidget(QLabel("Start in:"))
        self.start = QComboBox()
        self.start.setToolTip("Mods can add custom levels; the game can start straight in one of them")
        self.start.setMinimumWidth(180)
        bottom.addWidget(self.start)
        self.play = QPushButton("▶  Launch Game")
        self.play.setMinimumSize(QSize(200, 44))
        self.play.setStyleSheet("QPushButton{background:#7a3d10;font-weight:bold;font-size:15px;}")
        self.play.clicked.connect(self.launch)
        bottom.addWidget(self.play)
        lay.addLayout(bottom)
        self.refresh()

    # -- list ----------------------------------------------------------------------------------
    def refresh(self):
        self.list.blockSignals(True)
        self.list.clear()
        keep = []
        for m in self.s["mods"]:
            path = os.path.join(MODS, m["file"])
            try:
                info, _ = core.read_mod(path, rooms_dir=MOD_ROOMS)
            except Exception as e:
                self.say(f"skipping {m['file']}: {e}")
                continue
            it = QListWidgetItem(f"{info['name']}   v{info.get('version', '1.0')}   — {info.get('author') or 'unknown'}")
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsDragEnabled)
            it.setCheckState(Qt.CheckState.Checked if m.get("enabled", True) else Qt.CheckState.Unchecked)
            it.setData(Qt.ItemDataRole.UserRole, m["file"])
            self.list.addItem(it)
            keep.append(m)
        self.s["mods"] = keep
        self.list.blockSignals(False)
        if self.list.count():
            self.list.setCurrentRow(0)
        self._details()
        self._update_info()

    def _sync(self):
        mods = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            mods.append({"file": it.data(Qt.ItemDataRole.UserRole), "enabled": it.checkState() == Qt.CheckState.Checked})
        self.s["mods"] = mods
        save_settings(self.s)
        self._update_info()

    def _fill_start(self):
        """Start in: the normal game, or one of the enabled mods' custom levels."""
        keep = self.start.currentData()
        self.start.blockSignals(True)
        self.start.clear()
        self.start.addItem("Normal game", None)
        for m in self.s["mods"]:
            if not m.get("enabled", True):
                continue
            try:
                info, edits = core.read_mod(os.path.join(MODS, m["file"]), rooms_dir=MOD_ROOMS)
            except Exception:  # noqa: BLE001
                continue
            for c in edits.get("custom_levels", []):
                self.start.addItem(f"{c['name']}  ({info['name']})", c["level"])
        i = self.start.findData(keep)
        self.start.setCurrentIndex(i if i >= 0 else 0)
        self.start.blockSignals(False)

    def show_problem(self, reasons):
        """The reasons in red, [] = none. The log gets all of them."""
        for r in reasons:
            self.say("can't launch: " + r)
        shown = [f"•  {r}" for r in reasons[:MAX_REASONS]]
        if len(reasons) > MAX_REASONS:
            shown.append(f"…and {len(reasons) - MAX_REASONS} more, see the log above.")
        self.problem.setText("\n".join(["The game can't be launched:"] + shown) if reasons else "")
        self.problem.setVisible(bool(reasons))

    def _update_info(self):
        self.show_problem([])                   # other mods or another order: checked again at the next launch
        n = sum(1 for m in self.s["mods"] if m.get("enabled", True))
        self.info.setText(f"{n} of {len(self.s['mods'])} mod(s) enabled · Definitive Edition · {de_game(self.s) or 'Setup required'}")
        self._fill_start()

    def _details(self):
        it = self.list.currentItem()
        if it is None:
            self.title.setText("<i>No mods yet — click “Add mod (.cott)…”.</i>")
            self.meta.setText("")
            self.desc.setPlainText("")
            return
        info, edits = core.read_mod(os.path.join(MODS, it.data(Qt.ItemDataRole.UserRole)))
        self.title.setText(f"<h3 style='margin:0'>{info['name']}</h3>")
        self.meta.setText(f"by {info.get('author') or 'unknown'} · version {info.get('version', '1.0')} · "
                          f"created {info.get('created', '?')} · levels: {', '.join(sorted(edits.get('levels', {})))}")
        self.desc.setPlainText(info.get("description") or "(no description)")

    def add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add mods", os.path.join(core.ROOT, "Mods"),
                                                "Crash of the Titans mods (*.cott)")
        os.makedirs(MODS, exist_ok=True)
        for p in paths:
            try:
                info, _ = core.read_mod(p)
            except Exception as e:
                QMessageBox.warning(self, APP, f"{os.path.basename(p)} is not a valid mod:\n{e}")
                continue
            name = os.path.basename(p)
            dst = os.path.join(MODS, name)
            if os.path.abspath(p) != os.path.abspath(dst):
                shutil.copy2(p, dst)
            self.s["mods"] = [m for m in self.s["mods"] if m["file"] != name] + [{"file": name, "enabled": True}]
            self.say(f"added {info['name']}")
        save_settings(self.s)
        self.refresh()

    def remove(self):
        it = self.list.currentItem()
        if it is None:
            return
        name = it.data(Qt.ItemDataRole.UserRole)
        self.s["mods"] = [m for m in self.s["mods"] if m["file"] != name]
        save_settings(self.s)
        self.refresh()

    def move(self, d):
        r = self.list.currentRow()
        if r < 0 or not 0 <= r + d < self.list.count():
            return
        mods = self.s["mods"]
        mods[r], mods[r + d] = mods[r + d], mods[r]
        save_settings(self.s)
        self.refresh()
        self.list.setCurrentRow(r + d)

    def say(self, msg):
        self.log.appendPlainText(msg)

    # -- launch ---------------------------------------------------------------------------------
    def launch(self):
        if self.proc is not None and self.proc.poll() is None:
            QMessageBox.information(self, APP, "The game is already running.")
            return
        enabled = [m["file"] for m in self.s["mods"] if m.get("enabled", True)]
        self.play.setEnabled(False)
        self.show_problem([])
        self.reasons = []
        self.w = Worker()
        self.w.progress.connect(self.say)
        self.w.done.connect(self._built)
        self.w.run(lambda log: self._build(enabled, log))

    def _build(self, enabled, log):
        """Check the mods and build the game with them. Raises when the game couldn't load it; self.reasons then says
        why, for the player."""
        self.reasons = []
        try:
            self._check_and_build(enabled, log)
        except modcheck.CantLoad as e:
            self.reasons = e.reasons
            raise
        except Exception as e:                  # the build itself failed
            self.reasons = [str(e) if isinstance(e, (ValueError, RuntimeError, FileNotFoundError)) and str(e)
                            else f"{type(e).__name__}: {e}"]
            raise

    def _check_and_build(self, enabled, log):
        projects, infos, bad = [], [], []
        self.game_dir = None
        for f in enabled:
            try:
                info, edits = core.read_mod(os.path.join(MODS, f), rooms_dir=MOD_ROOMS)
            except Exception as e:  # noqa: BLE001 - any broken file
                bad.append(f"{f} can't be read: {e}")
                continue
            projects.append(edits)
            infos.append(info)
        if bad:
            raise modcheck.CantLoad(bad)
        names = modcheck.labels(infos, enabled)
        de = de_game(self.s)
        if not de:
            raise FileNotFoundError("Select a valid Definitive Edition installation in Setup.")
        gd = core.GameData(de)
        reasons = modcheck.problems(projects, names, gd.spawnable_templates())
        if reasons:
            raise modcheck.CantLoad(reasons)
        for c in _conflicts(projects, names):
            log("note: " + c)
        merged = core.merge_projects(projects)
        log(f"building game with {len(enabled)} mod(s): {', '.join(names) or 'none (original game)'}")
        failed = []

        def watch(line):
            log(line)
            if any(x in line for x in modcheck.BUILD_FAILURES):
                failed.append(line.removeprefix("warning: "))
        self.game_dir = core.build_de(gd, merged, DE_MODS, "CotT Mod Launcher", DE_GAME, watch,
                                      de_dir=os.path.dirname(de))
        if failed:
            raise modcheck.CantLoad(failed)

    def _built(self, ok, err):
        self.play.setEnabled(True)
        if not ok:
            self.show_problem(self.reasons or [err])
            return
        try:
            exe = self.s["runtime_exe"]
            if not ready(self.s):
                raise FileNotFoundError("Select a valid Definitive Edition installation in Setup.")
            # the player's own saves and settings (userdata next to the exe), our mods folder
            args = [exe, "--mods", DE_MODS]
            de_dir = os.path.dirname(exe)
            if core.LAST_RUNTIME and os.path.isfile(core.LAST_RUNTIME):
                # the editor's runtime (the custom levels' chapter select): the player's own userdata, data,
                # languages and game files, as the installed exe finds them next to itself
                from cotlib import derun
                args = [core.LAST_RUNTIME, "--mods", DE_MODS, "--userdata", os.path.join(de_dir, "userdata")]
                args += derun.run_args(de_dir)
                if not getattr(self, "game_dir", None):
                    args += ["--game", os.path.join(de_dir, "game")]
                exe = core.LAST_RUNTIME
            if getattr(self, "game_dir", None):
                args += ["--game", self.game_dir]    # mods with custom levels: our rebuilt archive
            level = self.start.currentData()
            if level and getattr(self, "game_dir", None):
                # custom levels aren't in the episode select: the game starts straight in the chosen one
                args += ["--skip-intros", "--boot", f"level:{level}"]
                self.say(f"starting in the custom level {self.start.currentText()}")
            self.proc = subprocess.Popen(args, cwd=os.path.dirname(exe), stdin=subprocess.DEVNULL)
            self.say(f"game started (pid {self.proc.pid})")
        except Exception as e:
            self.show_problem([f"The Definitive Edition didn't start: {e}"])


def _conflicts(projects, names):
    """Human-readable notes where two enabled mods change the same object: that loads, one of them wins."""
    seen, out = {}, []
    placed = {}
    for pr, name in zip(projects, names):
        for lvl, L in pr.get("levels", {}).items():
            for a in L.get("added", []):
                first, have = placed.setdefault((lvl, a["uid"]), (name, a))
                if first != name and have != a:
                    out.append(f"{name} and {first} both have {a.get('name', a['type'])} in {lvl}; {first}'s is used")
    for pr, name in zip(projects, names):
        for lvl, L in pr.get("levels", {}).items():
            for kind in ("transforms", "replace"):
                for key in L.get(kind, {}):
                    k = (lvl, kind, key)
                    if k in seen and seen[k] != name:
                        out.append(f"{name} and {seen[k]} both change {key.split('|')[-1]} in {lvl}; {name} wins")
                    seen[k] = name
    return out


class Launcher(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP)
        self.resize(940, 640)
        self.s = load_settings()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)
        self.setup = SetupPage(self.s)
        self.mods = ModsPage(self.s)
        self.stack.addWidget(self.setup)
        self.stack.addWidget(self.mods)
        self.setup.finished.connect(lambda: (self.mods.refresh(), self.stack.setCurrentWidget(self.mods)))
        self.mods.want_setup.connect(lambda: self.stack.setCurrentWidget(self.setup))
        self.stack.setCurrentWidget(self.mods if ready(self.s) else self.setup)


def main():
    from .updates import VERSION, check_on_start
    os.makedirs(DATA, exist_ok=True)
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setApplicationVersion(VERSION)
    dark_palette(app)
    w = Launcher()
    w.show()
    check_on_start(w, "Mod Loader")
    sys.exit(app.exec())
