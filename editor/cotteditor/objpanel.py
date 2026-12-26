"""Objectives & battles panel: create custom objectives with ON START / DURING / ON FINISH events and a
completion condition. Compiled into the level's objective script by cotlib.objectives at export."""
import json
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QLabel, QLineEdit, QComboBox,
    QFormLayout, QGroupBox, QDoubleSpinBox, QSpinBox, QCheckBox, QScrollArea, QMenu, QDialog, QDialogButtonBox,
    QMessageBox, QSplitter, QAbstractItemView)

from cotlib import behavior, objectives as om, propbuild
from cotlib.level import openings_for
from . import editops
from .qtsafe import set_scroll_widget

START_TYPES = [("level", "When the level starts"), ("objective", "After another objective completes"),
               ("volume", "When the player enters a trigger volume"), ("flag", "When a named flag is set"),
               ("jacking", "When the player jacks any titan"), ("jack", "When the player jacks a titan from a group"),
               ("cutscene", "When a cutscene triggers it (its 'Trigger event')")]
COMPLETE_TYPES = [("defeat", "Defeat X enemies from group Y"), ("destroy", "Destroy X objects from a list"),
                  ("time", "After a time"), ("none", "Immediately (run the actions only)")]
ACTION_TYPES = [("spawn", "Spawn enemy…"), ("ai", "Enemy AI on / off"), ("prop_message", "Send message to object (open gate…)"),
                ("move_object", "Start / stop a moving object"), ("play_cutscene", "Play cutscene"),
                ("music", "Play music cue"), ("resume_music", "Resume interrupted music"),
                ("announce", "Show announcement"), ("message", "Show message bar"), ("wait", "Wait"),
                ("flag", "Set named flag"), ("clear_group", "Remove all enemies of a group"),
                ("restart_objective", "Restart an objective")]
SECTION_TITLES = {"on_start": "On objective start", "during": "During objective (repeats while active)",
                  "on_finish": "On objective finish"}


def describe(a):
    t = a.get("type")
    if t == "spawn":
        ai = "" if a.get("ai", True) else "  [AI off]"
        nm = f" '{a['actor_name']}'" if a.get("actor_name") else ""
        see = om.sight(a) if a.get("ai", True) else None
        own = f"  [sight {see[0]:g}]" if see else "  [own radiuses]" if (a.get("radii") or {}).get(a["species"]) else ""
        return f"Spawn {a['species'].split(':')[-1]}{nm} → group {a.get('group')}{ai}{own}"
    if t == "ai":
        return f"AI {'ON' if a.get('enabled', True) else 'OFF'}: {a.get('actor')}"
    if t == "move_object":
        return f"{'Start moving' if a.get('do', 'start') == 'start' else 'Stop'} {a.get('object')}"
    if t == "play_cutscene":
        return f"Play cutscene {a.get('cutscene')}" + ("" if a.get("wait", True) else " (don't wait)")
    if t == "prop_message":
        if a.get("group"):
            return f"{a.get('message')} → every object in group {a['group']}"
        return f"{a.get('message')} → {a.get('prop')}"
    if t == "music":
        src = om.music_source(a)
        return f"Music {a.get('cue')}" + (f" from {src}" if src else "") + (" (interrupt)" if a.get("interrupt") else "")
    if t == "resume_music":
        return "Resume interrupted music"
    if t in ("announce", "message"):
        return f"{'Announcement' if t == 'announce' else 'Message bar'}: {a.get('text')} ({a.get('seconds', 3):g}s)"
    if t == "wait":
        return f"Wait {a.get('seconds', 1):g}s"
    if t == "flag":
        return f"Flag {a.get('name')} = {a.get('value', True)}"
    if t == "clear_group":
        return f"Remove enemies of group {a.get('group')}"
    if t == "restart_objective":
        return f"Restart objective {a.get('name')}"
    return json.dumps(a)


def moving_objects(ledits):
    """Names of the level's objects that move along a path (the targets of "Start / stop a moving object"): models
    imported as props and game props made to move. One with its Moving settings but no points yet counts too."""
    out = []
    for a in ledits.get("added", []):
        if "path" not in a or not a.get("name"):
            continue
        if propbuild.is_prop(a) or a.get("type") == "prop":
            out.append(a["name"])
    return sorted(out, key=str.lower)


def combo(items, current="", editable=True):
    c = QComboBox()
    c.setEditable(editable)
    seen = []
    for x in items:
        if x not in seen:
            seen.append(x)
            c.addItem(x)
    if current is not None:
        c.setCurrentText(str(current))
    return c


def on_text(c, fn):
    """Commit an editable combo when the user picks an item or finishes typing (not on every keystroke)."""
    c.activated.connect(lambda _i: fn(c.currentText().strip()))
    if c.lineEdit() is not None:
        c.lineEdit().editingFinished.connect(lambda: fn(c.currentText().strip()))


def spin(value, lo=0.0, hi=100000.0, step=1.0, dec=1):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(float(value))
    return s


