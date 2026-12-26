"""Cutscenes panel: custom cutscenes of the open level (cotlib/cutscenes.py).

A cutscene is a chain of camera points ("shots"). Each shot is an object in the 3D view (category Cutscenes): move
it with W, turn it with E (pitch / yaw), and the view draws the route and the way each shot looks. Each shot has a
travel time (how long the camera takes to fly there) and a list of events that run, in order, once the camera is
there and keep running while the camera flies on. The camera passes through the shots in one smooth flight;
it only stays at a shot that has a Stay time.
"""
import json
import math
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from cotlib import cutscenes as cutmod
from cotlib import objectives as objmod
from cotlib import steer as steermod

from . import editops

EVENT_TYPES = [("trigger", "Trigger event (start a battle / objective)"), ("wait", "Wait"),
               ("disable_battle", "Force disable battle (remove its enemies)"), ("end_level", "End level"),
               ("steer", "Steer titan (walk a battle's titan, attack)"), ("sfx", "Play SFX (a sound of the game)")]
COMING = [("vfx", "Spawn VFX")]
START_TYPES = [("action", "Only when an objective's 'Play cutscene' action plays it"),
               ("level", "When the level starts"), ("objective", "After an objective completes"),
               ("volume", "When the player enters a trigger volume")]
NOTE = "color:#8a92a3"


def describe(ev):
    t = ev.get("type")
    if t == "wait":
        return f"Wait {float(ev.get('seconds', 1)):g}s"
    if t == "trigger":
        return f"Trigger {ev.get('objective') or '?'}"
    if t == "disable_battle":
        return f"Disable battle {ev.get('objective') or '?'} (remove its enemies)"
    if t == "end_level":
        return "End level"
    if t == "sfx":
        vol = float(ev.get("volume", 1.0))
        return f"Play sound {ev.get('group') or '?'} / {ev.get('entry') or '?'}" + (f" ({vol:.0%})" if vol < 1 else "")
    if t == "steer":
        pts = ev.get("points") or []
        atk = sum(1 for sp in pts if sp.get("attack"))
        return (f"Steer {ev.get('actor') or '?'} ({(ev.get('species') or '?').split(':')[-1]}) through {len(pts)} "
                f"point(s), {atk} attack(s)")
    return t


def steer_point_text(j, sp, species):
    atk = dict(steermod.ATTACKS).get(sp.get("attack") or "", "?")
    text = f"Point {j + 1}   " + ("walk" if not sp.get("attack") else atk.lower())
    if steermod.aimed(sp, species):
        text += "  -> shoots at its target"
    if sp.get("attack") and not steermod.attack_ok(species, sp["attack"]):
        text += "  (not possible for this titan: it just walks there)"
    return text


def titan_choices(win):
    """[(label, objective name, spawn index, species, actor name)] of every enemy the level's battles spawn."""
    custom = {t["name"]: t.get("source") for t in (getattr(win, "project", None) or {}).get("titans", [])}
    out = []
    for o in win.ledits().get("objectives", []):
        for k, a in enumerate(objmod.spawns(o)):
            sp = a.get("species") or "?"
            out.append((f"{o['name']} · enemy {k + 1}: {sp.split(':')[-1]}"
                        + (f" ({a['actor_name']})" if a.get("actor_name") else ""),
                        o["name"], k, custom.get(sp) or sp, a.get("actor_name") or ""))
    return out


def ensure_actor_name(L, objective, k):
    """The steered enemy needs an actor name (the sequencer moves actors by name): give it one if it has none."""
    o = next((x for x in L.get("objectives", []) if x["name"] == objective), None)
    sps = objmod.spawns(o) if o else []
    if not (0 <= k < len(sps)):
        return None
    if not sps[k].get("actor_name"):
        sps[k]["actor_name"] = "".join(ch for ch in f"{objective}_T{k + 1}" if ch.isalnum() or ch == "_")
    return sps[k]["actor_name"]


def view_rotation(view):
    """[pitch, yaw, 0] of the editor's view (where it looks)."""
    return cutmod.rotation_of([float(v) for v in view.forward()])


