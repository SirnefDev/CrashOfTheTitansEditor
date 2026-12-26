"""The Custom Titan window's Main Settings tab: the titan's main stats, what it blocks, its scale, its speed, its physics body, its
hurtboxes and the stars over its head."""
import copy

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QWidget

from cotlib import blocking, titans, titansize
from .titantimeline import axis_spin, check, row, set_value, spin

TITLE = "Main Settings"
SIGHT = "m_NPCAwarenessBehaviour.aggro_frustum_dist_number"
BODY, HURT, SELECTED = (.35, .65, 1., 1.), (.3, 1., .45, 1.), (1., .95, .2, 1.)
CORE = {"Spine_1": "Body", "Pelvis": "Hips", "Head": "Head"}
LIMB = {"Shoulder": "Upper arm", "Elbow": "Forearm", "Wrist": "Hand", "Hip": "Upper leg", "Knee": "Lower leg",
        "Ankle": "Foot"}


def label(bone):
    limb, _, side = bone.rpartition("_")
    if bone in CORE:
        return f"{CORE[bone]}   ({bone})"
    if limb in LIMB and side in ("L", "R"):
        return f"{'Left' if side == 'L' else 'Right'} {LIMB[limb].lower()}   ({bone})"
    return bone


def fields(studio):
    """{key: field} of the species the titan is based on (reading them runs the game's script, so they are kept)."""
    gd = studio.gd
    if not hasattr(gd, "_strong_fields"):
        gd._strong_fields = {f"{f['behaviour']}.{f['field']}": f
                             for f in titans.field_map(gd.read(titans.SCRIPT), "Characters:Spike")}
    return gd._strong_fields


def group(form, title):
    box = QGroupBox(title)
    f = QFormLayout(box)
    f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.addRow(box)
    return f


def hint(text):
    w = QLabel(text)
    w.setWordWrap(True)
    w.setStyleSheet("color:#8a92a3")
    return w