class ActionDialog(QDialog):
    """Edit one action. Fields depend on the action type."""

    def __init__(self, panel, action):
        super().__init__(panel)
        self.p, self.a = panel, dict(action)
        t = self.a["type"]
        self.setWindowTitle(dict(ACTION_TYPES).get(t, t).rstrip("…"))
        f = QFormLayout(self)
        ctx = panel.context()
        self.w = {}

        def add(key, label, widget, tip=None):
            if tip:
                widget.setToolTip(tip)
            f.addRow(label, widget)
            self.w[key] = widget

        if t == "spawn":
            add("species", "Enemy", combo(ctx["species"], self.a.get("species"), editable=False))
            add("group", "Group", combo(ctx["groups"], self.a.get("group")),
                "Enemies of one group are counted together (completion 'defeat X from group Y').")
            add("actor_name", "Actor name", QLineEdit(self.a.get("actor_name", "")),
                "Optional. Needed to address this enemy later (AI on/off). Filled in automatically when AI is off.")
            ai = QCheckBox("AI enabled")
            ai.setChecked(self.a.get("ai", True))
            add("ai", "", ai, "Off = stands still on its spot and does not attack (like the titans in mojo rooms) "
                              "until an 'Enemy AI on' action switches it on.")
            att = QCheckBox("Attacks immediately")
            att.setChecked(self.a.get("attacking", True))
            add("attacking", "", att, "Game flag 'spawn attacking'. Off = spawns idle until it notices the player.")
            sp_box = self.w["species"]
            op = combo(openings_for(sp_box.currentText()), self.a.get("opening", ""), editable=False)
            add("opening", "Opening move", op,
                "Animation the enemy spawns with. Only moves the game itself uses for this species are listed: "
                "a move the species doesn't have crashes the game.")

            def reopen(txt):
                op.clear()
                op.addItems(openings_for(txt))
            sp_box.currentTextChanged.connect(reopen)
            add("strength", "Spawn arg 6", spin(self.a.get("strength", 20), 1, 1000),
                "A number the game gives the enemy's combat AI: 5 to 60 for most, 100 for bosses. It has nothing to do "
                "with how far the enemy sees.")
            self.sight_fields(f, ai)
            sp_box.currentTextChanged.connect(self.show_sight)
        elif t == "ai":
            add("actor", "Enemy (actor name)", combo(ctx["actors"], self.a.get("actor", "")))
            en = QCheckBox("AI enabled")
            en.setChecked(self.a.get("enabled", True))
            add("enabled", "", en)
        elif t == "play_cutscene":
            add("cutscene", "Cutscene", combo(ctx["cutscenes"], self.a.get("cutscene", ""), editable=False),
                "A cutscene of this level (Cutscenes panel).")
            w = QCheckBox("Wait until it has finished")
            w.setChecked(bool(self.a.get("wait", True)))
            add("wait", "", w)
        elif t == "move_object":
            add("object", "Moving object", combo(ctx["moving"], self.a.get("object", "")),
                "An object of this level that moves along a path: a model imported as a prop, or a game prop "
                "made to move (its Moving settings). Set it to start 'On a message' to have it wait for this action.")
            do = QComboBox()
            do.addItem("Start moving (or keep going after a stop)", "start")
            do.addItem("Stop where it is", "stop")
            do.setCurrentIndex(max(0, do.findData(self.a.get("do", "start"))))
            add("do", "Do", do)
        elif t == "prop_message":
            add("prop", "Object", combo(ctx["props"], self.a.get("prop", "")),
                "Name of a state prop in this level (gates, doors, breakables).")
            add("group", "or whole group", combo([""] + ctx["object_groups"], self.a.get("group") or ""),
                "Send the message to every object in this group instead (Groups panel).")
            add("message", "Message", combo(om.PROP_MESSAGES, self.a.get("message", "OPEN")))
        elif t == "music":
            lvl = panel.win.level
            src0 = om.music_source(self.a) or lvl
            chapter = QComboBox()
            for x in panel.music_levels():
                chapter.addItem(x + ("   (this level)" if x == lvl else ""), x)
            chapter.setCurrentIndex(max(0, chapter.findData(src0)))
            chapter.setToolTip("Any chapter's music can be used: music from another chapter is copied into this "
                               "level's music when you export.")
            add("from", "Music from", chapter)
            cue = QComboBox()
            cue.setToolTip("cue_jack_*: titan-jacked tracks · cue_fight_* / cue_last_fight: fights · cue_mojo: mojo "
                           "room. The music file each cue plays is shown in brackets.")

            def fill(_i=None, keep=self.a.get("cue", "")):
                cue.clear()
                for c, files in panel.music_cues(chapter.currentData()):
                    cue.addItem(f"{c}   ({', '.join(files)})" if files else c, c)
                i = cue.findData(keep)
                cue.setCurrentIndex(i if i >= 0 else 0)
            fill()
            chapter.currentIndexChanged.connect(lambda _i: fill(keep=cue.currentData()))
            add("cue", "Cue", cue)
            prow = QHBoxLayout()
            play = QPushButton("▶ Play")
            stop = QPushButton("■ Stop")
            play.setToolTip("Listen to the music this cue plays (decoded with tools/vgmstream)")
            self.now_playing = QLabel("")
            self.now_playing.setStyleSheet("color:#8a92a3")
            prow.addWidget(play)
            prow.addWidget(stop)
            prow.addWidget(self.now_playing, 1)
            f.addRow(prow)

            def do_play():
                files = dict(panel.music_cues(chapter.currentData())).get(cue.currentData()) or []
                if not files:
                    self.now_playing.setText("this cue has no music file (it stops or fades the music)")
                    return
                from PySide6.QtWidgets import QApplication
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    path = panel.win.gd.music_file(files[0])
                finally:
                    QApplication.restoreOverrideCursor()
                if not path:
                    self.now_playing.setText("can't decode it (is tools/vgmstream there?)")
                    return
                self.preview_play(path)
                self.now_playing.setText(f"playing {files[0]}")
            play.clicked.connect(do_play)
            stop.clicked.connect(self.preview_stop)
            self.finished.connect(lambda _r: self.preview_stop())
            it = QCheckBox("Interrupt the level music (until 'Resume interrupted music')")
            it.setChecked(bool(self.a.get("interrupt", False)))
            it.setToolTip("On: the cue keeps playing even if Crash walks through the level's music areas, until a "
                          "'Resume interrupted music' action (put one in On finish). Off: the cue replaces the "
                          "level music, and the next music area Crash enters switches it again.")
            add("interrupt", "", it)
        elif t in ("announce", "message"):
            add("text", "Text key", combo(om.ANNOUNCEMENTS if t == "announce" else ["Hint_Tutorial", "Mojo_Jack_Enter"],
                                          self.a.get("text", "InGame_Announcement_Go")),
                "Localisation key from the game's text files (custom text needs a text-file edit).")
            add("seconds", "Seconds", spin(self.a.get("seconds", 3), 0.1, 60, 0.5))
        elif t == "wait":
            add("seconds", "Seconds", spin(self.a.get("seconds", 1), 0.1, 3600, 0.5))
        elif t == "flag":
            add("name", "Flag", combo(ctx["flags"], self.a.get("name", "")))
            v = QCheckBox("True")
            v.setChecked(self.a.get("value", True))
            add("value", "Value", v)
        elif t == "clear_group":
            add("group", "Group", combo(ctx["groups"], self.a.get("group", "")))
        elif t == "restart_objective":
            add("name", "Objective", combo(ctx["objectives"], self.a.get("name", "")))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.resize(460, 120)
        if t == "spawn":
            self.show_sight()

    # -- how far this enemy sees
    def sight_fields(self, form, ai):
        self.see = QGroupBox("Sight radius")
        g = QFormLayout(self.see)
        self.own_sight = QCheckBox("This enemy has its own sight radius")
        self.own_sight.setToolTip("The game's own levels do this for many of their enemies: each gets an area around the "
                                  "place it spawns at.")
        self.near = spin((om.sight(self.a) or (om.SIGHT,))[0], *om.SIGHT_LIMITS)
        self.near.setToolTip("Measured from the place where it spawns, all around it, in game units (Crash is about 2 "
                             "tall).\nThe game uses 10 to 30 for most enemies.")
        self.see_note = QLabel()
        self.see_note.setWordWrap(True)
        self.see_note.setStyleSheet("color:#8a92a3")
        g.addRow(self.own_sight)
        g.addRow("Radius", self.near)
        g.addRow(self.see_note)
        self.own_sight.setChecked(bool(self.a.get("sight")))
        form.addRow(self.see)
        self.graph_box = QGroupBox("Radiuses of its behavior graph")
        self.graph_form = QFormLayout(self.graph_box)
        form.addRow(self.graph_box)
        self.radii, self.radii_of = {}, None
        self.ai_box = ai
        ai.toggled.connect(lambda _on: self.show_sight())
        self.own_sight.toggled.connect(lambda _on: self.show_sight())

    def graph_of(self, species):
        """The behavior graph this enemy runs, or None."""
        cfg = (self.p.win.gd.custom_titans.get(species) or {}).get("custom_rig") or {}
        return behavior.clean(cfg["behavior"]) if behavior.active(cfg) else None

    def show_sight(self, _text=None):
        species, ai = self.w["species"].currentText(), self.ai_box.isChecked()
        graph = self.graph_of(species)
        self.see.setVisible(graph is None)
        self.graph_box.setVisible(graph is not None)
        self.see.setEnabled(ai)
        self.graph_box.setEnabled(ai)
        if graph is None:
            own = self.own_sight.isChecked()
            self.near.setEnabled(own)
            sees = ((self.p.win.gd.species(species) or {}).get("behaviours") or {}).get("m_NPCAwarenessBehaviour") or {}
            front, around = sees.get("aggro_frustum_dist_number"), sees.get("aggro_max_radius_number")
            self.see_note.setText(
                "Not used while its AI is off." if not ai else
                "It goes for Crash while he is inside this radius around the place where it spawned, whichever way it looks. "
                "Once he is outside, it stops and walks back." if own else
                "It sees as far as every enemy of its kind"+(f": {front:g} in front of it, {around:g} all around when Crash runs."
                                                             if front and around else "."))
        if species != self.radii_of:
            self.keep_radii()
            self.radii_of = species
            while self.graph_form.rowCount():
                self.graph_form.removeRow(0)
            self.radii = {}
            mine = behavior.own_radii(dict(self.a, species=species), graph) if graph else {}
            for n in behavior.radiuses(graph) if graph else ():
                w = QDoubleSpinBox()
                w.setRange(*behavior.LIMITS["radius"])
                w.setDecimals(1)
                w.setSingleStep(.5)
                w.setValue(mine.get(n["id"], n["radius"]))
                w.setToolTip(("On while Crash is outside it." if n["inverted"] else "On while Crash is inside it.")
                             + (" Stays where the enemy spawned." if n["fixed"] else " Moves with the enemy."))
                row = QHBoxLayout()
                row.addWidget(w)
                row.addWidget(QLabel(f"graph: {n['radius']:g}"))
                row.addStretch()
                self.graph_form.addRow(n["name"], row)
                self.radii[n["id"]] = (w, n["radius"])
            if graph:
                if self.radii:
                    back = QPushButton("Use the graph's values")
                    back.setAutoDefault(False)
                    back.clicked.connect(lambda: [w.setValue(r) for w, r in self.radii.values()])
                    self.graph_form.addRow(back)
                note = QLabel("Only for this enemy. Name the radiuses in the titan's behavior graph." if self.radii else
                              "This titan's behavior graph has no Radius nodes.")
                note.setWordWrap(True)
                note.setStyleSheet("color:#8a92a3")
                self.graph_form.addRow(note)
        for box in (self.see, self.graph_box):
            box.layout().activate()
        self.layout().activate()
        self.resize(460, self.layout().totalHeightForWidth(460))

    def keep_radii(self):
        """Put the values shown into the action. One that is the graph's own isn't kept: it follows the graph."""
        if self.radii_of is None or self.graph_of(self.radii_of) is None:
            return
        mine = {str(i): round(w.value(), 1) for i, (w, r) in self.radii.items() if abs(w.value()-r) > .049}
        kept = {k: v for k, v in (self.a.get("radii") or {}).items() if k != self.radii_of}
        self.a["radii"] = {**kept, **({self.radii_of: mine} if mine else {})}

    def preview_play(self, path):
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
        if getattr(self, "_player", None) is None:
            self._audio = QAudioOutput(self)
            self._audio.setVolume(0.8)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio)
        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(path))
        self._player.play()

    def preview_stop(self):
        if getattr(self, "_player", None) is not None:
            self._player.stop()
        if getattr(self, "now_playing", None) is not None:
            try:
                self.now_playing.setText("")
            except RuntimeError:
                pass

    def result_action(self):
        if self.a["type"] == "spawn":
            self.keep_radii()
        a = dict(self.a)
        if a["type"] == "spawn":
            plain = self.graph_of(self.w["species"].currentText()) is None
            a["sight"] = self.near.value() if plain and self.own_sight.isChecked() else None
            for key in ("sight", "radii"):
                if not a.get(key):
                    a.pop(key, None)
        for k, w in self.w.items():
            if isinstance(w, QComboBox):
                a[k] = w.currentData() if w.currentData() is not None else w.currentText().strip()
            elif isinstance(w, QLineEdit):
                a[k] = w.text().strip()
            elif isinstance(w, QCheckBox):
                a[k] = w.isChecked()
            elif isinstance(w, (QDoubleSpinBox, QSpinBox)):
                a[k] = float(w.value())
        if a["type"] == "music":
            a.pop("track", None)
            if a.get("from") == self.p.win.level:
                a.pop("from")
        return a