class EventDialog(QDialog):
    def __init__(self, panel, ev):
        super().__init__(panel)
        self.setWindowTitle(dict(EVENT_TYPES).get(ev["type"], ev["type"]))
        self.ev = dict(ev)
        f = QFormLayout(self)
        self.w = {}
        t = ev["type"]
        objectives = [o["name"] for o in panel.win.ledits().get("objectives", [])]
        if t in ("trigger", "disable_battle"):
            c = QComboBox()
            c.addItems(objectives)
            c.setCurrentText(ev.get("objective") or (objectives[0] if objectives else ""))
            self.w["objective"] = c
            f.addRow("Battle / objective", c)
            text = ("Starts it now. Its start is set to 'When a cutscene triggers it'." if t == "trigger" else
                    "Stops its waves and removes every enemy it spawned.")
            n = QLabel(text)
            n.setWordWrap(True)
            n.setStyleSheet(NOTE)
            f.addRow(n)
            if not objectives:
                f.addRow(QLabel("This level has no battles / objectives yet (Objectives / Battles panel)."))
        elif t == "wait":
            sb = QDoubleSpinBox()
            sb.setRange(0.1, 600)
            sb.setDecimals(2)
            sb.setValue(float(ev.get("seconds", 2)))
            self.w["seconds"] = sb
            f.addRow("Seconds", sb)
        elif t == "end_level":
            n = QLabel("Plays the level's end music and shows the results screen (the level is complete).")
            n.setWordWrap(True)
            f.addRow(n)
        elif t == "sfx":
            win = panel.win
            try:
                self.catalog = win.gd.sound_catalog(win.level) if getattr(win, "gd", None) else []
            except Exception as e:                     # no sound archives: still editable by name
                self.catalog = []
                win.log(f"sounds: {e}")
            self.group = QComboBox()
            self.group.setEditable(True)
            self.group.setMinimumWidth(320)
            for c in self.catalog:
                self.group.addItem(f"{c['group']}   ({c['kind']}, {c['file'].split('/')[-1]})", c["group"])
            self.entry = QComboBox()
            self.entry.setEditable(True)

            def fill(_i=None):
                g = self._group()
                c = next((c for c in self.catalog if c["group"] == g), None)
                keep = self.entry.currentText()
                self.entry.clear()
                self.entry.addItems((c or {}).get("entries", []))
                if keep and self.entry.findText(keep) >= 0:
                    self.entry.setCurrentText(keep)
            self.group.currentIndexChanged.connect(fill)
            i = self.group.findData(ev.get("group"))
            if i >= 0:
                self.group.setCurrentIndex(i)
            elif ev.get("group"):
                self.group.setEditText(ev["group"])
            else:
                fs = self.group.findData("FE_SFX")
                self.group.setCurrentIndex(max(0, fs))
            fill()
            if ev.get("entry"):
                self.entry.setCurrentText(ev["entry"])
            f.addRow("Sound group", self.group)
            f.addRow("Sound", self.entry)
            vol = QDoubleSpinBox()
            vol.setRange(0.0, 1.0)
            vol.setSingleStep(0.1)
            vol.setValue(float(ev.get("volume", 1.0)))
            self.w["volume"] = vol
            f.addRow("Volume", vol)
            n = QLabel("Plays one of the game's sounds (as the menus play theirs), when the camera reaches this shot; "
                       "the events after it don't wait for it. The list holds the sound groups this level has loaded: "
                       "its own (ambience, voice lines, cutscene sounds), the menus' (FE_SFX ...), Crash's and the "
                       "common character sounds, and the pickups'. Its characters' banks are listed too.")
            n.setWordWrap(True)
            n.setStyleSheet(NOTE)
            f.addRow(n)
        elif t == "steer":
            self.titans = titan_choices(panel.win)
            c = QComboBox()
            for label, *_rest in self.titans:
                c.addItem(label)
            cur = next((i for i, x in enumerate(self.titans) if x[1] == ev.get("objective") and x[2] == ev.get("spawn")), 0)
            c.setCurrentIndex(cur)
            self.titan = c
            f.addRow("Titan", c)
            n = QLabel("The titan walks to its points one after another (green points in the view). At each point it "
                       "can attack; a ranged attack (Eelectric, Parafox, Stinky, Uka Uka) gets a target point (red) "
                       "it shoots at, up or down too. Battler can't aim: place him facing the way to shoot. The "
                       "cutscene waits until the titan is done; it fights again when the cutscene ends. A titan "
                       "spawned with AI off has its AI switched on (a held titan can't walk).")
            n.setWordWrap(True)
            n.setStyleSheet(NOTE)
            f.addRow(n)
            if not self.titans:
                f.addRow(QLabel("This level's battles spawn no enemies yet (Objectives / Battles panel)."))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _group(self):
        i = self.group.currentIndex()
        if i >= 0 and self.group.itemText(i) == self.group.currentText():
            return self.group.itemData(i)
        return self.group.currentText().split()[0] if self.group.currentText().strip() else ""

    def result_event(self):
        ev = dict(self.ev)
        if ev["type"] == "sfx":
            ev["group"] = self._group()
            ev["entry"] = self.entry.currentText().strip()
            if not ev["group"] or not ev["entry"]:
                return None
        if ev["type"] == "steer":
            if not self.titans:
                return None
            _label, ev["objective"], ev["spawn"], ev["species"], ev["actor"] = self.titans[self.titan.currentIndex()]
        for k, w in self.w.items():
            ev[k] = w.currentText().strip() if isinstance(w, QComboBox) else float(w.value())
        return ev


