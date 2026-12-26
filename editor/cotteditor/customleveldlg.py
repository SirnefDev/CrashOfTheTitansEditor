"""Level > New Custom Level… / Custom Level Settings…: a 3D model (OBJ / glTF / GLB) that becomes a new playable level."""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QSpinBox,
                               QGroupBox, QInputDialog, QListWidget,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from cotlib import customlevel, lighting, modelimport, music as musicmod, songs as songsmod

from .colorbtn import ColorButton

_CUES = {}                       # level -> its music set's cues (read once)


def music_cues(gd, level):
    """Cue names of a chapter's music set (from sound1.rcf)."""
    if level not in _CUES:
        try:
            m = musicmod.level_music(gd.read_archive_original("sound1.rcf", customlevel.music_path(level)), level)
            _CUES[level] = m.cues() if m else []
        except Exception:  # noqa: BLE001
            _CUES[level] = []
    return _CUES[level]

MODEL_FILTER = "3D models (*.obj *.gltf *.glb);;Wavefront OBJ (*.obj);;glTF (*.gltf *.glb)"


class CustomLevelDialog(QDialog):
    """Edits a custom level spec {"name", "model", "scale", "spawn"}. After exec(): .result_spec (a new spec), or
    .removed = True when the user removed the custom level."""

    def __init__(self, parent, spec=None):
        super().__init__(parent)
        self.setWindowTitle("Custom Level")
        self.spec = dict(spec or {})
        self.result_spec, self.removed = None, False
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Turns a 3D model into a playable level. Everything in the model gets collision, so Crash can "
            "walk on floors and is stopped by walls. Textures come from the model's materials.\n"
            "Name parts (object or material) starting with nocol to draw them without collision (detail, "
            "grass, far scenery), or with colonly for collision that isn't drawn (a simple floor and walls). "
            "A big model is split into several rooms automatically. Add more models to the level with "
            "Add > Import Model….\n\n"
            "It becomes a new level of its own (Custom_<Name> in the level list; a project can have several). "
            "Models are read as Y-up, right-handed (Blender's glTF/OBJ export defaults); 1 unit = about 1 metre, "
            "Crash is about 1.5 units tall.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.name = QLineEdit(self.spec.get("name", "My Level"))
        self.name.setToolTip("The level's name in the editor and in the files (Custom_<Name>)")
        form.addRow("Name", self.name)
        self.title = QLineEdit(self.spec.get("title", ""))
        self.title.setPlaceholderText("same as the name")
        self.title.setToolTip("The level's title on the card shown while it loads (big line)")
        form.addRow("Title (in game)", self.title)
        self.top_line = QLineEdit(self.spec.get("top_line", customlevel.TOP_LINE))
        self.top_line.setToolTip("The small line above the title (the story levels say EPISODE 1, ...)")
        form.addRow("Line above it", self.top_line)
        row = QHBoxLayout()
        self.model = QLineEdit(self.spec.get("model", ""))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.model, 1)
        row.addWidget(browse)
        form.addRow("Model file", row)
        self.scale = QDoubleSpinBox()
        self.scale.setRange(0.001, 1000.0)
        self.scale.setDecimals(3)
        self.scale.setValue(float(self.spec.get("scale", 1.0)))
        self.scale.setToolTip("Multiplies the model's size (e.g. 0.01 for a model made in centimetres)")
        form.addRow("Scale", self.scale)
        self.music = QComboBox()
        for lv in customlevel.MUSIC_LEVELS:
            self.music.addItem(lv, lv)
        self.music.setCurrentIndex(max(0, self.music.findData(self.spec.get("music", customlevel.MUSIC_FROM))))
        self.music.setToolTip("The level's music: a copy of this chapter's music set (its cues can be played by "
                              "objectives; the end and game over use it too)")
        form.addRow("Music from", self.music)
        # songs: your own music files (WAV, Ogg, MP3, FLAC...), each a cue of the level's music
        self._songs = [dict(s) for s in self.spec.get("songs", [])]
        self.song_list = QListWidget()
        self.song_list.setMaximumHeight(72)
        self.song_list.setToolTip("Your own music for this level. Each song can be the start music, and objectives "
                                  "can play it (Objectives > Play music > this level > cue_cott_<song>). It loops.")
        srow = QVBoxLayout()
        srow.addWidget(self.song_list)
        sb = QHBoxLayout()
        for text, fn in (("Add song…", self._add_song), ("Rename", self._rename_song), ("Remove", self._remove_song)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            sb.addWidget(b)
        sb.addStretch(1)
        srow.addLayout(sb)
        form.addRow("Songs", srow)
        self.start_music = QComboBox()
        self.start_music.setToolTip("What plays when the level begins: a cue of the music set above, one of your "
                                    "songs, or any chapter's music (copied into this level)")
        form.addRow("Start music", self.start_music)
        self._want_cue = self.spec.get("music_cue", "cue_start")
        self.music.currentIndexChanged.connect(lambda _i: self._fill_start())
        self.start_music.currentIndexChanged.connect(
            lambda _i: setattr(self, "_want_cue", self.start_music.currentData() if self.start_music.count() else self._want_cue))
        self._refresh_songs()
        self.sky = QComboBox()
        for lv in customlevel.SKY_LEVELS:
            self.sky.addItem(lv + ("  (default)" if lv == customlevel.SKY_DEFAULT else ""), lv)
        self.sky.setCurrentIndex(max(0, self.sky.findData(self.spec.get("sky", customlevel.SKY_DEFAULT))))
        self.sky.setToolTip("The level's sky: a copy of this level's own sky (unless a sky image is set below)")
        form.addRow("Sky from", self.sky)
        row = QHBoxLayout()
        self.sky_image = QLineEdit(self.spec.get("sky_image", ""))
        self.sky_image.setPlaceholderText("none: the sky above")
        self.sky_image.setToolTip("Your own sky: a panorama image (2:1 equirectangular, e.g. 2048 x 1024; PNG, JPG...). "
                                  "Its middle faces the way the level starts")
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse_sky)
        clr = QPushButton("Clear")
        clr.clicked.connect(lambda: self.sky_image.setText(""))
        row.addWidget(self.sky_image, 1)
        row.addWidget(b)
        row.addWidget(clr)
        form.addRow("Sky image", row)
        self.sky_turn = QDoubleSpinBox()
        self.sky_turn.setRange(-360.0, 360.0)
        self.sky_turn.setDecimals(1)
        self.sky_turn.setSuffix("°")
        self.sky_turn.setValue(float(self.spec.get("sky_turn", 0.0)))
        self.sky_turn.setToolTip("Turns the sky image around the level (e.g. to put the sun where you want it)")
        form.addRow("Sky image turn", self.sky_turn)
        row = QHBoxLayout()
        self.picture = QLineEdit(self.spec.get("picture", ""))
        self.picture.setPlaceholderText("none")
        self.picture.setToolTip("The level's picture in the custom levels' chapter select (X on the episode screen), "
                                "shown in a circle like the episodes' pictures: a square image works best")
        pb = QPushButton("Browse…")
        pb.clicked.connect(self._browse_picture)
        pc = QPushButton("Clear")
        pc.clicked.connect(lambda: self.picture.setText(""))
        row.addWidget(self.picture, 1)
        row.addWidget(pb)
        row.addWidget(pc)
        form.addRow("Chapter picture", row)

        def spin(value, tip, special=None):
            sb = QSpinBox()
            sb.setRange(-1 if special else 0, 9999)
            if special:
                sb.setSpecialValueText(special)
            sb.setValue(value)
            sb.setToolTip(tip)
            return sb
        self.minions = spin(int(self.spec.get("minions", customlevel.DEFAULT_MINIONS)),
                            "Results screen: minions (Ratnicians, Koo-alas...) to defeat. 0 = no minion counter")
        form.addRow("Minion Master", self.minions)
        sp = self.spec.get("spybots")
        self.spybots = spin(-1 if sp is None else int(sp),
                            "Results screen: spybots to destroy (StateProps:global:sp_chamberBot props placed in the "
                            "level count when they break). auto = how many are placed", "auto (as many as placed)")
        form.addRow("Spybots", self.spybots)
        self.combo = spin(int(self.spec.get("combo", customlevel.DEFAULT_COMBO)),
                          "Results screen: the combo to reach (the story levels use 15-35)")
        form.addRow("Combo King", self.combo)
        self.respawn = QCheckBox("Put Crash's start on the floor in the middle of the model")
        self.respawn.setChecked(not self.spec.get("spawn"))
        self.respawn.setToolTip("Otherwise the start stays where it is (right-click the level > Set level start here)")
        form.addRow("", self.respawn)
        cols = QHBoxLayout()
        cols.addLayout(form, 3)
        cols.addWidget(self._lighting_box(), 2)
        lay.addLayout(cols)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        check = QPushButton("Check model")
        check.clicked.connect(lambda: self._load(show=True))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.addButton(check, QDialogButtonBox.ButtonRole.ActionRole)
        if spec:
            rm = bb.addButton("Remove custom level", QDialogButtonBox.ButtonRole.DestructiveRole)
            rm.clicked.connect(self._remove)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(560, 0)

    def _browse(self):
        start = os.path.dirname(self.model.text()) if self.model.text() else ""
        path, _ = QFileDialog.getOpenFileName(self, "Choose the level model", start, MODEL_FILTER)
        if path:
            self.model.setText(path)
            if self.name.text() in ("", "My Level"):
                self.name.setText(os.path.splitext(os.path.basename(path))[0])
            self._load(show=True)

    def _load(self, show=False):
        path = self.model.text().strip()
        if not path or not os.path.exists(path):
            QMessageBox.warning(self, "Custom Level", "Choose a model file (.obj, .gltf or .glb).")
            return None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            scene = modelimport.load(path, self.scale.value())
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Custom Level", f"Can't read the model:\n{e}")
            return None
        QApplication.restoreOverrideCursor()
        lo, hi = modelimport.bounds(scene)
        tris = sum(len(m["tris"]) for m in scene["meshes"])
        roles = [modelimport.part_role(m) for m in scene["meshes"]]
        col = sum(len(m["tris"]) for m, r in zip(scene["meshes"], roles) if r != modelimport.NOCOL)
        drawn = sum(len(m["tris"]) for m, r in zip(scene["meshes"], roles) if r != modelimport.COLONLY)
        textured = sum(1 for m in scene["materials"].values() if m.get("image"))
        missing = [m["image_name"] for m in scene["materials"].values() if m.get("image_name") and not m.get("image")]
        size = [round(hi[a] - lo[a], 1) for a in range(3)]
        text = (f"{tris} triangles, {len(scene['meshes'])} parts, {len(scene['materials'])} materials "
                f"({textured} textured). Size {size[0]} × {size[1]} × {size[2]} units.\n"
                f"Drawn: {drawn} triangles. Collision: {col} triangles"
                f" ({roles.count(modelimport.NOCOL)} nocol, {roles.count(modelimport.COLONLY)} colonly parts).")
        from cotlib import roombuild
        n_rooms = max(1, -(-col // roombuild.ROOM_COLLISION), -(-drawn // roombuild.ROOM_DRAWN))
        if n_rooms > 1:
            text += (f"\nBig level: it is split into at least {n_rooms} rooms (one room holds up to "
                     f"{roombuild.ROOM_COLLISION:,} collision triangles); all of them stay loaded.")
        if col == 0:
            text += "\nNothing has collision: Crash would fall through."
        if missing:
            text += f"\nTextures not found next to the model: {', '.join(missing[:5])}"
        if max(size) > 3000 or max(size) < 3:
            text += "\nThat size looks off for a level: check the Scale."
        self.info.setText(text)
        return scene

    def _ok(self):
        scene = self._load()
        if scene is None:
            return
        name = self.name.text().strip() or "My Level"
        spec = {"name": name, "model": os.path.abspath(self.model.text().strip()), "scale": self.scale.value(),
                "music": self.music.currentData(), "music_cue": self.start_music.currentData() or "",
                "title": self.title.text().strip(), "top_line": self.top_line.text().strip(),
                "minions": self.minions.value(), "combo": self.combo.value(),
                "spybots": None if self.spybots.value() < 0 else self.spybots.value(),
                "sky": self.sky.currentData(), "lighting": self._lighting_values()}
        if self._songs:
            missing = [s["file"] for s in self._songs if not os.path.exists(s["file"])]
            if missing:
                QMessageBox.warning(self, "Custom Level", "Song file not found:" + chr(10) + chr(10).join(missing))
                return
            spec["songs"] = [dict(s) for s in self._songs]
        img = self.sky_image.text().strip()
        if img:
            if not os.path.exists(img):
                QMessageBox.warning(self, "Custom Level", f"The sky image wasn't found:\n{img}")
                return
            from PySide6.QtGui import QImageReader
            if not QImageReader(img).canRead():
                QMessageBox.warning(self, "Custom Level", f"Can't read the sky image:\n{img}")
                return
            spec["sky_image"] = os.path.abspath(img)
            spec["sky_turn"] = self.sky_turn.value()
        pic = self.picture.text().strip()
        if pic:
            from PySide6.QtGui import QImageReader
            if not os.path.exists(pic) or not QImageReader(pic).canRead():
                QMessageBox.warning(self, "Custom Level", "Can't read the chapter picture:" + chr(10) + pic)
                return
            spec["picture"] = os.path.abspath(pic)
        same = (self.spec.get("model") == spec["model"] and float(self.spec.get("scale", 1)) == spec["scale"])
        if self.respawn.isChecked() or not self.spec.get("spawn") or not same:
            spec["spawn"] = customlevel.default_spawn(scene)
        else:
            spec["spawn"] = self.spec["spawn"]
        self.result_spec = spec
        self.accept()

    # -- lighting ----------------------------------------------------------------------------------------------
    def _lighting_box(self):
        s = lighting.settings(self.spec.get("lighting"))
        g = QGroupBox("Lighting (baked into the level)")
        f = QFormLayout(g)

        def dspin(value, lo, hi, step, tip, suffix="", decimals=2):
            sb = QDoubleSpinBox()
            sb.setRange(lo, hi)
            sb.setSingleStep(step)
            sb.setDecimals(decimals)
            sb.setSuffix(suffix)
            sb.setValue(float(value))
            sb.setToolTip(tip)
            return sb
        self.sun_yaw = dspin(s["sun_yaw"], -360, 360, 5, "Where the sun is, around the level (0 = towards +Z, "
                                                         "90 = towards +X)", "°", 1)
        f.addRow("Sun direction", self.sun_yaw)
        self.sun_el = dspin(s["sun_elevation"], 1, 90, 5, "How high the sun is (90 = straight above: short shadows; "
                                                          "low = long shadows)", "°", 1)
        f.addRow("Sun height", self.sun_el)
        self.sun_col = ColorButton(s["sun_color"], "Sun colour")
        f.addRow("Sun colour", self.sun_col)
        self.sun_str = dspin(s["sun_strength"], 0, 2, 0.05, "How bright the sunlight is (adds to the ambient light)")
        f.addRow("Sun strength", self.sun_str)
        self.amb_col = ColorButton(s["ambient_color"], "Ambient colour")
        f.addRow("Ambient colour", self.amb_col)
        self.amb_str = dspin(s["ambient_strength"], 0, 2, 0.05, "Light everywhere, also in shadow (sky light)")
        f.addRow("Ambient strength", self.amb_str)
        self.shadows = QCheckBox("Shadows from the sun")
        self.shadows.setChecked(bool(s["shadows"]))
        f.addRow(self.shadows)
        self.shadow_str = dspin(s["shadow_strength"], 0, 1, 0.05, "How dark the shadows are (1 = only ambient light)")
        f.addRow("Shadow darkness", self.shadow_str)
        self.detail = dspin(s["detail"], 0, 20, 0.25, "Shadow detail: the level's triangles are split where the "
                                                       "light changes, down to about a fifth of this size (units). "
                                                       "Smaller = sharper shadows, more triangles; 0 = no splitting")
        f.addRow("Shadow detail", self.detail)
        note = QLabel("The game draws levels with their light baked into the geometry; characters take the "
                      "colour of the ground they stand on. Place light sources with Add > Light.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a92a3")
        f.addRow(note)
        reset = QPushButton("Defaults")
        reset.clicked.connect(self._lighting_defaults)
        f.addRow(reset)
        return g

    def _lighting_values(self):
        return {"sun_yaw": self.sun_yaw.value(), "sun_elevation": self.sun_el.value(), "sun_color": self.sun_col.rgb(),
                "sun_strength": self.sun_str.value(), "ambient_color": self.amb_col.rgb(),
                "ambient_strength": self.amb_str.value(), "shadows": self.shadows.isChecked(),
                "shadow_strength": self.shadow_str.value(), "detail": self.detail.value()}

    def _lighting_defaults(self):
        d = lighting.DEFAULTS
        self.sun_yaw.setValue(d["sun_yaw"])
        self.sun_el.setValue(d["sun_elevation"])
        self.sun_col.set_rgb(d["sun_color"])
        self.sun_str.setValue(d["sun_strength"])
        self.amb_col.set_rgb(d["ambient_color"])
        self.amb_str.setValue(d["ambient_strength"])
        self.shadows.setChecked(d["shadows"])
        self.shadow_str.setValue(d["shadow_strength"])
        self.detail.setValue(d["detail"])

    # -- songs and the start music -------------------------------------------------------------------------
    def _refresh_songs(self):
        self.song_list.clear()
        for sg in self._songs:
            self.song_list.addItem(f"{sg['name']}   ({os.path.basename(sg['file'])})")
        self._fill_start()

    def _add_song(self):
        exts = " ".join(songsmod.FORMATS)
        path, _ = QFileDialog.getOpenFileName(self, "Add a song", "", f"Music ({exts});;All files (*)")
        if not path:
            return
        base = os.path.splitext(os.path.basename(path))[0]
        name, n = base, 2
        taken = {songsmod.slug(s["name"]) for s in self._songs}
        while songsmod.slug(name) in taken:
            name, n = f"{base} {n}", n + 1
        self._songs.append({"name": name, "file": os.path.abspath(path)})
        if self._want_cue == "cue_start" and len(self._songs) == 1:
            self._want_cue = customlevel.SONG_PREFIX + name      # a first song becomes the start music
        self._refresh_songs()

    def _rename_song(self):
        i = self.song_list.currentRow()
        if i < 0:
            return
        old = self._songs[i]["name"]
        name, ok = QInputDialog.getText(self, "Rename song", "Name:", text=old)
        name = name.strip()
        if not ok or not name or name == old:
            return
        if songsmod.slug(name) in {songsmod.slug(s["name"]) for k, s in enumerate(self._songs) if k != i}:
            QMessageBox.warning(self, "Custom Level", "Another song already has that name.")
            return
        self._songs[i]["name"] = name
        if self._want_cue == customlevel.SONG_PREFIX + old:
            self._want_cue = customlevel.SONG_PREFIX + name
        self._refresh_songs()

    def _remove_song(self):
        i = self.song_list.currentRow()
        if i < 0:
            return
        del self._songs[i]
        self._refresh_songs()

    def _fill_start(self):
        """Start music choices: none, the music set's cues, the songs, then every other chapter's cues."""
        want = self._want_cue
        gd = getattr(self.parent(), "gd", None)
        src = self.music.currentData()
        box = self.start_music
        box.blockSignals(True)
        box.clear()
        box.addItem("(no music at the start)", "")
        own = music_cues(gd, src) if gd else ["cue_start"]
        for c in own:
            box.addItem(f"{c}" + ("   (the chapter's start music)" if c == "cue_start" else ""), c)
        for sg in self._songs:
            box.addItem(f"♪ {sg['name']}   (your song)", customlevel.SONG_PREFIX + sg["name"])
        if gd:
            for lv in customlevel.MUSIC_LEVELS:
                if lv != src:
                    for c in music_cues(gd, lv):
                        box.addItem(f"{lv}: {c}", f"{lv}:{c}")
        i = box.findData(want)
        if i < 0 and want and ":" in want and want.split(":", 1)[0] == src:
            i = box.findData(want.split(":", 1)[1])
        box.setCurrentIndex(i if i >= 0 else box.findData("cue_start") if box.findData("cue_start") >= 0 else 0)
        box.blockSignals(False)
        self._want_cue = box.currentData()

    def _browse_picture(self):
        start = os.path.dirname(self.picture.text()) if self.picture.text() else ""
        path, _ = QFileDialog.getOpenFileName(self, "Choose the chapter picture", start,
                                              "Images (*.png *.jpg *.jpeg *.bmp *.tga *.webp);;All files (*)")
        if path:
            self.picture.setText(path)

    def _browse_sky(self):
        start = os.path.dirname(self.sky_image.text()) if self.sky_image.text() else ""
        path, _ = QFileDialog.getOpenFileName(self, "Choose a sky panorama", start,
                                              "Images (*.png *.jpg *.jpeg *.bmp *.tga *.webp);;All files (*)")
        if path:
            self.sky_image.setText(path)

    def _remove(self):
        if QMessageBox.question(self, "Custom Level", "Remove the custom level from this project?\n"
                                "(The model file itself is not touched.)") == QMessageBox.StandardButton.Yes:
            self.removed = True
            self.accept()