class ObjectivesPanel(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cur = None            # uid of the objective being edited
        self._level_cache = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        new = QPushButton("New ▾")
        m = QMenu(self)
        m.addAction("Battle — defeat all enemies", lambda: self.new_objective("battle"))
        m.addAction("Wave battle — infinite spawns until X defeated", lambda: self.new_objective("waves"))
        m.addAction("Destroy objects", lambda: self.new_objective("destroy"))
        m.addAction("Empty objective", lambda: self.new_objective("empty"))
        new.setMenu(m)
        bar.addWidget(new)
        for text, slot in (("Duplicate", self.duplicate), ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
        lay.addLayout(bar)
        split = QSplitter(Qt.Orientation.Vertical)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self._list_changed())
        split.addWidget(self.list)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        split.addWidget(self.form_scroll)
        split.setSizes([120, 600])
        lay.addWidget(split)
        self.refresh()

    # -- data helpers ---------------------------------------------------------------------------
    def objectives(self):
        return self.win.ledits().get("objectives", [])

    def current(self):
        return next((o for o in self.objectives() if o["uid"] == self.cur), None)

    def level_info(self):
        lvl = self.win.level
        if lvl in self._level_cache:
            return self._level_cache[lvl]
        info = {"objectives": [], "cues": [], "volumes": [], "props": [], "groups": [], "actors": [], "flags": []}
        try:
            import objdump
            data = self.win.gd.read(f"levels/{lvl}/objectives.lua")
            objs = objdump.objectives(data) if data else []
            info["objectives"] = [o["name"] for o in objs]
            for o in objs:
                for m, args, _pc in o["steps"]:
                    if m in ("DO_SetNamedFlag", "WAIT_CheckNamedFlag") and args:
                        info["flags"].append(args[0].strip("'"))
        except Exception as e:  # noqa: BLE001
            self.win.log(f"objectives panel: could not read {lvl} objectives: {e}")
        try:
            snd = self.win.gd.read_archive("sound1.rcf", f"sound/zscripts/{lvl.lower()}.p3d") or b""
            info["cues"] = sorted({m.decode() for m in re.findall(rb"cue_[A-Za-z0-9_]+", snd)})
        except Exception:  # noqa: BLE001
            pass
        for o in self.win.base_objects:
            if o["kind"] == "volume" and o.get("name"):
                info["volumes"].append(o["name"])
            elif o["kind"] == "prop" and o.get("name"):
                info["props"].append(o["name"])
            elif o["cls"] == "DO_SpawnEnemy":
                if o.get("group"):
                    info["groups"].append(o["group"])
                if o.get("actor_name"):
                    info["actors"].append(o["actor_name"])
        info["props"].sort(key=lambda n: (0 if re.search(r"gate|door|uka|break|crate", n, re.I) else 1, n.lower()))
        for k in ("volumes", "groups", "actors", "flags"):
            info[k] = sorted(set(info[k]))
        self._level_cache[lvl] = info
        return info

    def music_levels(self):
        """Levels that have a music set."""
        if not hasattr(self, "_music_levels"):
            self._music_levels = [x for x in self.win.gd.levels() if self.music_cues(x)]
        return self._music_levels

    def music_cues(self, level):
        """[(cue, [music file names])] of a level's music set."""
        cache = self.__dict__.setdefault("_music_cache", {})
        if level not in cache:
            from cotlib import music as musicmod
            out = []
            try:
                m = musicmod.level_music(self.win.gd.read_archive(
                    "sound1.rcf", f"sound/zscripts/{level.lower()}.p3d") or b"", level)
            except Exception:  # noqa: BLE001
                m = None
            if m is not None:
                for c in m.cues():
                    tr = m.cue_track(c)
                    files = [f.rsplit("\\", 1)[-1] for f in m.track_streams(tr)] if tr else []
                    out.append((c, files))
            cache[level] = out
        return cache[level]

    def cues_for(self, level):
        try:
            snd = self.win.gd.read_archive("sound1.rcf", f"sound/zscripts/{level.lower()}.p3d") or b""
        except Exception:  # noqa: BLE001
            snd = b""
        return sorted({m.decode() for m in re.findall(rb"cue_[A-Za-z0-9_]+", snd)})

    def context(self):
        info = self.level_info()
        mine = self.objectives()
        groups, actors = [], []
        for o in mine:
            for a in om.all_actions(o):
                if a.get("type") == "spawn":
                    groups.append(a.get("group", ""))
                    if a.get("actor_name"):
                        actors.append(a["actor_name"])
        added_props = [a["name"] for a in self.win.ledits().get("added", []) if a["type"] == "prop"]
        moving = moving_objects(self.win.ledits())
        species = sorted(t["name"] for t in self.win._templates
                         if t["name"].startswith("Characters:") and t.get("package"))
        L = self.win.ledits()
        groups = groups + [g for g in editops.all_groups(self.win.objects, L) if g not in groups]
        return {"object_groups": sorted(L.get("groups", {})),
                "species": species, "groups": groups + info["groups"], "actors": actors + info["actors"],
                "props": added_props + info["props"], "cues": info["cues"], "moving": moving,
                "cutscenes": [c["name"] for c in L.get("cutscenes", [])],
                "volumes": [a["name"] for a in L.get("added", []) if a["type"] == "volume"] + info["volumes"],
                "flags": [f"{o['name']}_Active" for o in mine] + info["flags"],
                "objectives": [o["name"] for o in mine] + info["objectives"]}

    def default_start(self):
        """After the level's intro cinematic objective (preloading enemies during the intro crashes)."""
        names = self.level_info()["objectives"]
        intro = next((n for n in names if re.fullmatch(r"NIS0?1", n)), None) or \
            next((n for n in names if n.upper().startswith("NIS")), None) or \
            next((n for n in names if n == "SpawnPlayer"), None)
        # SpawnPlayer: levels without an intro (the custom level slot). A battle that starts at level load
        # crashes the game when Crash respawns after dying (verified in game, custom level 2026-11-27).
        return {"type": "objective", "name": intro} if intro else {"type": "level"}

    # -- edits ------------------------------------------------------------------------------------
    def edit(self, text, fn, refresh_form=True):
        """Apply fn(objective dict) to the current objective as one undoable edit."""
        uid = self.cur

        def mutate(L):
            obj = next((o for o in L.get("objectives", []) if o["uid"] == uid), None)
            if obj is None:
                return False
            return fn(obj, L)
        self._keep_form = not refresh_form
        try:
            self.win._edit(text, mutate)
        finally:
            self._keep_form = False

    def new_objective(self, kind):
        uid = editops.new_uid()
        n = len(self.objectives()) + 1
        name = f"Custom{'Battle' if kind in ('battle', 'waves') else 'Objective'}{n}_{uid[:4]}"
        obj = {"uid": uid, "name": name, "start": self.default_start(), "max_attack_power": om.ATTACK_POWER,
               "on_start": [], "during": {"actions": [], "repeat": "cleared", "seconds": 2}, "on_finish": [],
               "complete": {"type": "none"}, "clear_on_finish": True, "repeat": False}
        if kind == "battle":
            obj["complete"] = {"type": "defeat", "group": f"{name}_Enemies", "count": 0}
            obj["on_finish"] = [{"type": "announce", "text": "InGame_Announcement_Alright", "seconds": 3}]
        elif kind == "waves":
            obj["complete"] = {"type": "defeat", "group": f"{name}_Wave", "count": 10}
            obj["on_start"] = [{"type": "announce", "text": "InGame_Announcement_Go", "seconds": 2}]
        elif kind == "destroy":
            obj["complete"] = {"type": "destroy", "props": [], "count": 0, "state": "broken"}

        def mutate(L):
            L.setdefault("objectives", []).append(obj)
        self.cur = uid
        self.win._edit(f"new objective {name}", mutate)
        if kind in ("battle", "waves"):
            self.win.log(f"{name}: now add enemies with '+ Enemy' ({'During' if kind == 'waves' else 'On start'} "
                         f"section); they are placed at the centre of the view.")

    def duplicate(self):
        obj = self.current()
        if obj is None:
            return
        c = json.loads(json.dumps(obj))
        c["uid"] = editops.new_uid()
        c["name"] = re.sub(r"_[0-9a-f]{4}$", "", obj["name"]) + "_" + c["uid"][:4]
        for a in om.all_actions(c):
            if a.get("type") == "spawn":
                a["locator"] = f"{c['name']}_L{editops.new_uid()[:6]}"
                a["position"] = [a["position"][0] + 3.0, a["position"][1], a["position"][2]]
        self.cur = c["uid"]
        self.win._edit(f"duplicate objective {obj['name']}", lambda L: L.setdefault("objectives", []).append(c))

    def delete(self):
        obj = self.current()
        if obj is None:
            return
        uid = obj["uid"]

        def mutate(L):
            L["objectives"] = [o for o in L.get("objectives", []) if o["uid"] != uid]
        self.cur = None
        self.win._edit(f"delete objective {obj['name']}", mutate)

    def add_enemy(self, where):
        obj = self.current()
        if obj is None:
            return
        from .app import TemplatePicker
        tpls = [t for t in self.win._templates if t["name"].startswith("Characters:") and t.get("package")]
        d = TemplatePicker(self.win, "Enemy to spawn", tpls)
        if not d.exec() or not d.chosen():
            return
        at = self.win.view.world_point(self.win.view.width() / 2, self.win.view.height() / 2) or \
            self.win.view.target.tolist()
        comp = obj.get("complete") or {}
        group = comp.get("group") if comp.get("type") == "defeat" else None
        group = group or f"{obj['name']}_{'Wave' if where == 'during' else 'Enemies'}"
        n = sum(1 for a in om.spawns(obj))
        a = {"type": "spawn", "species": d.chosen(), "group": group,
             "locator": f"{obj['name']}_L{editops.new_uid()[:6]}",
             "position": [round(v, 3) for v in at], "rotation": [0.0, 0.0, 0.0], "ai": True, "attacking": True,
             "opening": "", "strength": 100.0 if "Boss" in d.chosen() else 20.0}
        if "Boss" in d.chosen():
            self.win.log("boss enemies: the game uses a high max attack power for boss fights (2000); "
                         "set it in the objective if the boss barely attacks.")

        def fn(o, L):
            editops.action_list(o, where).append(a)
        idx = len(editops.action_list(obj, where))
        self.edit(f"add {d.chosen().split(':')[-1]} to {obj['name']}", fn)
        self.win.select(f"cobj|{obj['uid']}|{where}|{idx}")
        self.win.log(f"{obj['name']}: {a['species']} placed at {a['position']} — move it with the gizmo (W).")
        _ = n

    def add_action(self, where, t):
        if t == "spawn":
            return self.add_enemy(where)
        defaults = {"ai": {"enabled": True}, "prop_message": {"message": "OPEN"}, "move_object": {"do": "start"}, "play_cutscene": {"wait": True}, "music": {"cue": "", "interrupt": True},
                    "announce": {"text": "InGame_Announcement_Go", "seconds": 3.0},
                    "message": {"text": "Hint_Tutorial", "seconds": 3.0}, "wait": {"seconds": 2.0},
                    "flag": {"name": "", "value": True}, "clear_group": {"group": ""}, "restart_objective": {"name": ""},
                    "resume_music": {}}
        a = dict({"type": t}, **defaults.get(t, {}))
        if t != "resume_music":
            d = ActionDialog(self, a)
            if not d.exec():
                return
            a = d.result_action()
        self.edit(f"add action {t}", lambda o, L: editops.action_list(o, where).append(a))

    def edit_action(self, where, i):
        obj = self.current()
        acts = editops.action_list(json.loads(json.dumps(obj)), where)
        if i >= len(acts):
            return
        d = ActionDialog(self, acts[i])
        if not d.exec():
            return
        new = d.result_action()
        if new["type"] == "spawn" and not new.get("ai", True) and not new.get("actor_name"):
            new["actor_name"] = f"{obj['name']}_{new['species'].split(':')[-1]}{i}"

        def fn(o, L):
            editops.action_list(o, where)[i] = new
        self.edit(f"edit action in {obj['name']}", fn)

    def move_action(self, where, i, d):
        def fn(o, L):
            acts = editops.action_list(o, where)
            j = i + d
            if not (0 <= i < len(acts) and 0 <= j < len(acts)):
                return False
            acts[i], acts[j] = acts[j], acts[i]
        self.edit("reorder action", fn)

    def remove_action(self, where, i):
        def fn(o, L):
            acts = editops.action_list(o, where)
            if i < len(acts):
                del acts[i]
        self.edit("remove action", fn)

    def set_field(self, text, path, value, refresh_form=False):
        def fn(o, L):
            d = o
            for k in path[:-1]:
                d = d.setdefault(k, {})
            if d.get(path[-1]) == value:
                return False
            d[path[-1]] = value
        self.edit(text, fn, refresh_form)

    # -- UI ---------------------------------------------------------------------------------------
    def _list_changed(self):
        it = self.list.currentItem()
        uid = it.data(Qt.ItemDataRole.UserRole) if it else None
        if uid != self.cur:
            self.cur = uid
            self.build_form()

    def refresh(self):
        if getattr(self, "_keep_form", False):
            self._refresh_list()
            return
        self._refresh_list()
        self.build_form()

    def _refresh_list(self):
        self.list.blockSignals(True)
        self.list.clear()
        objs = self.objectives() if self.win.level else []
        enemies = set(self.context()["groups"]) if objs else set()
        L = self.win.ledits() if objs else {}
        self.stuck = {o["uid"]: om.never_finishes(o, enemies, L.get("groups", {})) for o in objs}
        for o in objs:
            comp = dict(COMPLETE_TYPES).get((o.get("complete") or {}).get("type", "none"), "")
            it = QListWidgetItem(f"{o['name']}   —   {comp.split(' ')[0]}")
            it.setData(Qt.ItemDataRole.UserRole, o["uid"])
            if self.stuck[o["uid"]]:
                it.setText("⚠ " + it.text())
                it.setForeground(QColor("#f2b028"))
                it.setToolTip(self.stuck[o["uid"]])
            self.list.addItem(it)
            if o["uid"] == self.cur:
                self.list.setCurrentItem(it)
        if self.cur not in {o["uid"] for o in objs}:
            self.cur = None
        self.list.blockSignals(False)
        self._show_stuck()

    def _show_stuck(self):
        """The current objective's note under Completes when, if it can never finish as it is."""
        try:
            text = self.stuck.get(self.cur) or ""
            self.stuck_note.setText(text)
            self.stuck_note.setVisible(bool(text))
        except (AttributeError, RuntimeError):      # no form yet, or it is being replaced
            pass

    def select_objective(self, uid):
        self.cur = uid
        self.refresh()

    def build_form(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        obj = self.current()
        if obj is None:
            lab = QLabel("<b>Custom objectives &amp; battles</b><br><br>"
                         "New ▸ <i>Battle</i>: enemies spawn when it starts; finishes when they are defeated.<br>"
                         "New ▸ <i>Wave battle</i>: enemies in <b>During</b> respawn forever until X are defeated.<br>"
                         "New ▸ <i>Destroy objects</i>: finishes when X chosen objects are broken.<br><br>"
                         "Each objective has three events — <b>On start</b>, <b>During</b> (repeats while active) and "
                         "<b>On finish</b> (e.g. open an Uka Uka gate) — and a completion condition.<br><br>"
                         "Enemies you add appear in the 3D view at the centre of the screen; move them with the gizmo.")
            lab.setWordWrap(True)
            lay.addWidget(lab)
            set_scroll_widget(self.form_scroll, w)
            return
        ctx = self.context()

        # identity + start
        g = QGroupBox("Objective")
        f = QFormLayout(g)
        name = QLineEdit(obj["name"])
        name.editingFinished.connect(lambda: self._rename(name.text()))
        f.addRow("Name", name)
        st = obj.get("start") or {"type": "level"}
        stype = QComboBox()
        for k, lab in START_TYPES:
            stype.addItem(lab, k)
        stype.setCurrentIndex([k for k, _ in START_TYPES].index(st.get("type", "level")))
        f.addRow("Starts", stype)
        sval = None
        if st.get("type") == "objective":
            sval = combo(ctx["objectives"], st.get("name", ""))
            sval.setToolTip("Level objectives run in parallel from level load; this one waits for the chosen one to "
                            "complete. NIS01 is the intro cinematic of the first area.")
            f.addRow("Objective", sval)
            on_text(sval, lambda v: self.set_field("start objective", ["start", "name"], v))
        elif st.get("type") == "volume":
            sval = combo(ctx["volumes"], st.get("name", ""))
            vrow = QHBoxLayout()
            vrow.addWidget(sval, 1)
            newv = QPushButton("New volume here")
            newv.setToolTip("Add a trigger box at the centre of the 3D view and use it")
            newv.clicked.connect(self._new_start_volume)
            vrow.addWidget(newv)
            f.addRow("Volume", vrow)
            on_text(sval, lambda v: self.set_field("start volume", ["start", "name"], v))
            by = QComboBox()
            for k, lab in (("mid", "middle of all players"), ("either", "either player"), ("both", "both players")):
                by.addItem(lab, k)
            by.setCurrentIndex(["mid", "either", "both"].index(st.get("by", "mid")))
            by.currentIndexChanged.connect(lambda _: self.set_field("start by", ["start", "by"], by.currentData()))
            f.addRow("Triggered by", by)
        elif st.get("type") == "flag":
            sval = combo(ctx["flags"], st.get("name", ""))
            f.addRow("Flag", sval)
            on_text(sval, lambda v: self.set_field("start flag", ["start", "name"], v))
        elif st.get("type") == "cutscene":
            n = QLabel("Starts when a cutscene's shot runs a 'Trigger event' for this objective (Cutscenes panel).")
            n.setWordWrap(True)
            n.setStyleSheet("color:#8a92a3")
            f.addRow(n)
        elif st.get("type") == "jack":
            sval = combo(ctx["groups"], st.get("group", ""))
            f.addRow("Group", sval)
            on_text(sval, lambda v: self.set_field("start group", ["start", "group"], v))
        elif st.get("type") == "level":
            warn = QLabel("Enemies are preloaded when the objective starts. In levels that open with a cinematic, "
                          "start after the intro objective (NIS01) instead: preloading during it crashes the game.")
            warn.setWordWrap(True)
            warn.setStyleSheet("color:#f2b028")
            f.addRow(warn)
        stype.currentIndexChanged.connect(lambda _: self._set_start_type(stype.currentData()))
        power = spin(obj.get("max_attack_power", om.ATTACK_POWER), 0, 100000, 50, 0)
        power.setToolTip("How much the battle's enemies may attack at once (DO_SetMaxAttackPower). Too low and big "
                         "titans keep their distance and never attack. The game uses 100–500 for its first Spike "
                         "fights, 800–2000 for the bigger titans, 15000 for bosses.")
        power.editingFinished.connect(lambda: self.set_field("max attack power", ["max_attack_power"], power.value()))
        f.addRow("Max attack power", power)
        lay.addWidget(g)

        for where in ("on_start", "during", "on_finish"):
            lay.addWidget(self._section(obj, where))
            if where == "during":
                lay.addWidget(self._completion(obj, ctx))

        g = QGroupBox("Options")
        v = QVBoxLayout(g)
        clr = QCheckBox("When finished, remove the DURING enemies still alive")
        clr.setChecked(obj.get("clear_on_finish", True))
        clr.toggled.connect(lambda b: self.set_field("clear on finish", ["clear_on_finish"], b))
        v.addWidget(clr)
        rep = QCheckBox("Repeat (start again after finishing)")
        rep.setChecked(obj.get("repeat", False))
        rep.toggled.connect(lambda b: self.set_field("repeat", ["repeat"], b))
        v.addWidget(rep)
        prev = QPushButton("Show generated script steps")
        prev.clicked.connect(self.preview)
        v.addWidget(prev)
        lay.addWidget(g)
        set_scroll_widget(self.form_scroll, w)

    def _section(self, obj, where):
        g = QGroupBox(SECTION_TITLES[where])
        v = QVBoxLayout(g)
        acts = editops.action_list(json.loads(json.dumps(obj)), where)
        if where == "during":
            d = obj.get("during") or {}
            row = QHBoxLayout()
            rep = QComboBox()
            rep.addItem("Repeat when its enemies are all defeated", "cleared")
            rep.addItem("Repeat every N seconds", "seconds")
            rep.setCurrentIndex(0 if d.get("repeat", "cleared") == "cleared" else 1)
            rep.currentIndexChanged.connect(lambda _: self.set_field("during repeat", ["during", "repeat"],
                                                                     rep.currentData(), True))
            secs = spin(d.get("seconds", 2), 0.5, 3600, 0.5)
            secs.setToolTip("Pause before the next wave / interval between repeats.")
            secs.editingFinished.connect(lambda: self.set_field("during seconds", ["during", "seconds"], secs.value()))
            row.addWidget(rep, 1)
            row.addWidget(QLabel("s"))
            row.addWidget(secs)
            v.addLayout(row)
            hint = QLabel("Spawns here = infinite spawner: they come back for as long as the objective is active.")
            hint.setWordWrap(True)
            hint.setStyleSheet("color:#8a92a3")
            v.addWidget(hint)
        lst = QListWidget()
        lst.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        for i, a in enumerate(acts):
            it = QListWidgetItem(describe(a))
            it.setData(Qt.ItemDataRole.UserRole, i)
            lst.addItem(it)
        lst.setFixedHeight(max(46, min(8, len(acts) + 1) * 22))
        lst.itemDoubleClicked.connect(lambda it: self.edit_action(where, it.data(Qt.ItemDataRole.UserRole)))
        lst.itemClicked.connect(lambda it: self._focus_action(obj, where, it.data(Qt.ItemDataRole.UserRole)))
        v.addWidget(lst)
        row = QHBoxLayout()
        en = QPushButton("+ Enemy")
        en.clicked.connect(lambda: self.add_enemy(where))
        row.addWidget(en)
        ab = QPushButton("+ Action ▾")
        m = QMenu(ab)
        for t, lab in ACTION_TYPES:
            if t != "spawn":
                m.addAction(lab, lambda t=t: self.add_action(where, t))
        ab.setMenu(m)
        row.addWidget(ab)

        def sel():
            it = lst.currentItem()
            return it.data(Qt.ItemDataRole.UserRole) if it else None
        for text, fn in (("Edit", lambda: sel() is not None and self.edit_action(where, sel())),
                         ("▲", lambda: sel() is not None and self.move_action(where, sel(), -1)),
                         ("▼", lambda: sel() is not None and self.move_action(where, sel(), 1)),
                         ("Remove", lambda: sel() is not None and self.remove_action(where, sel()))):
            b = QPushButton(text)
            if len(text) == 1:
                b.setFixedWidth(28)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)
        return g

    def _completion(self, obj, ctx):
        g = QGroupBox("Completes when")
        f = QFormLayout(g)
        comp = obj.get("complete") or {"type": "none"}
        ct = QComboBox()
        for k, lab in COMPLETE_TYPES:
            ct.addItem(lab, k)
        ct.setCurrentIndex([k for k, _ in COMPLETE_TYPES].index(comp.get("type", "none")))
        ct.currentIndexChanged.connect(lambda _: self._set_complete_type(ct.currentData()))
        f.addRow(ct)
        self.stuck_note = QLabel()
        self.stuck_note.setWordWrap(True)
        self.stuck_note.setStyleSheet("color:#f2b028")
        f.addRow(self.stuck_note)
        self._show_stuck()
        t = comp.get("type")
        if t == "defeat":
            grp = combo(ctx["groups"], comp.get("group", ""))
            on_text(grp, lambda v: self.set_field("complete group", ["complete", "group"], v))
            f.addRow("Group", grp)
            cnt = QSpinBox()
            cnt.setRange(0, 9999)
            cnt.setValue(int(comp.get("count", 0)))
            cnt.setSpecialValueText("all of them")
            cnt.editingFinished.connect(lambda: self.set_field("complete count", ["complete", "count"], cnt.value()))
            f.addRow("How many", cnt)
            hint = QLabel("Group spawned only in On start: finishes when that many are gone. Group that respawns "
                          "in During: kills are counted with the game's per-species death statistics.")
            hint.setWordWrap(True)
            hint.setStyleSheet("color:#8a92a3")
            f.addRow(hint)
        elif t == "destroy":
            grp = combo([""] + ctx["object_groups"], comp.get("group") or "")
            grp.setToolTip("Count every object in this group (Groups panel), plus any objects listed below.")
            on_text(grp, lambda v: self.set_field("complete group", ["complete", "group"], v or None))
            f.addRow("Group", grp)
            props = QListWidget()
            for p in comp.get("props", []):
                props.addItem(p)
            props.setFixedHeight(max(46, min(6, len(comp.get("props", [])) + 1) * 22))
            f.addRow("Objects", props)
            row = QHBoxLayout()
            pick = combo(ctx["props"], "")
            addb = QPushButton("Add")
            addb.clicked.connect(lambda: self._add_prop(pick.currentText()))
            selb = QPushButton("Add selected in view")
            selb.clicked.connect(self._add_selected_prop)
            rem = QPushButton("Remove")
            rem.clicked.connect(lambda: props.currentItem() and self._remove_prop(props.currentItem().text()))
            row.addWidget(pick, 1)
            row.addWidget(addb)
            f.addRow(row)
            row2 = QHBoxLayout()
            row2.addWidget(selb)
            row2.addWidget(rem)
            f.addRow(row2)
            cnt = QSpinBox()
            cnt.setRange(0, 9999)
            cnt.setValue(int(comp.get("count", 0)))
            cnt.setSpecialValueText("all of them")
            cnt.editingFinished.connect(lambda: self.set_field("complete count", ["complete", "count"], cnt.value()))
            f.addRow("How many", cnt)
            state = combo(["broken", "break1", "open", "destroyed"], comp.get("state", "broken"))
            state.setToolTip("State prop state that counts as destroyed (crates/machines: broken; some breakables: break1).")
            on_text(state, lambda v: self.set_field("complete state", ["complete", "state"], v))
            f.addRow("State", state)
        elif t == "time":
            secs = spin(comp.get("seconds", 30), 0.5, 36000, 1)
            secs.editingFinished.connect(lambda: self.set_field("complete time", ["complete", "seconds"], secs.value()))
            f.addRow("Seconds", secs)
        return g

    def _focus_action(self, obj, where, i):
        key = f"cobj|{obj['uid']}|{where}|{i}"
        if key in self.win.objects:
            self.win.select(key)

    def _rename(self, new):
        new = re.sub(r"[^A-Za-z0-9_]", "_", new.strip())
        obj = self.current()
        if not new or obj is None or new == obj["name"]:
            return
        if new in self.context()["objectives"]:
            QMessageBox.warning(self, "Objectives", f"An objective called {new} already exists in this level.")
            self.build_form()
            return
        old = obj["name"]

        def fn(o, L):
            o["name"] = new
            for a in om.all_actions(o):       # keep its own default group/locator names in step
                for k in ("group", "locator"):
                    if isinstance(a.get(k), str) and a[k].startswith(old + "_"):
                        a[k] = new + a[k][len(old):]
            c = o.get("complete") or {}
            if isinstance(c.get("group"), str) and c["group"].startswith(old + "_"):
                c["group"] = new + c["group"][len(old):]
        self.edit(f"rename objective {old}", fn)

    def _new_start_volume(self):
        obj = self.current()
        if obj is None:
            return
        uid = obj["uid"]
        name = self.win.add_volume(f"{obj['name']}_Volume")
        self.cur = uid
        self.set_field("start volume", ["start", "name"], name, True)

    def _set_start_type(self, t):
        st = {"type": t}
        if t == "objective":
            st["name"] = (self.default_start() or {}).get("name", "SpawnPlayer")
        elif t == "volume":
            st.update(name=(self.level_info()["volumes"] or [""])[0], by="mid")
        elif t == "flag":
            st.update(name="", value=True)
        elif t == "jack":
            st["group"] = ""
        self.set_field("start type", ["start"], st, True)

    def _set_complete_type(self, t):
        obj = self.current()
        groups = [a["group"] for a in om.spawns(obj)] if obj else []
        c = {"type": t}
        if t == "defeat":
            c.update(group=groups[0] if groups else f"{obj['name']}_Enemies", count=0)
        elif t == "destroy":
            c.update(props=[], group=None, count=0, state="broken")
        elif t == "time":
            c["seconds"] = 30.0
        self.set_field("completion type", ["complete"], c, True)

    def _add_prop(self, name):
        name = name.strip()
        if not name:
            return

        def fn(o, L):
            c = o.setdefault("complete", {"type": "destroy"})
            if name in c.setdefault("props", []):
                return False
            c["props"].append(name)
        self.edit(f"add {name} to destroy list", fn)

    def _remove_prop(self, name):
        def fn(o, L):
            c = o.get("complete") or {}
            if name not in c.get("props", []):
                return False
            c["props"].remove(name)
        self.edit(f"remove {name} from destroy list", fn)

    def _add_selected_prop(self):
        o = self.win.selected_object()
        if o is None or o["kind"] != "prop":
            QMessageBox.information(self, "Objectives", "Select a prop (crate, gate, machine…) in the 3D view first.")
            return
        self._add_prop(o["name"])

    def preview(self):
        obj = self.current()
        if obj is None:
            return
        compiled, warns = om.compile_objective(om.resolve_groups(obj, self.win.ledits().get("groups", {})),
                                               self.win.level)
        lines = []
        for name, steps in compiled:
            lines.append(f"{name}")
            for m, args in steps:
                lines.append("    " + m + " " + ", ".join(f"<{a[1]}>" if isinstance(a, tuple) else repr(a) for a in args))
        lines += [f"warning: {w}" for w in warns]
        d = QDialog(self)
        d.setWindowTitle(f"{obj['name']} — generated objective script")
        v = QVBoxLayout(d)
        from PySide6.QtWidgets import QPlainTextEdit
        from PySide6.QtGui import QFont
        t = QPlainTextEdit("\n".join(lines), readOnly=True)
        t.setFont(QFont("Consolas", 9))
        v.addWidget(t)
        d.resize(760, 520)
        d.exec()