class CutscenesPanel(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cur = None            # uid of the cutscene shown
        self.shot = 0              # selected shot index
        self._busy = False
        self._preview = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        row = QHBoxLayout()
        self.pick = QComboBox()
        self.pick.currentIndexChanged.connect(self._picked)
        row.addWidget(self.pick, 1)
        for text, slot, tip in (("New", self.new_cutscene, "A new cutscene, its first shot where the view is now"),
                                ("Rename", self.rename, ""), ("Delete", self.delete, "")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.body, 1)
        # settings
        g = QGroupBox("Plays")
        f = QFormLayout(g)
        self.start = QComboBox()
        for k, text in START_TYPES:
            self.start.addItem(text, k)
        self.start.currentIndexChanged.connect(self._start_changed)
        f.addRow(self.start)
        self.start_name = QComboBox()
        self.start_name.setEditable(True)
        self.start_name.lineEdit().editingFinished.connect(self._start_changed)
        self.start_name.activated.connect(lambda _i: self._start_changed())
        f.addRow("Which", self.start_name)
        self.lock = QCheckBox("Player can't move while it plays")
        self.lock.toggled.connect(lambda on: self.edit("lock controls", lambda c, L: c.__setitem__("lock_controls", bool(on))))
        f.addRow(self.lock)
        self.fade = QDoubleSpinBox()
        self.fade.setRange(0.0, 10.0)
        self.fade.setDecimals(2)
        self.fade.setSingleStep(0.25)
        self.fade.setToolTip("The screen fades to black and back when the cutscene starts and when it ends (the camera "
                             "starts on the first shot). 0 = no fade: the camera flies from the player's view to the "
                             "first shot and blends back at the end.")
        self.fade.editingFinished.connect(self._fade_changed)
        f.addRow("Fade in / out (s)", self.fade)
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0.0, 600.0)
        self.delay.setDecimals(2)
        self.delay.setSingleStep(0.5)
        self.delay.setToolTip("Seconds the cutscene waits after its start (level start, an objective, a trigger "
                              "volume, a Play cutscene action) before it plays. 0 = right away.")
        self.delay.editingFinished.connect(self._delay_changed)
        f.addRow("Delay (s)", self.delay)
        bl.addWidget(g)
        # shots
        g = QGroupBox("Shots (camera points, in order)")
        v = QVBoxLayout(g)
        self.shots = QListWidget()
        self.shots.currentRowChanged.connect(self._shot_picked)
        v.addWidget(self.shots)
        row = QHBoxLayout()
        for text, slot, tip in (("+ Shot from view", lambda: self.add_point(self.cur), "Add a shot where the 3D view's camera "
                                 "is, looking where it looks (after the selected shot)"),
                                ("Set to view", self.set_to_view, "Move the selected shot to the view's camera"),
                                ("Look through", self.look_through, "Put the view's camera on the selected shot"),
                                ("Remove", lambda: self.remove_point(self.cur, self.shot), "")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        v.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Travel time (s)"))
        self.travel = QDoubleSpinBox()
        self.travel.setRange(0.0, 120.0)
        self.travel.setDecimals(2)
        self.travel.setSingleStep(0.5)
        self.travel.setToolTip("How long the camera takes to fly to this shot from the previous one (the first: from "
                               "the game's camera). 0 = cut straight to it.")
        self.travel.editingFinished.connect(self._travel_changed)
        row.addWidget(self.travel)
        row.addWidget(QLabel("Stay (s)"))
        self.hold = QDoubleSpinBox()
        self.hold.setRange(0.0, 600.0)
        self.hold.setDecimals(2)
        self.hold.setSingleStep(0.5)
        self.hold.setToolTip("How long the camera stays at this shot. 0 (the default) = it flies straight through: the "
                             "shots are a guide for one smooth camera move. The shot's events don't hold the camera; "
                             "they start when it gets here and keep running after it has moved on.")
        self.hold.editingFinished.connect(self._hold_changed)
        row.addWidget(self.hold)
        for text, d in (("▲", -1), ("▼", 1)):
            b = QPushButton(text)
            b.setFixedWidth(30)
            b.setToolTip("Move the shot earlier / later")
            b.clicked.connect(lambda _=False, d=d: self.move_point(d))
            row.addWidget(b)
        v.addLayout(row)
        bl.addWidget(g)
        # events
        g = QGroupBox("Events at this shot (run in this order)")
        v = QVBoxLayout(g)
        self.events = QListWidget()
        self.events.itemDoubleClicked.connect(lambda _it: self.edit_event())
        v.addWidget(self.events)
        row = QHBoxLayout()
        add = QPushButton("+ Event")
        m = QMenu(add)
        for k, text in EVENT_TYPES:
            m.addAction(text, lambda k=k: self.add_event(k))
        m.addSeparator()
        for k, text in COMING:
            a = m.addAction(text + "   (coming)")
            a.setEnabled(False)
        add.setMenu(m)
        row.addWidget(add)
        for text, slot in (("Edit", self.edit_event), ("Remove", self.remove_event),
                           ("▲", lambda: self.move_event(-1)), ("▼", lambda: self.move_event(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        v.addLayout(row)
        bl.addWidget(g)
        # the selected steer event's titan points
        self.steer_box = g = QGroupBox("Steered titan: its points (in order)")
        v = QVBoxLayout(g)
        self.steer_list = QListWidget()
        self.steer_list.setMinimumHeight(80)
        self.steer_list.currentRowChanged.connect(self._steer_row)
        v.addWidget(self.steer_list)
        row = QHBoxLayout()
        row.addWidget(QLabel("At this point"))
        self.steer_attack = QComboBox()
        for k, text in steermod.ATTACKS:
            self.steer_attack.addItem(text, k)
        self.steer_attack.activated.connect(lambda _i: self._steer_attack_changed())
        row.addWidget(self.steer_attack, 1)
        v.addLayout(row)
        row = QHBoxLayout()
        for text, slot, tip in (("+ Point", self._steer_add, "Add a point after the selected one, where the view is "
                                 "looking (on the ground)"),
                                ("Remove", self._steer_remove, ""),
                                ("▲", lambda: self._steer_move(-1), "Earlier"), ("▼", lambda: self._steer_move(1), "Later")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            row.addWidget(b)
        v.addLayout(row)
        self.steer_note = QLabel("")
        self.steer_note.setWordWrap(True)
        self.steer_note.setStyleSheet(NOTE)
        v.addWidget(self.steer_note)
        self.steer_sel = None          # (event uid, point index)
        self.events.currentRowChanged.connect(lambda _r: self._busy or self._refresh_steer())
        bl.addWidget(g)
        row = QHBoxLayout()
        self.preview_btn = QPushButton("▶ Preview in the view")
        self.preview_btn.setToolTip("Fly the 3D view's camera through the shots with their travel times and waits")
        self.preview_btn.clicked.connect(self.toggle_preview)
        row.addWidget(self.preview_btn)
        bl.addLayout(row)
        n = QLabel("Each shot is an object in the 3D view (Cutscenes): move it with W, turn it with E. An objective "
                   "plays a cutscene with the action 'Play cutscene'. The camera flies through the shots without stopping "
                   "(unless a shot has a Stay time); each shot's events start when it gets there and run on. The "
                   "cutscene ends when the camera is through and every event is done.")
        n.setWordWrap(True)
        n.setStyleSheet(NOTE)
        bl.addWidget(n)
        self.empty = QLabel("No cutscenes in this level yet. Place the 3D view's camera where the first shot should "
                            "be and press New.")
        self.empty.setWordWrap(True)
        lay.addWidget(self.empty)
        self.refresh()

    # -- data ------------------------------------------------------------------------------------------
    def cutscenes(self):
        return self.win.ledits().get("cutscenes", []) if getattr(self.win, "level", None) else []

    def current(self):
        return next((c for c in self.cutscenes() if c["uid"] == self.cur), None)

    def edit(self, text, fn, select=None):
        uid = self.cur

        def mutate(L):
            cut = editops.find_cutscene(L, uid)
            if cut is None:
                return False
            return fn(cut, L)
        if self._busy:
            return False
        return self.win._edit(f"cutscene: {text}", mutate, select=select)

    # -- cutscenes -------------------------------------------------------------------------------------
    def new_cutscene(self):
        if not getattr(self.win, "level", None):
            return
        names = {c["name"] for c in self.cutscenes()}
        n = 1
        while f"Cutscene{n}" in names:
            n += 1
        name, ok = QInputDialog.getText(self, "New cutscene", "Name (letters and digits):", text=f"Cutscene{n}")
        name = "".join(ch for ch in (name or "") if ch.isalnum() or ch == "_")
        if not ok or not name:
            return
        if name in names:
            QMessageBox.information(self, "Cutscenes", f"There is already a cutscene called {name}.")
            return
        uid = editops.new_uid()
        cut = {"uid": uid, "name": name, "start": {"type": "action"}, "lock_controls": True,
               "points": [self._point_from_view(travel=1.0)]}

        def mutate(L):
            L.setdefault("cutscenes", []).append(cut)
        self.cur, self.shot = uid, 0
        self.win._edit(f"new cutscene {name}", mutate, select=f"cut|{uid}|0")
        self.win.log(f"cutscene {name}: first shot where the view is. Move the view and press '+ Shot from view' "
                     "for the next ones.")

    def rename(self):
        cut = self.current()
        if cut is None:
            return
        name, ok = QInputDialog.getText(self, "Rename cutscene", "Name:", text=cut["name"])
        name = "".join(ch for ch in (name or "") if ch.isalnum() or ch == "_")
        if ok and name and name != cut["name"]:
            old = cut["name"]

            def fn(c, L):
                c["name"] = name
                for o in L.get("objectives", []):     # objectives' "Play cutscene" actions follow the name
                    for k in ("on_start", "on_finish"):
                        for a in o.get(k, []):
                            if a.get("type") == "play_cutscene" and a.get("cutscene") == old:
                                a["cutscene"] = name
                    for a in (o.get("during") or {}).get("actions", []):
                        if a.get("type") == "play_cutscene" and a.get("cutscene") == old:
                            a["cutscene"] = name
            self.edit(f"rename {old} -> {name}", fn)

    def delete(self):
        cut = self.current()
        if cut is None:
            return
        if QMessageBox.question(self, "Cutscenes", f"Delete cutscene {cut['name']} and its {len(cut.get('points', []))} "
                                "shot(s)?") != QMessageBox.StandardButton.Yes:
            return
        uid = cut["uid"]

        def mutate(L):
            L["cutscenes"] = [c for c in L.get("cutscenes", []) if c["uid"] != uid]
        self.cur = None
        self.win._edit(f"delete cutscene {cut['name']}", mutate)

    # -- shots -------------------------------------------------------------------------------------------
    def _point_from_view(self, travel=2.0):
        v = self.win.view
        return {"position": [round(float(x), 4) for x in v.eye()], "rotation": [round(x, 5) for x in view_rotation(v)],
                "travel": travel, "events": []}

    def add_point(self, uid, after=None):
        if uid is None:
            return
        cut = editops.find_cutscene(self.win.ledits(), uid)
        if cut is None:
            return
        n = len(cut.get("points") or [])
        at = (self.shot if uid == self.cur else n - 1) if after is None else after
        at = min(max(at, -1), n - 1) + 1
        p = self._point_from_view()
        self.cur, self.shot = uid, at

        def fn(c, L):
            c.setdefault("points", []).insert(at, p)
        self.edit(f"add shot {at + 1}", fn, select=f"cut|{uid}|{at}")

    def remove_point(self, uid, i):
        cut = editops.find_cutscene(self.win.ledits(), uid) if uid else None
        if cut is None or i >= len(cut.get("points") or []):
            return
        if len(cut["points"]) <= 1:
            QMessageBox.information(self, "Cutscenes", "A cutscene needs at least one shot (Delete removes the "
                                    "whole cutscene).")
            return
        self.cur = uid
        self.shot = max(0, i - 1)

        def fn(c, L):
            del c["points"][i]
        self.edit(f"remove shot {i + 1}", fn, select=f"cut|{uid}|{self.shot}")

    def move_point(self, d):
        cut = self.current()
        i = self.shot
        if cut is None or not (0 <= i + d < len(cut.get("points") or [])):
            return
        self.shot = i + d

        def fn(c, L):
            p = c["points"]
            p[i], p[i + d] = p[i + d], p[i]
        self.edit(f"move shot {i + 1}", fn, select=f"cut|{self.cur}|{i + d}")

    def set_to_view(self):
        if self.current() is None:
            return
        i = self.shot
        p = self._point_from_view()

        def fn(c, L):
            if i >= len(c["points"]):
                return False
            c["points"][i]["position"], c["points"][i]["rotation"] = p["position"], p["rotation"]
        self.edit(f"shot {i + 1} to the view", fn, select=f"cut|{self.cur}|{i}")

    def look_through(self, point=None):
        cut = self.current()
        if point is None:
            if cut is None or self.shot >= len(cut.get("points") or []):
                return
            point = cut["points"][self.shot]
        self._set_view(point["position"], cutmod.direction(point.get("rotation") or [0, 0, 0]))

    def _set_view(self, pos, d):
        import numpy as np
        v = self.win.view
        dist = 4.0
        d = np.asarray(d, "f4")
        d /= max(1e-6, float(np.linalg.norm(d)))
        v.target = np.asarray(pos, "f4") + d * dist
        v.dist = dist
        v.pitch = math.asin(max(-1.0, min(1.0, -float(d[1]))))
        v.yaw = math.atan2(-float(d[0]), -float(d[2]))
        v.update()

    def _travel_changed(self):
        i, val = self.shot, round(float(self.travel.value()), 3)
        cut = self.current()
        if cut is None or i >= len(cut.get("points") or []) or abs(float(cut["points"][i].get("travel", 2)) - val) < 1e-6:
            return
        self.edit(f"shot {i + 1} travel {val:g}s", lambda c, L: c["points"][i].__setitem__("travel", val))

    def _delay_changed(self):
        val = round(float(self.delay.value()), 3)
        cut = self.current()
        if cut is None or abs(float(cut.get("delay", 0.0)) - val) < 1e-6:
            return
        self.edit(f"delay {val:g}s", lambda c, L: c.__setitem__("delay", val))

    def _fade_changed(self):
        val = round(float(self.fade.value()), 3)
        cut = self.current()
        if cut is None or abs(cutmod.fade_of(cut) - val) < 1e-6:
            return
        self.edit(f"fade {val:g}s", lambda c, L: c.__setitem__("fade", val))

    def _hold_changed(self):
        i, val = self.shot, round(float(self.hold.value()), 3)
        cut = self.current()
        if cut is None or i >= len(cut.get("points") or []) or abs(float(cut["points"][i].get("hold", 0)) - val) < 1e-6:
            return
        self.edit(f"shot {i + 1} stay {val:g}s", lambda c, L: c["points"][i].__setitem__("hold", val))

    def point_moved(self, uid, i=None):
        """The 3D view moved / turned a shot (no new undo step: the transform command has it)."""
        if uid == self.cur:
            self.refresh(keep_selection=True)

    def on_select(self, key):
        if not key or self._busy:
            return
        if key.startswith(("steer|", "aim|")):
            _k, uid, ev_uid, j = key.split("|")
            cut, i, ev = editops.find_steer(self.win.ledits(), uid, ev_uid)
            if cut is None:
                return
            self.cur, self.shot = uid, i
            self.steer_sel = (ev_uid, int(j))
            self.refresh()
            return
        if not key.startswith("cut|"):
            return
        _c, uid, i = key.split("|")
        if uid != self.cur or int(i) != self.shot:
            self.cur, self.shot = uid, int(i)
            self.refresh(keep_selection=True)

    # -- events ------------------------------------------------------------------------------------------
    def _events(self):
        cut = self.current()
        if cut is None or self.shot >= len(cut.get("points") or []):
            return None
        return cut["points"][self.shot].setdefault("events", [])

    def add_event(self, t):
        if self._events() is None:
            return
        ev = {"type": t}
        if t != "end_level":
            d = EventDialog(self, dict(ev, seconds=2.0) if t == "wait" else ev)
            if not d.exec():
                return
            ev = d.result_event()
            if ev is None:
                return
        if t == "steer":
            ev["uid"] = editops.new_uid()
            ev["points"] = [{"position": self._new_steer_position(ev), "attack": "", "target": None}]
            self.steer_sel = (ev["uid"], 0)          # show its points right away
        i = self.shot

        def fn(c, L):
            if t == "steer":
                ev["actor"] = ensure_actor_name(L, ev["objective"], ev["spawn"])
                if not ev["actor"]:
                    return False
            c["points"][i].setdefault("events", []).append(ev)
            if t == "trigger" and ev.get("objective"):
                self._make_triggered(L, ev["objective"])
        self.edit(f"shot {i + 1}: {describe(ev)}", fn, select=f"cut|{self.cur}|{i}")

    def _make_triggered(self, L, name):
        """A triggered objective starts when the cutscene says so: its start becomes "cutscene"."""
        o = next((o for o in L.get("objectives", []) if o["name"] == name), None)
        if o is not None and (o.get("start") or {}).get("type") != "cutscene":
            o["start"] = {"type": "cutscene"}
            self.win.log(f"objective {name} now starts when a cutscene triggers it")

    def edit_event(self):
        evs = self._events()
        k = self.events.currentRow()
        if evs is None or not (0 <= k < len(evs)) or evs[k]["type"] == "end_level":
            return
        d = EventDialog(self, evs[k])
        if not d.exec():
            return
        ev = d.result_event()
        if ev is None:
            return
        i = self.shot

        def fn(c, L):
            if ev["type"] == "steer":
                ev["actor"] = ensure_actor_name(L, ev["objective"], ev["spawn"])
                for sp in ev.get("points") or []:          # another titan: its shots may not be aimable
                    if not steermod.is_ranged(ev["species"], sp.get("attack")):
                        sp["target"] = None
            c["points"][i]["events"][k] = ev
            if ev["type"] == "trigger" and ev.get("objective"):
                self._make_triggered(L, ev["objective"])
        self.edit(f"shot {i + 1}: {describe(ev)}", fn, select=f"cut|{self.cur}|{i}")

    def remove_event(self):
        evs = self._events()
        k = self.events.currentRow()
        if evs is None or not (0 <= k < len(evs)):
            return
        i = self.shot
        self.edit(f"shot {i + 1}: remove {describe(evs[k])}", lambda c, L: c["points"][i]["events"].pop(k) and None,
                  select=f"cut|{self.cur}|{i}")

    def move_event(self, d):
        evs = self._events()
        k = self.events.currentRow()
        if evs is None or not (0 <= k + d < len(evs)) or k < 0:
            return
        i = self.shot

        def fn(c, L):
            e = c["points"][i]["events"]
            e[k], e[k + d] = e[k + d], e[k]
        if self.edit(f"shot {i + 1}: move event", fn, select=f"cut|{self.cur}|{i}"):
            self.events.setCurrentRow(k + d)

    # -- steer titan ------------------------------------------------------------------------------------
    def _steer_event(self):
        """The selected event when it is a steer event (else None)."""
        evs = self._events()
        k = self.events.currentRow()
        if evs is None or not (0 <= k < len(evs)) or evs[k].get("type") != "steer":
            return None
        return evs[k]

    def _new_steer_position(self, ev, after=None):
        """Where a new titan point goes: on the ground where the view looks, else next to the last point / the titan."""
        v = self.win.view
        at = v.world_point(v.width() / 2, v.height() / 2) if v.width() > 0 else None
        if at is not None:
            return [round(float(x), 3) for x in at]
        pts = ev.get("points") or []
        if pts:
            b = pts[after if after is not None else -1]["position"]
            return [round(float(b[0]) + 2.0, 3), float(b[1]), float(b[2])]
        _obj, sp = steermod.spawn_of(self.win.ledits().get("objectives", []), ev)
        b = (sp or {}).get("position") or [0.0, 0.0, 0.0]
        return [round(float(b[0]) + 2.0, 3), float(b[1]), float(b[2])]

    def _steer_edit(self, steer_of, text, fn, j=None):
        """Change a steer event (fn(ev) -> new selected point index or None), selecting its point in the view."""
        cut_uid, ev_uid = steer_of

        def mutate(L):
            _cut, _i, ev = editops.find_steer(L, cut_uid, ev_uid)
            if ev is None:
                return False
            r = fn(ev)
            if r is False:
                return False
            self.steer_sel = (ev_uid, r if r is not None else (j or 0))
        if self._busy:
            return False
        self.cur = cut_uid
        sel_j = j
        ok = self.win._edit(f"cutscene: {text}", mutate)
        if ok is not False and self.steer_sel:
            key = f"steer|{cut_uid}|{ev_uid}|{self.steer_sel[1]}"
            if key in self.win.objects:
                self.win.select(key)
        return ok

    def add_steer_point(self, steer_of, after=None):
        _cut, _i, ev = editops.find_steer(self.win.ledits(), *steer_of)
        if ev is None:
            return
        pos = self._new_steer_position(ev, after)
        k = len(ev.get("points") or []) if after is None else after + 1

        def fn(e):
            e.setdefault("points", []).insert(k, {"position": pos, "attack": "", "target": None})
            return k
        self._steer_edit(steer_of, f"{ev.get('actor')}: add point {k + 1}", fn)

    def remove_steer_point(self, steer_of, j):
        _cut, _i, ev = editops.find_steer(self.win.ledits(), *steer_of)
        if ev is None or len(ev.get("points") or []) <= 1:
            QMessageBox.information(self, "Cutscenes", "A steered titan needs at least one point (remove the event "
                                    "to stop steering it).")
            return

        def fn(e):
            e["points"].pop(j)
            return max(0, j - 1)
        self._steer_edit(steer_of, f"{ev.get('actor')}: remove point {j + 1}", fn)

    def set_steer_attack(self, steer_of, j, attack):
        _cut, _i, ev = editops.find_steer(self.win.ledits(), *steer_of)
        if ev is None:
            return

        def fn(e):
            sp = e["points"][j]
            sp["attack"] = attack
            if steermod.is_ranged(e.get("species"), attack):
                if not sp.get("target"):           # a ranged attack: its target point appears in front of it
                    p = sp["position"]
                    sp["target"] = [round(float(p[0]), 3), round(float(p[1]) + 1.5, 3), round(float(p[2]) + 6.0, 3)]
            else:
                sp["target"] = None
            return j
        self._steer_edit(steer_of, f"{ev.get('actor')}: point {j + 1} {attack or 'no attack'}", fn, j)

    def set_steer_target(self, steer_of, j, on):
        """A ranged point's target can't be removed on its own: it goes with the attack."""
        _cut, _i, ev = editops.find_steer(self.win.ledits(), *steer_of)
        if ev is None:
            return
        if not on:
            QMessageBox.information(self, "Cutscenes", "The red point is where the titan's ranged attack shoots. It "
                                    "goes away when the point's attack is changed to one that doesn't shoot.")

    def _steer_ref(self):
        ev = self._steer_event()
        if ev is None:
            return None, None, None
        j = self.steer_list.currentRow()
        return ev, (self.cur, ev["uid"]), j

    def _steer_row(self, row):
        if self._busy or row < 0:
            return
        ev, ref, _j = self._steer_ref()
        if ev is None:
            return
        self.steer_sel = (ev["uid"], row)
        self._refresh_steer()
        key = f"steer|{ref[0]}|{ref[1]}|{row}"
        if key in self.win.objects and self.win.view.selected != key:
            self._busy = True
            try:
                self.win.select(key)
            finally:
                self._busy = False

    def _steer_attack_changed(self):
        ev, ref, j = self._steer_ref()
        if ev is not None and 0 <= j < len(ev.get("points") or []):
            self.set_steer_attack(ref, j, self.steer_attack.currentData())

    def _steer_add(self):
        ev, ref, j = self._steer_ref()
        if ev is not None:
            self.add_steer_point(ref, j if j >= 0 else None)

    def _steer_remove(self):
        ev, ref, j = self._steer_ref()
        if ev is not None and j >= 0:
            self.remove_steer_point(ref, j)

    def _steer_move(self, d):
        ev, ref, j = self._steer_ref()
        if ev is None or not (0 <= j < len(ev["points"])) or not (0 <= j + d < len(ev["points"])):
            return

        def fn(e):
            p = e["points"]
            p[j], p[j + d] = p[j + d], p[j]
            return j + d
        self._steer_edit(ref, f"{ev.get('actor')}: move point {j + 1}", fn, j + d)

    def _refresh_steer(self):
        ev = self._steer_event()
        self.steer_box.setVisible(ev is not None)
        if ev is None:
            return
        was = self._busy
        self._busy = True
        try:
            pts = ev.get("points") or []
            j = self.steer_sel[1] if self.steer_sel and self.steer_sel[0] == ev.get("uid") else self.steer_list.currentRow()
            j = min(max(j, 0), len(pts) - 1)
            self.steer_list.clear()
            for k, sp in enumerate(pts):
                self.steer_list.addItem(steer_point_text(k, sp, ev.get("species")))
            self.steer_list.setCurrentRow(j)
            sp = pts[j] if 0 <= j < len(pts) else {}
            species = ev.get("species") or ""
            self.steer_attack.clear()
            for k, text in steermod.attack_choices(species):
                self.steer_attack.addItem(text, k)
            self.steer_attack.setCurrentIndex(max(0, self.steer_attack.findData(sp.get("attack") or "")))
            base = steermod.base_species(species)
            ranged = sorted(steermod.RANGED.get(base, ()))
            if ranged:
                note = (f"{species.split(':')[-1]}'s ranged attack(s): {', '.join(ranged)}. Choosing one adds a red "
                        "target point it shoots at (move it with W, up or down too).")
            elif base == "Characters:Battler":
                note = "Battler's shots can't be aimed up or down: place his point so he faces where to shoot."
            else:
                note = f"{species.split(':')[-1]} has no ranged attack: its attacks hit what is in front of it."
            if steermod.UNSAFE.get(base):
                note += (f" {base.split(':')[-1]} can only do its special when steered (its "
                         f"{' and '.join(sorted(steermod.UNSAFE[base]))} crash the game).")
            self.steer_note.setText(note + " Green points: where it walks (select and move them in the view).")
        finally:
            self._busy = was

    def steer_inspector_box(self, o, box):
        ref, j = o["steer_of"], o["steer_index"]
        cut, _i, ev = editops.find_steer(self.win.ledits(), *ref)
        if ev is None:
            return
        pts = ev.get("points") or []
        sp = pts[j] if j < len(pts) else {}
        if o["kind"] == "aimpoint":
            f = box("Shot target", f"{ev.get('actor')} point {j + 1}")
            lab = QLabel(f"Where {ev.get('actor')}'s {sp.get('attack')} attack shoots at point {j + 1} of cutscene "
                         f"<b>{cut['name']}</b>. Move it with W (up and down too).")
            lab.setWordWrap(True)
            f.addRow(lab)
            return
        f = box("Titan point", f"{ev.get('actor')}: point {j + 1} of {len(pts)}")
        lab = QLabel(f"Cutscene <b>{cut['name']}</b>: {describe(ev)}. The titan walks here and faces the way the "
                     "green arrow points, then: "
                     f"{steer_point_text(j, sp, ev.get('species')).split('   ', 1)[1]}. Move it with W, turn it with E "
                     "(Rotation Y; until you turn it, it faces the way it walked here); Ctrl+D adds a point after it, "
                     "Delete removes it.")
        lab.setWordWrap(True)
        f.addRow(lab)
        c = QComboBox()
        for k, text in steermod.attack_choices(ev.get("species") or ""):
            c.addItem(text, k)
        c.setCurrentIndex(max(0, c.findData(sp.get("attack") or "")))
        c.activated.connect(lambda _i: self.set_steer_attack(ref, j, c.currentData()))
        f.addRow("Attack", c)
        row = QHBoxLayout()
        for text, slot in (("+ Point after", lambda: self.add_steer_point(ref, j)),
                           ("Remove point", lambda: self.remove_steer_point(ref, j)),
                           ("Open in Cutscenes", lambda: self.win.navigation.show_dock(self.win.dock_cuts))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            row.addWidget(b)
        f.addRow(row)

    # -- preview ---------------------------------------------------------------------------------------
    def toggle_preview(self):
        if self._preview:
            self._stop_preview()
            return
        cut = self.current()
        if cut is None or not cut.get("points"):
            return
        v = self.win.view
        start = ([float(x) for x in v.eye()], [float(x) for x in v.forward()])
        # the same flight as in the game (cutscenes.flight / sample: the runtime does it in C++)
        self._preview = {"phases": cutmod.flight(cut["points"], *start, from_first=cutmod.fade_of(cut) > 0),
                         "t0": time.perf_counter(), "back": start}
        self._timer = QTimer(self, interval=16, timeout=self._preview_step)
        self._timer.start()
        self.preview_btn.setText("■ Stop preview")

    def _preview_step(self):
        import numpy as np
        pv = self._preview
        if not pv:
            return
        pos, d, _reached, done = cutmod.sample(pv["phases"], time.perf_counter() - pv["t0"])
        if pos is not None:
            self._set_view(np.asarray(pos, "f4"), np.asarray(d, "f4"))
        if done:
            self._stop_preview(restore=False)

    def _stop_preview(self, restore=False):
        if getattr(self, "_timer", None):
            self._timer.stop()
        self._preview = None
        self.preview_btn.setText("▶ Preview in the view")

    # -- inspector -------------------------------------------------------------------------------------
    def inspector_box(self, o, box):
        cut = editops.find_cutscene(self.win.ledits(), o["cut_of"]) or {}
        pts = cut.get("points") or []
        i = o["cut_index"]
        f = box("Camera point", f"shot {i + 1} of {len(pts)}")
        p = pts[i] if i < len(pts) else {}
        evs = p.get("events") or []
        hold = float(p.get("hold", 0))
        lab = QLabel(f"Cutscene <b>{cut.get('name', '?')}</b>. The camera flies here in "
                     f"{float(p.get('travel', 2)):g} s and " + (f"stays {hold:g} s" if hold > 0 else "flies on")
                     + ". Its events, started when the camera gets here: "
                     + (", ".join(describe(e) for e in evs) or "none")
                     + ". Move it with W, turn it with E (Rotation: pitch, yaw in radians).")
        lab.setWordWrap(True)
        f.addRow(lab)
        row = QHBoxLayout()
        for text, slot in (("Look through", lambda: self.look_through(p)),
                           ("Set to view", lambda: (setattr(self, "cur", o["cut_of"]), setattr(self, "shot", i),
                                                    self.set_to_view())),
                           ("Open in Cutscenes", lambda: self.win.navigation.show_dock(self.win.dock_cuts))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            row.addWidget(b)
        f.addRow(row)

    # -- refresh ---------------------------------------------------------------------------------------
    def _picked(self, _i):
        if self._busy:
            return
        uid = self.pick.currentData()
        if uid and uid != self.cur:
            self.cur, self.shot = uid, 0
            self.refresh()
            self.win.select(f"cut|{uid}|0")

    def _shot_picked(self, row):
        if self._busy or row < 0:
            return
        self.shot = row
        self.refresh(keep_selection=True)
        key = f"cut|{self.cur}|{row}"
        if key in self.win.objects and self.win.view.selected != key:
            self._busy = True
            try:
                self.win.select(key)
            finally:
                self._busy = False

    def _start_changed(self):
        if self._busy:
            return
        t = self.start.currentData()
        name = self.start_name.currentText().strip()
        start = {"type": t}
        if t in ("objective", "volume"):
            start["name"] = name
        cut = self.current()
        if cut is None or cut.get("start") == start:
            return
        self.edit("start", lambda c, L: c.__setitem__("start", start))

    def refresh(self, keep_selection=False):
        self._busy = True
        try:
            cuts = self.cutscenes()
            if self.cur not in {c["uid"] for c in cuts}:
                self.cur = cuts[0]["uid"] if cuts else None
                self.shot = 0
            self.pick.clear()
            for c in cuts:
                self.pick.addItem(f"{c['name']}  ({len(c.get('points') or [])} shots)", c["uid"])
            self.pick.setCurrentIndex(max(0, self.pick.findData(self.cur)))
            cut = self.current()
            self.body.setVisible(cut is not None)
            self.empty.setVisible(cut is None)
            if cut is None:
                return
            st = cut.get("start") or {"type": "action"}
            self.start.setCurrentIndex(max(0, self.start.findData(st.get("type", "action"))))
            L = self.win.ledits()
            names = ([o["name"] for o in L.get("objectives", [])] + ["SpawnPlayer"] if st.get("type") == "objective" else
                     [a["name"] for a in L.get("added", []) if a["type"] == "volume"] if st.get("type") == "volume" else [])
            self.start_name.clear()
            self.start_name.addItems(names)
            self.start_name.setCurrentText(st.get("name", ""))
            self.start_name.setEnabled(st.get("type") in ("objective", "volume"))
            self.lock.setChecked(bool(cut.get("lock_controls", True)))
            self.fade.setValue(cutmod.fade_of(cut))
            self.delay.setValue(float(cut.get("delay", 0.0)))
            pts = cut.get("points") or []
            self.shot = min(self.shot, len(pts) - 1)
            self.shots.clear()
            for i, p in enumerate(pts):
                evs = p.get("events") or []
                hold = float(p.get("hold", 0))
                self.shots.addItem(QListWidgetItem(f"Shot {i + 1}   fly {float(p.get('travel', 2)):g}s   "
                                                   + (f"stay {hold:g}s   " if hold > 0 else "")
                                                   + f"{len(evs)} event(s)"))
            self.shots.setCurrentRow(self.shot)
            p = pts[self.shot] if 0 <= self.shot < len(pts) else {}
            self.travel.setValue(float(p.get("travel", 2.0)))
            self.hold.setValue(float(p.get("hold", 0.0)))
            row = self.events.currentRow()
            self.events.clear()
            for ev in p.get("events") or []:
                self.events.addItem(describe(ev))
            evs = p.get("events") or []
            k = next((n for n, e in enumerate(evs) if self.steer_sel and e.get("uid") == self.steer_sel[0]), -1)
            if k >= 0 and not keep_selection:
                self.events.setCurrentRow(k)
            elif keep_selection and 0 <= row < self.events.count():
                self.events.setCurrentRow(row)
            self._refresh_steer()
        finally:
            self._busy = False