class MainSettings:
    def __init__(self, studio, form):
        self.studio, self.cfg = studio, studio.cfg
        self.part = None                # the hurtbox bone being edited
        self.stats(group(form, "Main stats"))
        self.blocking(group(form, "Blocking"))
        self.scale(group(form, "Scale"))
        self.movement(group(form, "Movement"))
        self.body(group(form, "Physics body"))
        self.hurtboxes(group(form, "Hurtboxes  (where the titan can be hit)"))
        self.stars(group(form, "Stars over its head"))
        self.refresh()

    # -- stats ------------------------------------------------------------------------------------
    def stats(self, f):
        from .titanpanel import KEY_STATS, titan_fmt
        own, known = self.studio.stats, fields(self.studio)
        self.stat_boxes = {}
        for key, name in KEY_STATS:
            if key not in known:
                continue
            original = float(known[key]["value"])
            w = QDoubleSpinBox()
            w.setKeyboardTracking(False)
            w.setRange(-1e7, 1e7)
            w.setDecimals(3)
            w.setValue(float(own.get(key, original)))
            note = QLabel(f"original {titan_fmt(original)}")

            def mark(key=key, note=note):
                note.setStyleSheet("color:#f28c28" if key in own else "color:#8a92a3")

            def change(value, key=key, original=original, mark=mark):
                if abs(value - original) < 1e-3:
                    own.pop(key, None)
                else:
                    own[key] = float(value)
                mark()
                if key == blocking.SHIELD:
                    self.show_blocks()
            mark()
            w.valueChanged.connect(change)
            line = QHBoxLayout()
            line.addWidget(w, 1)
            line.addWidget(note)
            f.addRow(name, line)
            self.stat_boxes[key] = w
        self.sight_note = hint("Sight distance isn't used while a Behavior graph controls the titan: its Radius nodes "
                               "decide how far it notices Crash.")
        f.addRow(self.sight_note)

    # -- blocking ---------------------------------------------------------------------------------
    def blocking(self, f):
        """Two strengths, each with the attacks it stops in words."""
        f.addRow(hint("Every attack has a strength. The titan blocks attacks up to the number you set; stronger ones hit it."))
        self.block_boxes, self.block_marks, self.block_notes = {}, {}, {}
        for key, name, original, tip in (
                ("passive_block", "Passive block", blocking.PASSIVE, "What bounces off all the time, without guarding, also "
                 "while Crash rides it. The game's Spike has 0, Scorporilla 4 (Crash's punches bounce off), Uka Uka 15."),
                ("guard_block", "Guard block value", blocking.GUARD, "What bounces off while it holds its guard up, by itself "
                 "or with Crash riding it. The game's Spike has 65, Scorporilla 75, Uka Uka 85.")):
            w = spin(self.cfg[key], 0, blocking.LIMIT, lambda v, k=key: self.set_block(k, v))
            w.setToolTip(f"{tip}\n\nAttack strengths in the game:\n{blocking.table()}")
            line = QHBoxLayout()
            line.addWidget(w, 1)
            mark = QLabel(f"original {original}")
            line.addWidget(mark)
            f.addRow(name, line)
            self.block_boxes[key], self.block_marks[key], self.block_notes[key] = w, (mark, original), hint("")
            f.addRow(self.block_notes[key])
        self.show_blocks()

    def set_block(self, key, value):
        self.cfg[key] = int(value)
        self.show_blocks()

    def show_blocks(self):
        if not hasattr(self, "block_notes"):
            return                      # the stats come first
        passive, guard = blocking.values(self.cfg)
        shield = self.stat_boxes[blocking.SHIELD].value() if blocking.SHIELD in self.stat_boxes else 1.
        for key, value in (("passive_block", passive), ("guard_block", max(passive, guard))):
            blocked, through = blocking.describe(value)
            text = f"Blocks {blocked or 'nothing'}."
            text += f" The first to get through: {through}." if through else " No attack of the game gets through."
            if key == "guard_block" and guard < passive:
                text += f" The passive block is higher, so {passive} counts while guarding too."
            if key == "passive_block" and value >= blocking.CRASH:
                text += " Crash can't hurt or stun it on foot, so he can't jack it either."
            if 0 <= shield < 1:
                text = "Blocks nothing: the main stat \"Block strength (shield)\" has to be at least 1."
            self.block_notes[key].setText(text)
            mark, original = self.block_marks[key]
            mark.setStyleSheet("color:#f28c28" if self.cfg[key] != original else "color:#8a92a3")

    # -- scale ------------------------------------------------------------------------------------
    def scale(self, f):
        low, high = titansize.SCALES
        self.scale_box = spin(titansize.scale_of(self.cfg), low, high, self.set_scale, .05, 3)
        self.scale_box.setSuffix(" ×")
        self.scale_box.setToolTip("Scales the model, its bones and its animations. 1 = the size it was imported in; the "
                                  "imported model itself is kept, so you can always go back.")
        f.addRow("Titan scale", self.scale_box)
        self.tall = QLabel()
        f.addRow("Height", self.tall)
        self.attached = check("Attacks, effects and mounts scale along", True, lambda on: None)
        self.attached.setToolTip("Hitboxes, beams, flames, blasts, effects, launch points, Move keys, the mask and Crash's "
                                 "seat keep their place and size on the titan. Damage and timing stay the same. Ground "
                                 "trails and ground radiuses keep their own size.")
        f.addRow(self.attached)

    def set_scale(self, value):
        studio = self.studio
        old = titansize.scale_of(self.cfg)
        titansize.rescale(self.cfg, studio.model, value, self.attached.isChecked())
        if titansize.scale_of(self.cfg) == old:
            return
        studio.preview.centre()
        studio.preview.distance = max(studio.preview.distance, 8.5 * studio.preview.size)      # keep it in view
        studio.stale = True             # the other tabs' fields show the values from before
        self.refresh()

    # -- movement ---------------------------------------------------------------------------------
    def movement(self, f):
        self.walk_speed = spin(titansize.walk_speed(self.cfg), *titansize.WALK_SPEEDS, self.set_speed, .5, 2)
        self.walk_speed.setSuffix(" units/s")
        self.walk_speed.setToolTip("Top speed: with the stick pushed all the way while Crash rides it, and when it moves by "
                                   "itself. The game's titans run at 11 to 15. Walking while blocking has its own speed in "
                                   "the Guard tab.")
        line = QHBoxLayout()
        line.addWidget(self.walk_speed, 1)
        self.speed_note = QLabel(f"original {titansize.WALK_SPEED:g}")
        line.addWidget(self.speed_note)
        f.addRow("Walk speed", line)
        self.gait = hint("")
        f.addRow(self.gait)

    def set_speed(self, value):
        self.cfg["walk_speed"] = float(value)
        self.show_speed()

    def show_speed(self):
        clip, pace = titansize.gait(self.cfg)
        self.gait.setText(f"At this speed it uses its {clip} clip at {pace:.0%} pace. The scale doesn't change the speed: a "
                          "bigger titan takes longer, slower steps.")
        own = titansize.walk_speed(self.cfg) != titansize.WALK_SPEED
        self.speed_note.setStyleSheet("color:#f28c28" if own else "color:#8a92a3")

    # -- physics body -----------------------------------------------------------------------------
    def body(self, f):
        self.body_mode = QComboBox()
        self.body_mode.addItems(titansize.BODY_MODES)
        self.body_mode.setCurrentText(self.cfg["body"]["mode"])
        self.body_mode.setToolTip("What walls, floors and other characters bump into.\n"
                                  "Fit to the model: measured from its idle pose, without the arms.\n"
                                  "Spike's size: the game's Spike, times the titan's scale.\n"
                                  "Custom: your own numbers.")
        self.body_mode.currentTextChanged.connect(self.set_body)
        f.addRow("Size", self.body_mode)
        self.body_boxes = {}
        for key, name, low, tip in (
                ("height", "Height", .2, "From the ground to the top of the body."),
                ("width", "Width", .2, "Across. A body wider than a passage gets stuck in it."),
                ("forward", "Forward", -20., "Moves the body towards the titan's front (minus: its back).")):
            w = spin(self.cfg["body"][key], low, 40., lambda v, k=key: self.set_body_value(k, v), .1, 2)
            w.setSuffix(" units")
            w.setToolTip(tip)
            f.addRow(name, w)
            self.body_boxes[key] = w

    def set_body(self, mode):
        own = self.cfg["body"]
        if mode == titansize.CUSTOM:
            own.update(titansize.body(self.cfg, self.studio.model))     # start from what it was
        own["mode"] = mode
        self.refresh()

    def set_body_value(self, key, value):
        self.cfg["body"][key] = float(value)
        self.refresh()

    # -- hurtboxes --------------------------------------------------------------------------------
    def hurtboxes(self, f):
        hurt = self.cfg["hurtboxes"]
        self.hurt_mode = QComboBox()
        self.hurt_mode.addItems(titansize.HURT_MODES)
        self.hurt_mode.setCurrentText(hurt["mode"])
        self.hurt_mode.setToolTip("Fit to the model: a shape around every body part, measured from the mesh.\n"
                                  "Spike's size: the game's Spike's shapes on your bones, times the titan's scale. "
                                  "Its head has none.")
        self.hurt_mode.currentTextChanged.connect(self.set_hurt)
        f.addRow("Shapes", self.hurt_mode)
        self.hurt_size = spin(hurt["size"], .1, 5., self.set_size, .05, 2)
        self.hurt_size.setSuffix(" ×")
        self.hurt_size.setToolTip("All hurtboxes bigger or smaller at once.")
        f.addRow("Size of all", self.hurt_size)
        self.parts = QComboBox()
        self.parts.setToolTip("The body part to adjust by itself. It is yellow in the preview.")
        self.parts.currentIndexChanged.connect(self.pick)
        f.addRow("Body part", self.parts)
        self.can_hit = check("Can be hit there", True, lambda on: self.set_part("on", bool(on)))
        f.addRow(self.can_hit)
        self.length = spin(1., .1, 10., lambda v: self.set_part("length", v), .05, 2)
        self.width = spin(1., .1, 10., lambda v: self.set_part("width", v), .05, 2)
        for w, text in ((self.length, "Length "), (self.width, "Thickness ")):
            w.setPrefix(text)
            w.setSuffix(" ×")
        f.addRow("Part size", row(self.length, self.width))
        self.offset = [axis_spin(0., -50, 50, lambda v, i=i: self.set_offset(i, v), 2) for i in range(3)]
        for w, axis in zip(self.offset, "XYZ"):
            w.setPrefix(axis + "  ")
            w.setToolTip("Along the titan's own axes: X side, Y up, Z back.")
        f.addRow("Part offset", row(*self.offset))
        reset = QPushButton("Reset this part")
        reset.setAutoDefault(False)
        reset.clicked.connect(self.reset)
        self.reset_button = reset
        f.addRow(reset)

    def set_hurt(self, mode):
        self.cfg["hurtboxes"]["mode"] = mode
        self.refresh()

    def set_size(self, value):
        self.cfg["hurtboxes"]["size"] = float(value)
        self.refresh()

    def pick(self, index):
        self.part = self.parts.itemData(index) if index >= 0 else None
        self.show_part()

    def set_part(self, key, value):
        if self.part is None:
            return
        own = titansize.part(self.cfg, self.part)
        own[key] = value
        if own == titansize.PART:
            self.cfg["hurtboxes"]["parts"].pop(self.part, None)
        else:
            self.cfg["hurtboxes"]["parts"][self.part] = own
        self.show_part()

    def set_offset(self, i, value):
        if self.part is not None:
            offset = list(titansize.part(self.cfg, self.part)["offset"])
            offset[i] = float(value)
            self.set_part("offset", offset)

    def reset(self):
        self.cfg["hurtboxes"]["parts"].pop(self.part, None)
        self.show_part()

    # -- stars ------------------------------------------------------------------------------------
    def stars(self, f):
        """The row that fills up while the titan is hit, and the ring while it is stunned."""
        self.star_boxes = {}
        for title, size, height, tip in (
                ("While it is hit", "row_size", "row_height", "The row of stars that fills up as the titan is hit. The game "
                 "puts it on top of the physics body."),
                ("While stunned", "size", "height", "The ring of stars over the titan while it is stunned and can be jacked. "
                 "1 and 0 = in proportion to the physics body, like the game's Spike.")):
            for key, limits, step, prefix, suffix in ((size, titansize.STAR_SIZES, .05, "Size  ", " ×"),
                                                      (height, titansize.STAR_HEIGHTS, .1, "Up / down  ", " units")):
                w = spin(self.cfg["stars"][key], *limits, lambda v, key=key: self.set_star(key, v), step, 2)
                w.setPrefix(prefix)
                w.setSuffix(suffix)
                w.setToolTip(tip)
                self.star_boxes[key] = w
            f.addRow(title, row(self.star_boxes[size], self.star_boxes[height]))
        self.star_note = hint("")
        f.addRow(self.star_note)
        self.dazed = check("Show the stunned pose and its stars in the preview", False, lambda on: self.show_pose())
        f.addRow(self.dazed)

    def star_place(self):
        """What the preview shows, as in the game: ("ring", units above the ground, size) or ("row", units above the
        ground, height, width)."""
        height = titansize.body(self.cfg, self.studio.model)["height"]
        return (("ring", *titansize.stars(self.cfg, height)) if self.dazed.isChecked() else
                ("row", *titansize.row_place(self.cfg, height)))

    def set_star(self, key, value):
        self.cfg["stars"][key] = float(value)
        self.show_stars()
        self.dazed.setChecked(not key.startswith("row"))        # show the stars being changed
        self.studio.preview.update()

    def show_stars(self):
        for key, w in self.star_boxes.items():
            set_value(w, self.cfg["stars"][key])
        body = titansize.body(self.cfg, self.studio.model)["height"]
        (ring, _), (line, _, wide) = titansize.stars(self.cfg, body), titansize.row_place(self.cfg, body)
        self.star_note.setText(f"The row is {line:.1f} units above the ground and {wide:.1f} wide, the ring {ring:.1f} above "
                               "the ground. Both follow the physics body's height, so they move with the titan's scale.")

    def show_pose(self):
        action = "Stunned" if self.dazed.isChecked() else "Idle"
        self.studio.watch(self.cfg["actions"][action], action)

    # -- fields -----------------------------------------------------------------------------------
    def show_part(self):
        own = titansize.part(self.cfg, self.part) if self.part else copy.deepcopy(titansize.PART)
        self.can_hit.blockSignals(True)
        self.can_hit.setChecked(own["on"])
        self.can_hit.blockSignals(False)
        set_value(self.length, own["length"])
        set_value(self.width, own["width"])
        for w, v in zip(self.offset, own["offset"]):
            set_value(w, v)
        for w in (self.length, self.width, *self.offset):
            w.setEnabled(bool(self.part) and own["on"])
        self.can_hit.setEnabled(bool(self.part))
        self.reset_button.setEnabled(own != titansize.PART)
        self.studio.preview.update()

    def refresh(self):
        """Show what the settings come to on this model."""
        cfg, model = self.cfg, self.studio.model
        shape = titansize.body(cfg, model)
        custom = cfg["body"]["mode"] == titansize.CUSTOM
        for key, w in self.body_boxes.items():
            set_value(w, shape[key])
            w.setEnabled(custom)
        tall = titansize.measure(model, cfg["actions"]["Idle"])[0]["height"]
        self.tall.setText(f"{tall:.1f} units in its idle pose   ·   Crash is about {titansize.CRASH:g}, Spike 3, "
                          "Scorporilla 5, Yuktopus 6.5")
        self.tall.setWordWrap(True)
        self.show_speed()
        self.show_stars()
        self.sight_note.setVisible(bool(cfg.get("behavior_on")))
        self.stat_boxes[SIGHT].setEnabled(not cfg.get("behavior_on"))
        bones = [p["joint"] for p in titansize.pieces(cfg, model, titansize.spike_volumes(self.studio.gd))]
        if [self.parts.itemData(i) for i in range(self.parts.count())] != bones:
            self.parts.blockSignals(True)
            self.parts.clear()
            for bone in bones:
                self.parts.addItem(label(bone), bone)
            self.parts.setCurrentIndex(bones.index(self.part) if self.part in bones else 0 if bones else -1)
            self.parts.blockSignals(False)
            self.part = self.parts.currentData()
        self.show_part()


def outlines(studio, pose):
    """[(matrix, colour, "sphere" | "tube")] for the preview: the physics body and the hurtboxes, in titan space."""
    cfg, model = studio.cfg, studio.model
    b = titansize.body(cfg, model)
    m = np.diag([b["width"] / 2, b["height"] / 2, b["width"] / 2, 1.])
    m[:3, 3] = 0, b["height"] / 2, -b["forward"]
    out = [(m, BODY, "sphere")]
    for p in titansize.pieces(cfg, model, titansize.spike_volumes(studio.gd)):
        if p["on"]:
            m = np.eye(4)
            m[:3, :3] = p["axes"].T * [p["length"], p["width"], p["width"]]
            m[:3, 3] = p["center"]
            out.append((pose[model.names.index(p["joint"])] @ m,
                        SELECTED if p["joint"] == studio.main.part else HURT, "sphere" if p.get("sphere") else "tube"))
    return sorted(out, key=lambda o: o[1] == SELECTED)
