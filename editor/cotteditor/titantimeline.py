"""Timeline editor shared by a combo step, Heavy, Special and the guard attack."""
import copy
from math import ceil
from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QPainter, QColor, QLinearGradient
from PySide6.QtWidgets import (QApplication,QWidget,QHBoxLayout,QFormLayout,QSpinBox,QDoubleSpinBox,
    QLabel,QPushButton,QComboBox,QCheckBox,QColorDialog,QScrollArea,QListWidget,QLineEdit)
from cotlib import blocking, customtitan as ct, actiontracks as tracks, roll, titanparts, titansfx, titanvoice
from . import titanpreview

COLORS = {"Animation":"#75b6ff","Hitbox":"#ffaf62","Projectile":"#8edbd9",
          "Beam":"#fc8caa","Ground Trail":"#b3d674","Ground Radius":"#d9c56b","Growing AoE":"#f2a15a",
          "Flamethrower":"#ff6b4a","VFX":"#c3a2ff","Move":"#6be07a","Sound":"#ffd166",
          tracks.ARMOR:"#e8eef2","Roll":"#ff9ecf"}
RESIZABLE = ("Animation","VFX","Move","Flamethrower","Beam","Hitbox","Roll",tracks.ARMOR)
FLOOR = ("Ground Trail","Ground Radius")


def row(*widgets):
    layout = QHBoxLayout()
    for w in widgets:
        layout.addWidget(w)
    return layout


def picker(labels,selected,change):
    widget = QComboBox()
    widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    widget.setMinimumContentsLength(12)
    widget.addItems(list(labels))
    widget.setCurrentIndex(selected)
    widget.currentIndexChanged.connect(change)
    return widget


class AxisSpin(QDoubleSpinBox):
    """An X / Y / Z position or rotation: arrows and wheel step by 1, with Shift by 0.1."""
    def stepBy(self,steps):
        fine = QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
        self.setSingleStep(.1 if fine else 1.)
        super().stepBy(steps)


def axis_spin(value,low,high,change,decimals=2):
    w = AxisSpin()
    w.setDecimals(decimals)
    w.setKeyboardTracking(False)
    w.setRange(low,high)
    w.setValue(value)
    w.valueChanged.connect(change)
    return w


def spin(value,low,high,change,step=1,decimals=2):
    w = QSpinBox() if step==1 else QDoubleSpinBox()
    if isinstance(w,QDoubleSpinBox):
        w.setDecimals(decimals)
    w.setKeyboardTracking(False)
    w.setRange(low,high)
    w.setSingleStep(step)
    w.setValue(value)
    w.valueChanged.connect(change)
    return w


def check(text,value,change):
    w = QCheckBox(text)
    w.setChecked(value)
    w.toggled.connect(change)
    return w


def searchable(box):
    """A drop-down that filters its entries by any part of what is typed."""
    box.setEditable(True)
    box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    box.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    box.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    return box


def effect_picker(gd,name,change):
    """Every effect of the game (searchable); change(name) when another one is picked."""
    names = sorted(n for n in titanparts.catalogue(gd)[1] if "perma_mask" not in n)
    if name not in names:
        names.append(name)
    return searchable(picker([titanparts.effect_label(gd,n) for n in names],names.index(name),
                             lambda i:change(names[i]) if i>=0 else None))


def tint_buttons(parent,k,changed,label="Particle tint"):
    """The buttons that set and clear k["color"]."""
    tint = QPushButton(label)
    reset = QPushButton("Reset tint")
    def update_color(value):
        if value:
            k["color"] = value
            tint.setText("Tint "+QColor(*value).name())
        else:
            k.pop("color",None)
            tint.setText(label)
        changed()
    def choose():
        color = QColorDialog.getColor(QColor(*k.get("color",[255]*3)),parent)
        if color.isValid():
            update_color(list(color.getRgb()[:3]))
    tint.clicked.connect(choose)
    reset.clicked.connect(lambda:update_color(None))
    if "color" in k:
        update_color(k["color"])
    return row(tint,reset)


def set_value(w,value):
    w.blockSignals(True)
    w.setValue(value)
    w.blockSignals(False)


def kinds(action):
    """The keys a timeline takes: the forced roll only VFX, Hitbox and Sound, Roll only on the Special."""
    if action==roll.ACTION:
        return list(roll.KINDS)
    return [k for k in COLORS if k!="Roll" or action=="Special"]


RUN_ON_TOP = "Running on top (Rhinoroller)"


def rider_controls(studio,f,action):
    """How Crash rides the titan while it rolls (roll.rider): his animation, what he is attached to, his place."""
    part = studio.cfg["roll_rider"][action]
    def show():
        studio.show_rider.setChecked(True)
        studio.preview.update()
    def put(field,value,i=None):
        if i is None:
            part[field] = value
        else:
            part[field][i] = value
        show()

    auto = QPushButton("Automatic")
    auto.setToolTip("Back to the start: he runs above the titan's middle, on top of its rolling body.")
    paste = QPushButton("Copy from Mounts")
    paste.setToolTip("Takes the bone, position and rotation of his normal seat (Mounts tab). His animation stays as it is.")
    f.addRow("Crash while rolling",row(auto,paste))

    sitting = {clip:label for label,clip in titanparts.SEATS.items()}
    names = sorted(titanparts.crash_clips(studio.gd),key=lambda n:(n not in sitting,n.startswith("PTRN_crash_jack_"),n))
    names = [""]+[n for n in names if n!=roll.RIDE]
    clips = QComboBox()
    clips.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    clips.setMinimumContentsLength(12)
    for n in names:
        clips.addItem(f"Sitting · {sitting[n]}" if n in sitting else titanparts.clip_label(n) if n else RUN_ON_TOP,n)
    clips.setEditable(True)
    clips.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    clips.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    clips.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    clips.setToolTip("Any animation of Crash. Type to search. It repeats for the whole roll; clips that travel (dodges, "
                     "attacks) play on the spot.")
    clips.currentIndexChanged.connect(lambda i:i>=0 and put("clip",clips.itemData(i)))
    clips.lineEdit().editingFinished.connect(lambda:clips.setEditText(clips.itemText(clips.currentIndex())))
    f.addRow("    Animation",clips)

    bones = QComboBox()
    bones.addItem("Not attached (on top of the body)","")
    for n in studio.model.names:
        bones.addItem(n,n)
    f.addRow("    Attach to",bones)
    turn = QCheckBox("Turn with the bone")
    turn.setToolTip("On: he spins along with the rolling bone, as if tied to it. Off: he follows its place but stays upright.")
    f.addRow("",turn)

    place = [axis_spin(0.,-100,100,lambda v,i=i:put("offset",v,i)) for i in range(3)]
    for w,label,tip in zip(place,("Side","Height","Forward"),
                           ("Plus: to the titan's right. Minus: to its left.","Plus: higher. Minus: lower.",
                            "Plus: towards the titan's front. Minus: towards its back.")):
        w.setToolTip(tip+" 0 is the automatic spot. Hold Shift for small steps.")
        f.addRow("    "+label,w)
    center,rotation = ([axis_spin(0.,-360,360,lambda v,i=i,k=field:put(k,v,i),3) for i in range(3)]
                       for field in ("center","rotation"))
    for boxes in (center,rotation):
        for w,axis in zip(boxes,"XYZ"):
            w.setPrefix(axis+"  ")
    for w in rotation:
        w.setSuffix("°")
    position = row(*center)
    f.addRow("    Position",position)
    f.addRow("    Rotation",row(*rotation))
    note = QLabel("Only for the roll on this timeline; his seat (Mounts tab) stays as it is.")
    note.setWordWrap(True)
    f.addRow(note)

    def load():
        """The settings into the controls."""
        widgets = (clips,bones,turn,*place,*center,*rotation)
        for w in widgets:
            w.blockSignals(True)
        clips.setCurrentIndex(max(0,clips.findData(part["clip"])))
        bones.setCurrentIndex(max(0,bones.findData(part["joint"])))
        turn.setChecked(part["turn"])
        for boxes,field in ((place,"offset"),(center,"center"),(rotation,"rotation")):
            for w,v in zip(boxes,part[field]):
                w.setValue(v)
        for w in widgets:
            w.blockSignals(False)
        attached = bool(part["joint"])
        f.setRowVisible(turn,attached)
        f.setRowVisible(position,attached)
        for w in place:
            f.setRowVisible(w,not attached)
    def attach(i):
        put("joint",bones.itemData(i))
        load()
    def reset():
        part.update(roll.rider({},action))
        load()
        show()
    def copy_seat():
        seat = studio.cfg["rider"]
        part.update(joint=seat["joint"],center=list(seat["center"]),rotation=list(seat["rotation"]),turn=True)
        load()
        show()
    bones.currentIndexChanged.connect(attach)
    turn.toggled.connect(lambda on:put("turn",on))
    auto.clicked.connect(reset)
    paste.clicked.connect(copy_seat)
    load()
    studio.rider_boxes[action] = dict(auto=auto,paste=paste,clip=clips,joint=bones,turn=turn,offset=place,center=center,
                                      rotation=rotation)


class Timeline(QWidget):
    pitch = 31

    def __init__(self,studio,form,action):
        super().__init__()
        self.studio,self.cfg,self.action = studio,studio.cfg,action
        self.cursor = 0
        self.drag = None
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setMinimumWidth(300)
        self.length = spin(1.,.5,30,self.resize_track,.1)
        self.length.setSuffix(" s")
        self.rows = spin(3,1,100,self.resize_rows)
        form.addRow(row(QLabel("Duration"),self.length,QLabel("Rows"),self.rows,QLabel("30 fps")))
        self.factor = spin(1.,.25,4,lambda _:None,.05)
        self.factor.setSuffix(" ×")
        self.factor.setToolTip("Above 1 plays faster, below 1 slower.")
        retime = QPushButton("Retime whole timeline")
        retime.setToolTip("Speeds up or slows down every key, gap and the duration together, "
                          "so hitboxes and effects stay in step with the animation.")
        retime.clicked.connect(self.retime)
        form.addRow(row(QLabel("Speed"),self.factor,retime))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self)
        self.scroll_area = scroll
        form.addRow(scroll)
        self.add_type = picker(kinds(action),1,lambda _:None)
        add = QPushButton("+ Add at playhead")
        add.clicked.connect(lambda:self.add(self.add_type.currentText()))
        remove = QPushButton("Remove key")
        remove.clicked.connect(self.remove)
        form.addRow(row(self.add_type,add,remove))
        browse = QPushButton("Browse VFX")
        browse.setCheckable(True)
        self.library = QListWidget()
        self.library.setMaximumHeight(108)
        self.library.setDragEnabled(True)
        self.library.setToolTip("Drop on a timeline row or double-click to insert at the playhead.")
        self.library.hide()
        search = QLineEdit()
        search.setPlaceholderText("Filter effects by name or titan, e.g. spike slash")
        search.hide()
        self.copy_button = QPushButton("Copy key")
        self.copy_button.clicked.connect(self.copy_key)
        self.paste_button = QPushButton("Paste key")
        self.copy_button.setToolTip("Remember settings for this key type across all attack timelines.")
        self.paste_button.clicked.connect(self.paste_key)
        form.addRow(row(self.copy_button,self.paste_button,browse))
        if action=="Heavy":
            glow = QPushButton("+ Heavy attack glow")
            glow.setToolTip("Adds the charge glow of the game's titans: holding heavy gives the charged heavy, "
                            "which glows and grows brighter (a tap has none). A VFX key on Spine_1; move it with "
                            "the key's Bone and Position fields.")
            glow.clicked.connect(self.add_glow)
            form.addRow(glow)
            slow = check("Slow motion on the charged heavy (like the game)",
                         self.cfg.get("charged_slow_motion",True),
                         lambda on:self.cfg.update(charged_slow_motion=on))
            slow.setToolTip("A held (charged) heavy briefly slows the game down as it starts, like the game's titans. "
                            "Uncheck to play it at normal speed; its timing doesn't change otherwise.")
            form.addRow(slow)
        if action==roll.ACTION:
            own = QPushButton("+ Roller's effects")
            own.setToolTip("Adds Rhinoroller's blur, ground dust and fire as VFX keys over the whole timeline.")
            own.clicked.connect(lambda:self.add_roll_effects(0,self.frames))
            form.addRow(own)
        form.addRow(search)
        form.addRow(self.library)
        def show_library(show):
            if show and not self.library.count():
                users = titanparts.catalogue(self.studio.gd)[1]
                for name in sorted(users,key=lambda n:(users[n],n)):
                    self.library.addItem(titanparts.effect_label(self.studio.gd,name))
                    self.library.item(self.library.count()-1).setData(Qt.ItemDataRole.UserRole,name)
            self.library.setVisible(show)
            search.setVisible(show)
        def filter_library(text):
            for i in range(self.library.count()):
                item = self.library.item(i)
                words = (item.text()+" "+item.data(Qt.ItemDataRole.UserRole)).casefold()
                item.setHidden(not all(w in words for w in text.casefold().split()))
        browse.toggled.connect(show_library)
        search.textChanged.connect(filter_library)
        self.library.itemDoubleClicked.connect(lambda item:self.add("VFX",item.data(Qt.ItemDataRole.UserRole)))
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setStyleSheet("color:#e2af78")
        form.addRow(self.message)
        self.selection = picker([], -1,self.select)
        form.addRow("Selected key",self.selection)
        self.start = spin(0,0,899,lambda v:self.change(frame=v))
        self.lane = spin(1,1,100,lambda v:self.change(row=v-1))
        self.span = spin(1,1,900,lambda v:self.change(active=v))
        self.span_label = QLabel("Length")
        form.addRow(row(QLabel("Frame"),self.start,QLabel("Row"),self.lane,self.span_label,self.span))
        self.details = QFormLayout()
        form.addRow(self.details)
        self.bind(action)

    def bind(self,action):
        self.action = action
        self.insert_lane = None
        self.cursor = 0
        self.frames = ct.duration(self.cfg,action)
        self.animations = self.cfg["animation_keys"][action]
        self.attacks = tracks.attacks(self.cfg,action)
        self.effects = self.cfg["effects"][action]
        self.moves = tracks.moves(self.cfg,action)
        self.sounds = tracks.sounds(self.cfg,action)
        self.armor = tracks.armor(self.cfg,action)
        set_value(self.length,self.frames/30)
        set_value(self.rows,self.cfg["timeline_rows"][action])
        self.resize_rows(self.rows.value())
        self.refresh(0,False)

    def keys(self):
        """The keys shown: the forced roll's looping clip is chosen above its timeline, not on it."""
        found = tracks.keys(self.cfg,self.action)
        return [k for k in found if tracks.kind(k)!="Animation"] if self.action==roll.ACTION else found

    def fit_roll(self):
        """The forced roll's clip repeats over the whole timeline, in whole turns."""
        if self.action==roll.ACTION:
            roll.fit(self.cfg,self.studio.model)
            self.animations = self.cfg["animation_keys"][self.action]

    def resize_rows(self,count):
        self.cfg["timeline_rows"][self.action] = count
        for key in tracks.keys(self.cfg,self.action):
            key["row"] = min(count-1,key["row"])
        self.setFixedHeight(25+count*self.pitch)
        self.scroll_area.setFixedHeight(min(240,self.height()+4))
        self.lane.blockSignals(True)
        self.lane.setMaximum(count)
        self.lane.blockSignals(False)
        self.update()

    def resize_track(self,seconds):
        frames = round(seconds*30)
        if any(k["frame"]>=frames for k in self.items):
            return self.warn("Move keys inside the shorter timeline first.")
        # The forced roll's keys that fill the timeline go on for the whole roll: they keep filling it.
        whole = [k for k in self.items if roll.whole(k,self.frames)] if self.action==roll.ACTION else []
        if self.animations:
            last = max(self.animations,key=lambda k:k["frame"])
            if last["frame"]+last["active"]>=min(self.frames,frames):
                last["active"] = frames-last["frame"]
        for key in self.effects+self.moves:
            key["active"] = min(key["active"],frames-key["frame"])
        self.frames = frames
        for key in whole:
            key["active"] = frames
        self.cfg["timeline_frames"][self.action] = frames
        self.fit_roll()
        self.sync()
        self.seek(min(frames-1,self.cursor))

    def retime(self):
        factor = self.factor.value()
        if abs(factor-1)<1e-6:
            return
        if round(self.frames/factor)>900:
            return self.warn("A timeline can last at most 30 s.")
        index = self.selection.currentIndex()
        tracks.retime(self.cfg,self.action,factor)
        if self.action==roll.ACTION:
            self.studio.roll_speed.setValue(self.cfg["forced_roll_speed"]*factor)
        self.fit_roll()
        set_value(self.factor,1.)
        self.bind(self.action)
        self.refresh(max(0,index))
        self.studio.preview.update()

    def warn(self,text):
        self.sync()
        self.message.setText(text)

    def sync(self):
        self.message.clear()
        set_value(self.length,self.frames/30)
        key = self.key
        self.sync_clipboard()
        for w in (self.start,self.lane,self.selection):
            w.setEnabled(key is not None)
        show = key is not None and tracks.kind(key) in RESIZABLE
        self.span.setVisible(show)
        self.span_label.setVisible(show)
        if key and getattr(self,"speed_box",None) and tracks.kind(key)=="Animation":
            set_value(self.speed_box,tracks.speed(self.studio.model,key))
        if key:
            set_value(self.start,round(key["frame"]))
            set_value(self.lane,key["row"]+1)
            set_value(self.span,key.get("active",1))
        self.update()

    def refresh(self,index,seek=True):
        self.items = self.keys()
        self.selection.blockSignals(True)
        self.selection.clear()
        self.selection.addItems([f"{i+1}   {tracks.kind(k)}" for i,k in enumerate(self.items)])
        self.selection.blockSignals(False)
        self.select(min(index,len(self.items)-1),seek)

    def select(self,index,seek=True):
        self.insert_lane = None
        self.selection.blockSignals(True)
        self.selection.setCurrentIndex(index)
        self.selection.blockSignals(False)
        self.key = self.items[index] if index>=0 else None
        self.speed_box = None
        self.sync()
        self.clear_details()
        if self.key:
            self.inspect(self.key)
            if seek:
                self.seek(self.key["frame"])
                self.scroll_area.ensureVisible(0,38+self.key["row"]*self.pitch,0,16)

    def clear_details(self):
        """Take the old controls off now but delete them later: one of them may be the control whose change is
        rebuilding the panel (Launcher, Lock on...), and deleting it at once crashes Qt."""
        old = QWidget(self.studio)
        old.hide()
        old.deleteLater()
        def clear(item):
            if item is None:
                return
            if item.widget():
                item.widget().setParent(old)
            elif item.layout():
                while item.layout().count():
                    clear(item.layout().takeAt(0))
                item.layout().deleteLater()
        while self.details.rowCount():
            taken = self.details.takeRow(0)
            clear(taken.labelItem)
            clear(taken.fieldItem)

    def seek(self,frame):
        if self.studio.preview.layers.action!=self.action:
            self.studio.watch_action(self.action)
        self.studio.scrub(min(999,ceil(frame*1000/self.frames)))
        self.mark()

    def stay(self):
        """After an edit: show the change where the playhead is (and keep playing if it was)."""
        if self.studio.preview.layers.action!=self.action:
            return self.seek(self.cursor)
        self.mark()
        self.studio.tick()

    def mark(self):
        self.studio.preview.effect = self.key if self.key and tracks.kind(self.key)=="VFX" else None
        self.studio.preview.shot = self.key if self.key and tracks.kind(self.key)=="Projectile" else None

    def change(self,**changes):
        k = dict(self.key,**changes)
        if not 0<=k["frame"]<self.frames:
            return self.warn("The key must start inside the timeline.")
        if tracks.kind(k) in RESIZABLE:
            # A key already past the end (the timeline was shortened) can still be edited or shortened.
            if k["frame"]+k["active"]>max(self.frames,self.key["frame"]+self.key["active"]):
                return self.warn("Shorten the clip or extend the timeline first.")
            if tracks.kind(k)=="Animation" and not tracks.free(self.animations,self.key,k["frame"],k["active"]):
                return self.warn("Animation clips cannot overlap, even on different rows.")
        if tracks.kind(k)=="Ground Trail" and k["frame"]+(k["count"]-1)*k["interval"]>=self.frames:
            return self.warn("The last segment would start after the timeline ends. Use fewer segments, "
                             "a shorter interval, or a longer timeline.")
        restyle = tracks.kind(k) in FLOOR and changes.get("effect",self.key["effect"])!=self.key["effect"]
        if restyle:
            # Replaced textures belong to the effect they were made for.
            self.key.pop("textures",None)
            self.key.pop("colour",None)
        swap = tracks.kind(k)=="VFX" and changes.get("name",self.key["name"])!=self.key["name"]
        if swap and self.key.get("space")=="titan" and changes["name"] in titanparts.catalogue(self.studio.gd)[1]:
            # The new effect's middle goes where the old one's was, turned as far from its own look.
            pivot,tilt = titanpreview.pivot(self.studio.gd,changes["name"])
            changes.update(pivot=list(pivot),tilt=list(tilt),
                           rotation=titanparts.swap_tilt(self.key["rotation"],self.key["tilt"],tilt))
        if tracks.kind(k)=="Animation" and ("active" in changes or "speed" in changes):
            changes["timed"] = True
        self.key.update(changes)
        if tracks.kind(k)=="Roll":
            roll.follow(self.cfg,self.key)
        self.sync()
        self.stay()
        if restyle or swap:
            # Show the new effect's textures or rotation (after the picker's own signal has finished).
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0,lambda:self.select(self.selection.currentIndex(),seek=False))
        if tracks.kind(k)=="Move":
            self.studio.preview.update()

    def dragEnterEvent(self,event):
        if event.source() is self.library:
            event.acceptProposedAction()

    def dragMoveEvent(self,event):
        self.dragEnterEvent(event)

    def dropEvent(self,event):
        if event.source() is self.library:
            pos = event.position().toPoint()
            self.seek(min(self.frames-1,self.frame(pos.x())))
            self.insert_lane = max(0,min(self.rows.value()-1,(pos.y()-24)//self.pitch))
            self.add("VFX",self.library.currentItem().data(Qt.ItemDataRole.UserRole))
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def sync_clipboard(self):
        kind = tracks.kind(self.key) if self.key else None
        self.copy_button.setEnabled(kind is not None)
        self.paste_button.setEnabled(kind in self.studio.copied_keys)
        self.copy_button.setText(f"Copy {kind}" if kind else "Copy key")
        self.paste_button.setText(f"Paste {kind}" if kind else "Paste key")
        self.paste_button.setToolTip("Keep the destination frame, row and length." if kind in self.studio.copied_keys
                                     else "Copy a key of the same type first.")

    def copy_key(self):
        kind = tracks.kind(self.key)
        settings = {k:v for k,v in self.key.items() if k not in ("frame","row","active","end")}
        self.studio.copied_keys[kind] = copy.deepcopy(settings)
        for timeline in self.studio.timelines:
            timeline.sync_clipboard()
        self.message.setText(f"{kind} copied. Select another {kind} key on any attack timeline to paste.")

    def paste_key(self):
        kind = tracks.kind(self.key)
        settings = copy.deepcopy(self.studio.copied_keys[kind])
        if kind=="Ground Trail" and self.key["frame"]+(settings["count"]-1)*settings["interval"]>=self.frames:
            return self.warn("The copied trail won't fit. Move this key earlier or extend the timeline.")
        if kind=="Beam" and self.action!="Special":
            settings["walk"] = False
        # Replace optional fields too, so e.g. an untinted effect clears a previous tint.
        timing = {k:self.key[k] for k in ("frame","row","active") if k in self.key}
        self.key.clear()
        self.key.update(settings,**timing)
        self.select(self.selection.currentIndex(),seek=False)
        self.stay()

    def add(self,kind,effect=None):
        if kind not in kinds(self.action):
            return self.warn(f"This timeline takes no {kind} keys.")
        start = min(self.frames-1,round(self.cursor))
        lane = self.lane.value()-1
        if kind=="Animation":
            if not tracks.free(self.animations,None,start,1):
                return self.warn("Shorten the current animation and click in a gap to add another.")
            end = min([k["frame"] for k in self.animations if k["frame"]>start]+[self.frames])
            key = dict(clip=self.cfg["actions"]["Idle"],active=end-start,loop=False)
            self.animations.append(key)
        elif kind=="VFX":
            name = effect or "cha_fx_spike_light_A_blur"
            # Where the game's own attacks play it, and long enough for effects that start late.
            center,scale = titanparts.placements(self.studio.gd).get(name,((0.,0.,0.),1.))
            length = max(30,titanparts.effect_length(self.studio.gd,name))
            key = dict(name=name,joint="Motion_Root",center=list(center),rotation=[0.,0.,0.],scale=scale,
                       active=min(length,self.frames-start))
            titanparts.recentre(key,self.studio.model,*titanpreview.pivot(self.studio.gd,name))
            self.effects.append(key)
        elif kind=="Move":
            key = dict(mode="Move",distance=2.,curve="Smooth",active=min(15,self.frames-start))
            self.moves.append(key)
        elif kind=="Sound":
            key = dict(mode="Sound",sound=dict(layer=["big_attack_whoosh","big_attack_whoosh"]))
            self.sounds.append(key)
        elif kind==tracks.ARMOR:
            key = dict(mode=tracks.ARMOR,active=min(15,self.frames-start))
            self.armor.append(key)
        else:
            key = ct.special_key(self.cfg,kind)
            key["active"] = min(self.frames-start,key["active"])
            if kind=="Ground Trail":
                key["count"] = min(key["count"],1+(self.frames-1-start)//key["interval"])
            if kind=="Projectile":
                if not self.studio.projectiles:
                    return self.warn("There are no projectiles in this project.")
                key["projectile"] = self.studio.projectiles[0]
                key.update(copy.deepcopy(ct.SHOT_DEFAULTS))
            if kind=="Roll":
                if any(k["mode"]=="Roll" for k in self.attacks):
                    return self.warn("The special already has a Roll key. Move or resize that one.")
                if self.frames-start<10:
                    return self.warn("Move the playhead back: there is no room left to roll.")
            self.attacks.append(key)
        occupied = {k["row"] for k in self.items if self.covers(k,start)}
        if self.insert_lane is not None:
            lane = min(self.insert_lane,self.rows.value()-1)
        elif lane in occupied:
            lane = next((i for i in range(self.rows.value()) if i not in occupied),lane)
        key.update(row=lane,frame=start)
        if kind=="Roll":
            roll.lay(self.cfg,key,self.studio.rolling_clip())
        self.refresh(next(i for i,k in enumerate(self.keys()) if k is key))

    def add_roll_effects(self,frame,active):
        """Rhinoroller's own effects while he rolls (roll.EFFECTS), each on a free row; none twice."""
        first = None
        for key in roll.effects(self.studio.model,frame,active):
            if any(k["name"]==key["name"] and k["frame"]==frame for k in self.effects):
                continue
            titanparts.recentre(key,self.studio.model,*titanpreview.pivot(self.studio.gd,key["name"]))
            taken = {k["row"] for k in self.keys() if k["frame"]<frame+active and frame<k["frame"]+self.extent(k)}
            key["row"] = next(i for i in range(len(taken)+1) if i not in taken)
            if key["row"]>=self.rows.value():
                self.rows.setValue(key["row"]+1)
            self.effects.append(key)
            first = first or key
        if first is None:
            return self.message.setText("Roller's effects are already here.")
        self.refresh(next(i for i,k in enumerate(self.keys()) if k is first))

    def add_glow(self):
        """The stock charged-heavy glow (titanparts.HEAVY_GLOW) as a VFX key over the whole timeline."""
        glow = titanparts.HEAVY_GLOW
        existing = next((k for k in self.effects if k["name"]==glow["name"]),None)
        if existing is not None:
            self.refresh(next(i for i,k in enumerate(self.items) if k is existing))
            return self.message.setText("This heavy already has the glow (selected). Change its bone and position below.")
        names = self.studio.model.names
        joint = glow["joint"] if glow["joint"] in names else next(
            (n for n in names if "spine" in n.lower()),"Motion_Root" if "Motion_Root" in names else names[0])
        key = dict(copy.deepcopy(glow),joint=joint,frame=0,active=self.frames,build=.5)
        titanparts.recentre(key,self.studio.model,*titanpreview.pivot(self.studio.gd,key["name"]))
        occupied = {k["row"] for k in self.items if self.covers(k,0)}
        free = [i for i in range(self.rows.value()) if i not in occupied]
        if not free:
            self.rows.setValue(self.rows.value()+1)
            free = [self.rows.value()-1]
        key["row"] = free[0]
        self.effects.append(key)
        self.refresh(next(i for i,k in enumerate(tracks.keys(self.cfg,self.action)) if k is key))
        self.message.setText("Glow added. It plays on a held (charged) heavy and grows over its build-up; "
                             "a tap has none. Move it with Bone and Position (X/Y/Z).")

    def remove(self):
        for bank in (self.animations,self.attacks,self.effects,self.moves,self.sounds,self.armor):
            for i,k in enumerate(bank):
                if k is self.key:
                    bank.pop(i)
                    if tracks.kind(k)=="Roll":
                        # Its looping clip goes with it; the gap plays Idle until another clip fills it.
                        self.animations[:] = [a for a in self.animations if not a.get("roll")]
                    self.refresh(max(0,self.selection.currentIndex()-1))
                    self.studio.preview.update()
                    return

    def lock_controls(self,f,k):
        """Special tab: the key's lock-on features (customtitan.lock_key) - one key at a time."""
        allowed = bool(self.cfg.get("lockon_special"))
        on = bool(k.get("lock_on"))
        button = QPushButton("Lock on features ON   ·   click to turn off" if on else "Lock on features")
        button.setCheckable(True)
        button.setChecked(on)
        button.setEnabled(allowed or on)
        if not allowed:
            button.setToolTip("Turn on 'Aim lock on special' in the Guard tab first.")
        def toggled(v):
            for other in tracks.attacks(self.cfg,"Special"):
                if other is not k:
                    other.pop("lock_on",None)
            if v:
                k["lock_on"] = True
                for field,value in ct.LOCK_DEFAULTS.items():
                    k.setdefault(field,value)
            else:
                k.pop("lock_on",None)
            self.sync()
            self.select(self.selection.currentIndex(),seek=False)
        button.toggled.connect(toggled)
        f.addRow(button)
        if not (on and allowed):
            return
        if k["mode"]=="Projectile":
            f.addRow("Lock-on shots",spin(k.get("lock_shots",3),1,30,lambda v:self.change(lock_shots=int(v)),1,0))
            text = "Shots fired at the locked enemies; that many locks."
        elif k["mode"]=="Ground Trail":
            box = spin(k.get("lock_interval",.3),.03,10,lambda v:self.change(lock_interval=v),.05)
            box.setSuffix(" s")
            f.addRow("Seconds between segments",box)
            text = "Each segment (Count below) strikes a locked enemy, one after another; Count = locks."
        else:
            f.addRow("Radiuses (locks)",spin(k.get("lock_radiuses",3),1,20,lambda v:self.change(lock_radiuses=int(v)),1,0))
            text = "One radius on each lock, all at once."
        note = QLabel("Lock-on: hold special to aim, tap special to lock the enemy under the cursor (the same enemy "
                      "again for more), release (or use every lock) to fire. " + text + " Unused locks are spread "
                      "over the locked enemies; no lock fires the special as usual.")
        note.setWordWrap(True)
        f.addRow(note)

    def inspect(self,k):
        f,kind = self.details,tracks.kind(k)
        if self.action=="Special" and kind in ct.LOCK_MODES:
            self.lock_controls(f,k)
        def select(label,field,values,labels=None):
            options = list(values)
            if k[field] not in options:
                options.append(k[field])
                if labels is not None:
                    labels.append(k[field])
            control = picker(labels or options,options.index(k[field]),
                             lambda i:self.change(**{field:options[i]}) if i>=0 else None)
            f.addRow(label,control)
            return control
        def number(label,field,low,high,step=1):
            f.addRow(label,spin(k[field],low,high,lambda v:self.change(**{field:v}),step))
        def toggle(text,field):
            f.addRow(check(text,k[field],lambda v:self.change(**{field:v})))
        if kind=="Animation":
            select("Clip","clip",self.studio.model.clips)
            toggle("Loop for the length of the key","loop")
            model = self.studio.model
            def set_speed(v):
                if k["loop"]:
                    self.change(speed=v)
                else:
                    self.change(active=tracks.length_for(model,k,v))
                self.studio.preview.update()
            self.speed_box = spin(tracks.speed(model,k),.05,20,set_speed,.05)
            self.speed_box.setSuffix(" ×")
            f.addRow("Speed",self.speed_box)
            note = QLabel("1 × is the clip’s own speed. A one-shot clip’s speed sets the key’s length; "
                          "drag either edge to stretch. Gaps play Idle.")
            note.setWordWrap(True)
            f.addRow(note)
            return
        if kind=="Move":
            number("Distance (units)","distance",-100,100,.1)
            curves = list(tracks.CURVES)+(["Authored"] if k.get("profile") else [])
            select("Curve","curve",curves)
            note = QLabel("The titan travels this far forward over the key (negative moves it back). "
                          "Keys add up; the green arrow shows the total.")
            note.setWordWrap(True)
            f.addRow(note)
            return
        if kind=="Sound":
            self.sound_controls(f,k)
            return
        if kind==tracks.ARMOR:
            note = QLabel("While this key lasts nothing interrupts the titan: no flinch, stumble, knockover, throw, "
                          "freeze or stun. Hits still take health, and it can still die. If its last star goes "
                          "meanwhile, it is stunned as soon as the key ends. Works for the AI and with Crash riding."+
                          (" From frame 0 on it also covers holding the button before the heavy." if self.action=="Heavy" else ""))
            note.setWordWrap(True)
            f.addRow(note)
            return
        if kind=="Projectile":
            select("Projectile","projectile",self.studio.projectiles,
                   [n.split(":")[-1] for n in self.studio.projectiles])
            self.shot_controls(f,k)
            return
        if kind=="Hitbox":
            self.volume_controls(f,k,kind)
            if self.action==roll.ACTION:
                self.roll_note(f)
            return
        if kind=="Roll":
            self.roll_controls(f,k)
            self.volume_controls(f,k,kind)
            return
        if kind in ("Ground Trail","Ground Radius","Growing AoE","Flamethrower","VFX"):
            users = titanparts.catalogue(self.studio.gd)[1]
            names = list(ct.TRAIL_FX.values()) if kind=="Ground Trail" else []
            if kind=="Ground Radius":
                names = [ct.groundradius.SPIKE_FX]+list(ct.TRAIL_FX.values())
            elif kind=="Growing AoE":
                names = [ct.aoe.YUKTOPUS_FX,""]
            elif kind=="Flamethrower":
                names = [ct.aoe.FLAME_FX,""]
            names += sorted(n for n in users if n not in names and "perma_mask" not in n)
            aliases = {v:k for k,v in ct.TRAIL_FX.items()}
            aliases.update({ct.groundradius.SPIKE_FX:"Spike · Ground spikes (whole spike)",
                            ct.aoe.YUKTOPUS_FX:"Yuktopus · Bagpipe blast",ct.aoe.FLAME_FX:"Shellephant · Flame",
                            "":"(no effect)"})
            labels = [aliases.get(n) or titanparts.effect_label(self.studio.gd,n) for n in names]
            searchable(select("Effect","name" if kind=="VFX" else "effect",names,labels))
        if kind=="VFX":
            f.addRow(QLabel("Drag either edge to resize. Fade-out lasts up to 0.2 s."))
            select("Bone","joint",self.studio.model.names)
            number("Scale","scale",.01,120,.1)
            if self.action=="Heavy" and k["name"].startswith(titanparts.HEAVY_GLOW["name"]):
                k.pop("charge_time",None)
                k.setdefault("build",.5)
                note = QLabel("Heavy glow: plays on a held (charged) heavy only, a tap has none. It grows "
                              "brighter over the build-up; the attack's timing doesn't change.")
                note.setWordWrap(True)
                f.addRow(note)
                number("Glow build-up (s)","build",0,2,.1)
                f.itemAt(f.rowCount()-1,QFormLayout.ItemRole.FieldRole).widget().setToolTip(
                    "Over this time copies of the glow start a few frames apart, growing to the key's scale, "
                    "so the glow swells. 0 = one glow at full size.")
            f.addRow(tint_buttons(self,k,self.studio.preview.update))
        if kind=="Ground Trail":
            self.trail_controls(f,k)
            self.volume_controls(f,k,kind)
            return
        if kind=="Ground Radius":
            self.radius_controls(f,k)
            self.volume_controls(f,k,kind)
            return
        if kind in ("Growing AoE","Flamethrower") and k.get("effect"):
            f.addRow(tint_buttons(self,k,self.studio.preview.update,"Effect colour…"))
        if kind=="Growing AoE":
            self.aoe_controls(f,k)
            self.volume_controls(f,k,kind)
            return
        if kind=="Flamethrower":
            number("Effect scale","effect_scale",.05,50,.1)
        for label,field,limit in (("Position","center",100),("Rotation (°)","rotation",360)):
            if field not in k:
                continue
            axes = QHBoxLayout()
            for i,axis in enumerate("XYZ"):
                def change(v,j=i,name=field):
                    k[name][j] = v
                    self.stay()
                control = axis_spin(k[field][i],-limit,limit,change)
                control.setPrefix(axis+" ")
                if kind=="VFX":
                    control.setToolTip("Where the middle of the effect sits, from the bone along the titan's own "
                                       "directions. 0 / 0 / 0 is right on the bone." if field=="center" else
                                       "Turns the effect about its own middle. 0 / 0 / 0 is straight.")
                axes.addWidget(control)
            f.addRow(label,axes)
        if kind=="Beam":
            k.setdefault("beam_effect",ct.BEAM_FX)
            select("Beam effect","beam_effect",ct.beams.LOOKS,[b["label"] for b in ct.beams.LOOKS.values()])
            colour = QPushButton("Beam colour…")
            original = QPushButton("Original colour")
            def paint(value):
                if value:
                    k["color"] = value
                else:
                    k.pop("color",None)
                show_colour()
                self.stay()
            def show_colour():
                value = k.get("color")
                colour.setText("Beam colour "+QColor(*value).name() if value else "Beam colour…")
                colour.setStyleSheet(f"border-left:12px solid {QColor(*value).name()}" if value else "")
                original.setEnabled(bool(value))
            def pick():
                value = QColorDialog.getColor(QColor(*k.get("color",[255]*3)),self,"Beam colour")
                if value.isValid():
                    paint(list(value.getRgb()[:3]))
            colour.clicked.connect(pick)
            original.clicked.connect(lambda:paint(None))
            show_colour()
            f.addRow(row(colour,original))
            number("Length (units)","length",.1,80,.1)
            if self.action=="Special":
                toggle("Allow walking while firing","walk")
        if kind=="Flamethrower":
            number("Length (units)","length",.5,60,.1)
            number("End radius","end_radius",.05,20,.05)
            toggle("Turn while breathing fire","turn")
            note = QLabel("Like Shellephant's flame: the effect follows the bone, and a cone of hit spheres runs "
                          "from the volume offset along the key's rotation (Rotation turns both). The start "
                          "radius is the volume radius below. Jacked, the player can turn the titan while it "
                          "burns; the AI turns toward its target.")
            note.setWordWrap(True)
            f.addRow(note)
        if kind in ("Beam","Flamethrower"):
            self.volume_controls(f,k,kind)

    def roll_note(self,f):
        note = QLabel("Over the whole timeline it stays on for the whole roll; a shorter one comes again every round.")
        note.setWordWrap(True)
        f.addRow(note)

    def roll_controls(self,f,k):
        """Rhinoroller's rolling special: the game's ground-roll controller for as long as the key lasts."""
        note = QLabel("The titan rolls like Rhinoroller for as long as this key lasts: the player steers with the "
                      "stick, the AI rolls at its target, and everything in the way is hit. Crash runs on top. "
                      "Move keys do nothing meanwhile.")
        note.setWordWrap(True)
        f.addRow(note)
        def lay():
            roll.lay(self.cfg,k,self.studio.rolling_clip())
            self.refresh(next(i for i,x in enumerate(self.keys()) if x is k))
        clip = QPushButton("Put the rolling clip under it")
        clip.setToolTip("Loops the model's rolling clip for the length of this key and cuts the clips around it to "
                        "fit. A model without a rolling clip gets one made from its Idle: curled up and turning.")
        clip.clicked.connect(lay)
        effects = QPushButton("+ Roller's effects")
        effects.setToolTip("Adds Rhinoroller's blur, ground dust and fire as VFX keys over this key.")
        effects.clicked.connect(lambda:self.add_roll_effects(k["frame"],k["active"]))
        f.addRow(row(clip,effects))
        rider_controls(self.studio,f,self.action)

    def radius_controls(self,f,k):
        """Spike's / Uka Uka's ground spikes (the game's RadialFloorEffect): rings of pieces on the ground."""
        def put(**fields):
            self.change(**fields)
        def number(label,field,low,high,step=1,suffix=""):
            w = spin(k[field],low,high,lambda v:put(**{field:v}),step)
            if suffix:
                w.setSuffix(suffix)
            f.addRow(label,w)
            return w
        where = picker(("Around the titan (Spike)","At the enemy (Uka Uka)"),int(bool(k["at_enemy"])),
                       lambda i:(put(at_enemy=bool(i)),self.select(self.selection.currentIndex(),seek=False)))
        where.setToolTip("At the enemy: the rings appear under the titan's target. Without a target they appear "
                         f"{ct.groundradius.FALLBACK_AHEAD:g} units in front (or at the offset below).")
        f.addRow("Spawn",where)
        number("Spikes","spikes",1,64).setToolTip("Pieces in the first ring (Spike: 7).")
        number("Radius","radius",0,60,.1," units").setToolTip("Distance from the centre to the first ring (Spike: 2.5).")
        number("Ring width","width",0,20,.1," units").setToolTip("The pieces are placed between Radius and Radius + width.")
        number("Rings","rings",1,12).setToolTip("Spike: 3 rings.")
        number("Ring spacing","ring_gap",0,20,.1," units").setToolTip("Distance between rings (Spike: 1).")
        number("More spikes per ring","extra",0,32).setToolTip("Each ring adds this many pieces (Spike: 1).")
        toggle = check("Centre piece",k["centre_piece"],lambda v:put(centre_piece=v))
        toggle.setToolTip("One more piece in the middle, without damage (Uka Uka's heavy has one).")
        f.addRow(toggle)
        centre = QHBoxLayout()
        for i,axis in ((0,"X"),(2,"Z")):
            def offset(v,j=i):
                c = list(k["center"])
                c[j] = v
                put(center=c)
            control = axis_spin(k["center"][i],-50,50,offset)
            control.setPrefix(axis+" ")
            centre.addWidget(control)
        f.addRow("Centre offset",centre)
        number("Linger","linger",.05,30,.05," s").setToolTip("How long each piece stays before it goes (Spike: 1 s).")
        self.trail_textures(f,k)

    def aoe_controls(self,f,k):
        """Yuktopus's bagpipe blast (the game's CreateExplosion): a damage sphere that grows."""
        def put(**fields):
            self.change(**fields,active=ct.aoe.frames(dict(k,**fields)))
        def number(label,field,low,high,step,suffix=""):
            w = spin(k[field],low,high,lambda v:put(**{field:v}),step)
            if suffix:
                w.setSuffix(suffix)
            f.addRow(label,w)
            return w
        number("Effect scale","effect_scale",.05,50,.05).setToolTip(
            "Yuktopus's blast effect is made for a 16-unit blast at scale 1.")
        number("Start radius","start_radius",0,60,.1," units")
        number("End radius","end_radius",.1,80,.1," units").setToolTip("Yuktopus: 0.5 → 16.")
        number("Grow time","grow",0,10,.05," s").setToolTip("Seconds to grow from start to end radius (Yuktopus: 2 s).")
        number("Hold","hold",0,10,.05," s").setToolTip("Seconds it stays at full size (Yuktopus: 0.5 s).")
        note = QLabel("The damage sphere grows from the bone (Motion_Root: the offset in titan space). "
                      "It hits each target once.")
        note.setWordWrap(True)
        f.addRow(note)

    # -- sound keys ------------------------------------------------------------------------------------
    def sound_index(self):
        """Game sounds for the picker: the game's sound effects (fx:<group>/<layer>, with their own random
        variations) and every single clip (titanvoice.clip_index)."""
        import os
        from . import core
        studio = self.studio
        if getattr(studio,"_sound_index",None) is None:
            clips = titanvoice.clip_index(studio.gd,os.path.join(core.CACHE,"clip_index.json"))
            fx = {}
            for group,layer,names in titansfx.layers(studio.gd):
                seconds = next((clips[n]["seconds"] for n in names if n in clips),.5)
                fx[f"fx:{group}/{layer}"] = dict(folder=group,category="Sound effects",seconds=seconds,archive="")
            studio._sound_index = {**fx,**clips}
        return studio._sound_index

    def sound_seconds(self,sound):
        if "wav" in sound:
            import base64,io,wave
            try:
                with wave.open(io.BytesIO(base64.b64decode(sound["wav"]))) as w:
                    return w.getnframes()/w.getframerate()
            except Exception:  # noqa: BLE001
                return .5
        try:
            index = self.sound_index()
        except Exception:  # noqa: BLE001 - no clip lengths: a short bar
            return .4
        name = "fx:"+"/".join(sound["layer"]) if "layer" in sound else sound["clip"]
        return index.get(name,{}).get("seconds",.4)

    def play_sound(self,sound):
        """Preview: the clip, the WAV, or a game effect's first clip."""
        import winsound
        from pathlib import Path
        from PySide6.QtWidgets import QMessageBox
        from . import core
        try:
            if "layer" in sound:
                clips = next((n for g,l,n in titansfx.layers(self.studio.gd) if [g,l]==list(sound["layer"])),[])
                known = titanvoice.clips(self.studio.gd)
                clip = next((n for n in clips if n in known),None)
                if clip is None:
                    raise ValueError("This sound effect has no clip to preview.")
            else:
                clip = sound["clip"] if "clip" in sound else dict(name=sound.get("name"),wav=sound["wav"])
            path = Path(core.WORKING)/"studio_sound.wav"
            winsound.PlaySound(None,0)
            path.write_bytes(titanvoice.wav(self.studio.gd,clip,core.VGMSTREAM))
            winsound.PlaySound(str(path),winsound.SND_FILENAME|winsound.SND_ASYNC)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self,"Sound",str(e))

    def sound_controls(self,f,k):
        """A sound at this frame: a game sound effect or clip (searchable) or the user's own file."""
        import base64
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog,QMessageBox
        from . import core
        sound = k["sound"]
        source = ("Game sound effect" if "layer" in sound else "Game clip" if "clip" in sound else "Your sound")
        name = QLabel(f"{source}: {titansfx.label(sound)}")
        name.setTextFormat(Qt.TextFormat.PlainText)
        f.addRow(name)
        def put(new):
            k["sound"] = new
            self.sync()
            self.select(self.selection.currentIndex(),seek=False)
        def search():
            from .clippicker import ClipPicker
            picker = ClipPicker(self,self.sound_index(),
                                lambda n:self.play_sound(dict(layer=n[3:].split("/",1)) if n.startswith("fx:")
                                                         else dict(clip=n)),
                                "Sound: search the game's sounds",("whoosh","impact","punch","hit","smash"),
                                single=True)
            if picker.exec() and picker.selected():
                n = picker.selected()[0]
                put(dict(layer=n[3:].split("/",1)) if n.startswith("fx:") else dict(clip=n))
        def upload():
            path,_ = QFileDialog.getOpenFileName(self,"Sound","",
                                                 "Audio (*.wav *.mp3 *.ogg *.flac *.m4a *.aac *.wma);;All files (*)")
            if not path:
                return
            try:
                data = Path(path).read_bytes()
                try:
                    titanvoice.check_wav(data)
                except Exception:  # noqa: BLE001 - not a 16-bit WAV: convert it like a song
                    import tempfile
                    from cotlib import songs
                    with tempfile.TemporaryDirectory() as folder:
                        out = str(Path(folder)/"sound.wav")
                        songs.convert(path,out,core.VGMSTREAM)
                        data = Path(out).read_bytes()
                    titanvoice.check_wav(data)
                put(dict(name=Path(path).name,wav=base64.b64encode(data).decode()))
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self,"Sound",f"{Path(path).name}: {e}")
        pick = QPushButton("Search game sounds…")
        pick.setToolTip("Sound effects (whooshes, impacts, stuns… with the game's own variations) and every "
                        "single clip of the game.")
        pick.clicked.connect(search)
        own = QPushButton("Upload sound…")
        own.setToolTip("WAV, MP3, OGG, FLAC… up to 30 s (converted to a 16-bit WAV).")
        own.clicked.connect(upload)
        listen = QPushButton("Play")
        listen.clicked.connect(lambda:self.play_sound(k["sound"]))
        f.addRow(row(pick,own,listen))
        note = QLabel("Plays when the attack reaches this frame, hit or miss. Voices stay on the Sounds tab.")
        note.setTextFormat(Qt.TextFormat.PlainText)
        f.addRow(note)

    def trail_controls(self,f,k):
        """The game's own trail (Ratcicle / Magmadon's FloorEffect): sections laid along the ground."""
        def put(**fields):
            self.change(**fields)
            self.studio.preview.update()
        def number(label,field,low,high,step=1,suffix="",decimals=2):
            control = spin(k[field],low,high,lambda v:put(**{field:v}),step,decimals)
            control.setSuffix(suffix)
            f.addRow(label,control)
            return control
        # The game runs the trail like Ratcicle's and Magmadon's: each segment hugs the ground,
        # grows, stays for the linger time and fades by itself.
        number("Segments","count",1,40).setToolTip("Segments per line, laid one after another along the ground.")
        number("Spacing","spacing",.1,20,.1," units").setToolTip("Distance between segments.")
        number("Interval","interval",1,300,1," frames").setToolTip("Time between segments (30 frames = 1 s).")
        heading = spin(k["rotation"][1],-180,180,lambda v:put(rotation=[0.,v,0.]),5.,1)
        heading.setSuffix("°")
        heading.setToolTip("0° is straight ahead, + turns to the titan's right, − to its left.")
        f.addRow("Direction (+ right)",heading)
        lines = spin(k["beams"],1,8,lambda v:put(beams=v))
        lines.setToolTip("Several lines fan out evenly around the direction, like Ratcicle's twin trails.")
        spread = spin(k["spread"],0,180,lambda v:put(spread=v),5.,1)
        spread.setSuffix("° apart")
        spread.setEnabled(k["beams"]>1)
        lines.valueChanged.connect(lambda v:spread.setEnabled(v>1))
        f.addRow("Lines",row(lines,spread))
        start = QHBoxLayout()
        for i,axis in ((0,"X"),(2,"Z")):
            def offset(v,j=i):
                center = list(k["center"])
                center[j] = v
                put(center=center)
            control = axis_spin(k["center"][i],-50,50,offset)
            control.setPrefix(axis+" ")
            start.addWidget(control)
        f.addRow("Start offset",start)
        stay = spin(ct.groundtrail.linger(k),.05,30,lambda v:put(linger=v),.05)
        stay.setSuffix(" s")
        stay.setToolTip("How long each segment stays before it fades (Ratcicle 1.75 s, Magmadon 0.75 s).")
        f.addRow("Linger",stay)
        def follow(on):
            put(follow=on)
            turn.setEnabled(on)
        turn = spin(k["turn"],0,90,lambda v:put(turn=v),1.,1)
        turn.setSuffix("° max per segment")
        turn.setEnabled(k["follow"])
        curve = check("Curve toward target",k["follow"],follow)
        curve.setToolTip("Each segment turns up to the max toward the target in front (Ratcicle: 15°).")
        f.addRow(row(curve,turn))
        self.trail_textures(f,k)

    def trail_textures(self,f,k):
        """Textures of the trail's effects. A changed trail gets private copies of its effects
        (customtitan._trail_copies); the game's own effects never change."""
        from PySide6.QtGui import QImage,QPixmap
        from PySide6.QtWidgets import QFileDialog,QMessageBox
        from cotlib import geom
        from .titanpanel import make_mips,qimage,TitanPanel
        try:
            names = ct.trail_textures(self.studio.gd,k)
        except (KeyError,ValueError):
            return
        cache = self.studio.__dict__.setdefault("trail_images",{})
        def original(tex):
            if tex not in cache:
                cache[tex] = qimage(geom.decode_texture(ct.trail_texture_chunk(self.studio.gd,k,tex))[1])
            return cache[tex]
        def store(textures=None,colour=False):
            if textures is not None:
                k["textures"] = {n:v for n,v in textures.items() if v}
                if not k["textures"]:
                    k.pop("textures")
            if colour is not False:
                if colour:
                    k["colour"] = colour
                else:
                    k.pop("colour",None)
            self.sync()
            self.studio.preview.update()
            self.select(self.selection.currentIndex(),seek=False)
        def tint(tex=None):
            colour = QColorDialog.getColor(QColor(255,60,60),self,"Trail colour")
            if not colour.isValid():
                return
            made = dict(k.get("textures",{}))
            for n,_ in ([(tex,None)] if tex else names):
                made[n] = {"mips":make_mips(TitanPanel.tinted(original(n),colour))}
            store(made,[colour.red(),colour.green(),colour.blue()] if tex is None else False)
        def replace(tex):
            path,_ = QFileDialog.getOpenFileName(self,f"New image for {tex}","","Images (*.png *.jpg *.bmp *.tga)")
            if not path:
                return
            q = QImage(path)
            if q.isNull():
                QMessageBox.warning(self,"Ground trail","Could not read that image.")
                return
            old = original(tex)
            if (q.width(),q.height())!=(old.width(),old.height()):
                q = q.scaled(old.width(),old.height(),Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
            if old.hasAlphaChannel() and not q.hasAlphaChannel():
                q = q.convertToFormat(QImage.Format.Format_RGBA8888)
            store({**k.get("textures",{}),tex:{"mips":make_mips(q)}})
        changed = k.get("textures",{})
        head = QLabel("Trail textures"+("  (own copy)" if ct.groundtrail.restyled(k) else ""))
        head.setTextFormat(Qt.TextFormat.PlainText)
        whole = QPushButton("Colour whole trail…")
        whole.setToolTip("Recolours every texture and the effects' own particle colours.")
        whole.clicked.connect(lambda:tint())
        reset = QPushButton("Reset")
        reset.setEnabled(ct.groundtrail.restyled(k))
        reset.clicked.connect(lambda:store({},None))
        f.addRow(row(head,whole,reset))
        for tex,_effect in names:
            pic = QLabel()
            pic.setFixedSize(40,40)
            pic.setStyleSheet("background:#000")
            if tex in changed:
                q = QImage()
                q.loadFromData(__import__("base64").b64decode(changed[tex]["mips"][0]["png"]))
            else:
                q = original(tex)
            if q is not None and not q.isNull():
                pic.setPixmap(QPixmap.fromImage(q.scaled(40,40,Qt.AspectRatioMode.KeepAspectRatio,
                                                         Qt.TransformationMode.SmoothTransformation)))
            # Plain text: rich-text labels squash the form inside its scroll area.
            label = QLabel(tex+("  · changed" if tex in changed else ""))
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setToolTip(tex)
            if tex in changed:
                label.setStyleSheet("color:#f28c28")
            swap = QPushButton("Image…")
            swap.clicked.connect(lambda _=False,t=tex:replace(t))
            colour = QPushButton("Colour…")
            colour.clicked.connect(lambda _=False,t=tex:tint(t))
            back = QPushButton("Original")
            back.setEnabled(tex in changed)
            back.clicked.connect(lambda _=False,t=tex:store({n:v for n,v in changed.items() if n!=t}))
            holder = QWidget()
            line = row(pic,label,swap,colour,back)
            line.setContentsMargins(0,0,0,0)
            line.setStretch(1,1)
            holder.setLayout(line)
            holder.setFixedHeight(44)
            f.addRow(holder)

    def shot_controls(self,f,k):
        """Launcher (Straight / Lob), launch point, front arrow, aim, speed and delay of one Projectile key."""
        c = ct.shot_settings(k)
        def put(rebuild=False,**fields):
            k.update(fields)
            self.sync()
            self.stay()
            self.studio.preview.update()
            if rebuild:
                self.select(self.selection.currentIndex(),seek=False)
        def note(text):
            label = QLabel(text)
            label.setWordWrap(True)
            f.addRow(label)
        def vector(label,field,limit):
            values = list(c[field])
            axes = QHBoxLayout()
            for i,axis in enumerate("XYZ"):
                def changed(v,j=i):
                    values[j] = v
                    put(**{field:list(values)})
                control = axis_spin(values[i],-limit,limit,changed)
                control.setPrefix(axis+" ")
                axes.addWidget(control)
            f.addRow(label,axes)
        def custom_launch(on):
            fields = dict(launch_custom=on)
            if on and not any(k.get("center",[0.,0.,0.])):
                fields["center"] = list(ct.SHOT_DEFAULTS["center"])
            put(rebuild=True,**fields)
        names = list(ct.LAUNCHERS)
        f.addRow("Launcher",picker(names,names.index(c["launcher"]),
                                   lambda i:put(rebuild=True,launcher=names[i])))
        lob = c["launcher"]=="Lob"
        f.addRow(check("Follow ground",c["follow_ground"],lambda v:put(follow_ground=v)))
        f.addRow(check("Custom launch point",c["launch_custom"],custom_launch))
        if c["launch_custom"]:
            vector("Launch point",
                   "center",100)
        if lob:
            arc = spin(c["lob_arc"],0,20,lambda v:put(lob_arc=v),.1)
            arc.setSpecialValueText(f"Game default ({ct.GAME_ARC:g})")
            f.addRow("Lob arc",arc)
            note("Lob (Stinky's launcher): the game throws the shot on an arc that lands on the enemy (or the "
                 "aiming cursor). A higher Lob arc throws it higher. A launch point moves the whole arc.")
        else:
            vector("Front (°)","rotation",360)
            note("Cyan sphere: where the shot starts (the game's spawn bone when not custom). "
                 "Cyan arrow: the titan's front for this shot - Rotation turns it (X tilts up/down, Y turns left/right).")
            f.addRow(check("Auto aim at the enemy",c["auto_aim"],lambda v:put(rebuild=True,auto_aim=v)))
            speed = spin(c["speed"],0,200,lambda v:put(speed=v),.5)
            speed.setSpecialValueText("Game default")
            speed.setSuffix(" units/s")
            f.addRow("Speed",speed)
            delay = spin(c["delay"],0,30,lambda v:put(delay=v),.05)
            delay.setSuffix(" s")
            f.addRow("Shot delay",delay)
            if c["auto_aim"]:
                note("Straight (Parafox / Eelectric launcher): flies straight at the enemy. With no enemy it "
                     "follows the arrow.")
            else:
                note("Straight: flies along the arrow.")
            if c["delay"]>0:
                note("The shot appears and hangs in place for the delay, then flies (aiming when it is released).")
        note("Follow ground (Battler's shots): the shot slides along the floor instead of flying over it.")
        states = ["Projectile's own","On","Off"]
        for field,label in (("bouncy","Bouncy"),("no_slide","Don't slide downhill"),("falls","Falls (gravity)")):
            value = c[field]
            f.addRow(label,picker(states,0 if value is None else 1 if value else 2,
                                  lambda i,fd=field:put(**{fd:None if i==0 else i==1})))
        note("Bouncy / Don't slide downhill / Falls: this shot's own physics, over its projectile's settings "
             "(Titan Maker > the projectile).")
        strength = spin(c["strength"],0,ct.MAX_SHOT_STRENGTH,lambda v:(put(strength=v),show()))
        strength.setToolTip("Every hit in the game has a strength, and a guard stops hits up to its own number. This only "
                            "decides what stops the shot, not how the victim reacts: that is the Knockback below."
                            f"\n\nAttack strengths in the game:\n{blocking.table()}")
        through = QLabel()
        through.setWordWrap(True)
        def show():
            value = ct.shot_strength(k)
            strength.setSpecialValueText(f"Automatic ({ct.shot_strength(dict(k,strength=0))})")
            through.setText(("Gets through the guard of " if value>blocking.GUARD else "Stopped by the guard of ")+
                            "ordinary titans (65)"+("." if value<=blocking.GUARD else
                            ", but not of the strongest bosses (85)." if value<=blocking.TOP_GUARD else " and of every boss (85)."))
        show()
        f.addRow("Strength",strength)
        f.addRow(through)
        self.hit_controls(f,k,("Stun","Freeze","Poison"),show)

    def volume_controls(self,f,k,kind):
        volume = k["volume"]
        def edit(**fields):
            volume.update(fields)
            self.stay()
        trail = kind in FLOOR
        heads = {"Beam":"Beam damage volume (full length)","Ground Trail":"Damage per segment (on the ground)",
                 "Ground Radius":"Damage per piece (on the ground)","Growing AoE":"Blast centre and damage",
                 "Flamethrower":"Flame damage (start of the cone)","Roll":"Damage while rolling"}
        if kind in heads:
            f.addRow(QLabel(heads[kind]))
        bones = self.studio.model.names
        if not trail:
            f.addRow("Attached bone",picker(bones,bones.index(volume["joint"]),
                                              lambda i:edit(joint=bones[i])))
            axes = QHBoxLayout()
            for i,axis in enumerate("XYZ"):
                def offset(value,index=i):
                    center = volume["center"].copy()
                    center[index] = value
                    edit(center=center)
                control = axis_spin(volume["center"][i],-50,50,offset,3)
                control.setPrefix(axis+" ")
                axes.addWidget(control)
            f.addRow("Volume offset",axes)
        if kind!="Growing AoE":
            radius = spin(volume["radius"],.01,50,lambda v:edit(radius=v),.05,3)
            f.addRow("Start radius" if kind=="Flamethrower" else "Radius",radius)
        f.addRow("Damage",spin(int(volume["damage"]),0,999,lambda v:edit(damage=v)))
        self.hit_controls(f,volume,("Stun","Freeze") if trail or kind=="Growing AoE" else ("Stun","Freeze","Poison"))

    def hit_controls(self,f,target,on_hit,changed=None):
        """On hit and Knockback of a damage volume or a Projectile key (target: the one that holds the settings)."""
        launch = QWidget()
        clash = QLabel()
        clash.setWordWrap(True)
        def update():
            chosen = [s for s in ct.REACTIONS if s in target.setdefault("statuses",[])]
            launch.setVisible("Launch" in chosen)
            clash.setText(f"One reaction per hit: {chosen[0]} is used "
                          "(Freeze › Stun › Launch › Knockover › Stumble)." if len(chosen)>1 else "")
            clash.setVisible(len(chosen)>1)
        def status(name,on):
            selected = set(target.setdefault("statuses",[]))
            (selected.add if on else selected.discard)(name)
            target["statuses"] = [s for s in ct.STATUSES if s in selected]
            self.stay()
            update()
            if changed:
                changed()
        def boxes(names):
            return row(*(check(s,s in target.setdefault("statuses",[]),lambda on,n=s:status(n,on)) for s in names))
        f.addRow("On hit",boxes(on_hit))
        f.addRow("Knockback",boxes(("Stumble","Knockover","Launch")))
        # Launch settings: power and direction of the throw (Uka Uka's primary = 30, 0°, 45°).
        settings = QFormLayout(launch)
        settings.setContentsMargins(0,0,0,0)
        def launch_value(field,value):
            target["launch"] = {**ct.LAUNCH,**target.get("launch",{}),field:value}
            self.stay()
        current = {**ct.LAUNCH,**target.get("launch",{})}
        for label,field,low,high,step,suffix in (("Launch power","power",1,200,1,""),
                                                 ("Launch direction","angle",-180,180,5.,"°"),
                                                 ("Launch up angle","up",0,90,5.,"°")):
            value = int(current[field]) if step==1 else float(current[field])
            control = spin(value,low,high,lambda v,n=field:launch_value(n,v),step,0)
            control.setSuffix(suffix)
            settings.addRow(label,control)
        note = QLabel("Direction 0° throws the target straight away from this titan, 90° to its right, "
                      "−90° to its left, 180° back over it. Up angle 0° skids along the ground, 90° is straight up. "
                      "Uka Uka’s punch is power 30, 0°, 45°.")
        note.setWordWrap(True)
        settings.addRow(note)
        f.addRow(launch)
        f.addRow(clash)
        update()

    def extent(self,k):
        kind = tracks.kind(k)
        if kind=="Ground Trail":
            # Until the last segment has faded: spawn time + linger + its disappear effect.
            cache = self.studio.__dict__.setdefault("trail_exits",{})
            effect = k["effect"]
            if effect not in cache:
                try:
                    cache[effect] = ct.trail_exit_frames(self.studio.gd,k)
                except (KeyError,ValueError):
                    cache[effect] = ct.groundtrail.EXIT_FRAMES
            return ct.groundtrail.span(k,cache[effect])
        if kind=="Ground Radius":
            cache = self.studio.__dict__.setdefault("trail_exits",{})
            effect = ("radius",k["effect"])
            if effect not in cache:
                try:
                    cache[effect] = ct.trail_exit_frames(self.studio.gd,k)
                except (KeyError,ValueError):
                    cache[effect] = ct.groundtrail.EXIT_FRAMES
            return ct.groundradius.span(k,cache[effect])
        if kind=="Growing AoE":
            return ct.aoe.frames(k)
        if kind=="Sound":
            # The sound's length (its first clip), so overlapping sounds are easy to see.
            return max(3,min(self.frames,round(self.sound_seconds(k["sound"])*30)))
        return k["active"] if kind in RESIZABLE else 1

    def covers(self,k,frame):
        return k["frame"]<=frame<k["frame"]+self.extent(k)

    def frame_x(self,frame):
        return 30+round((self.width()-40)*frame/self.frames)

    def key_rect(self,k):
        x = self.frame_x(k["frame"])
        w = max(10,self.frame_x(min(self.frames,k["frame"]+self.extent(k)))-x)
        return QRect(x,27+k["row"]*self.pitch,w,25)

    def paintEvent(self,event):
        p = QPainter(self)
        p.fillRect(self.rect(),QColor("#16212b"))
        for lane in range(self.rows.value()):
            y = 24+lane*self.pitch
            if lane%2==0:
                p.fillRect(0,y,self.width(),self.pitch,QColor("#202e3a"))
            p.setPen(QColor("#a6bacb"))
            p.drawText(7,y+20,str(lane+1))
        for i in range(5):
            x = self.frame_x(i*self.frames/4)
            p.setPen(QColor("#40505c"))
            p.drawLine(x,21,x,self.height())
            p.setPen(QColor("#c1ccd3"))
            p.drawText(max(3,min(x-10,self.width()-49)),15,f"{i*self.frames/120:.2f}s")
        for k in sorted(self.items,key=lambda k:k is self.key):
            r = self.key_rect(k)
            kind = tracks.kind(k)
            color = QColor(COLORS[kind])
            if kind=="VFX":
                fade = QLinearGradient(r.left(),0,r.right(),0)
                fade.setColorAt(0,color)
                fade.setColorAt(max(0.,1-tracks.FADE_FRAMES/k["active"]),color)
                fade.setColorAt(1,QColor(0,0,0,0))
                p.setBrush(fade)
            else:
                p.setBrush(color)
            p.setPen(QColor("white") if k is self.key else color.darker(130))
            p.drawRoundedRect(r.adjusted(0,0,-1,-1),4,4)
            p.setPen(QColor("#132230"))
            if kind in RESIZABLE:
                for x in (r.left()+3,r.right()-4):
                    p.drawLine(x,r.top()+6,x,r.bottom()-6)
            if r.width()>30:
                label = (f"Move {k['distance']:+g}" if kind=="Move" else "♪ "+titansfx.label(k["sound"])
                         if kind=="Sound" else ("↻ " if k.get("loop") else "")+k.get("clip",kind))
                p.drawText(r.adjusted(7,0,-6,0),Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(label,Qt.TextElideMode.ElideRight,r.width()-14))
        p.setPen(Qt.GlobalColor.white)
        p.drawLine(self.frame_x(self.cursor),20,self.frame_x(self.cursor),self.height())
        if not self.isEnabled():
            # A turned-off timeline (Guard attack): grayed out like the controls around it.
            p.fillRect(self.rect(),QColor(128,128,128,170))
        p.end()

    def changeEvent(self,event):
        super().changeEvent(event)
        self.update()

    def hit(self,pos):
        for i in sorted(range(len(self.items)),key=lambda i:self.items[i] is self.key,reverse=True):
            k = self.items[i]
            r = self.key_rect(k)
            if r.contains(pos):
                edge = "move"
                if tracks.kind(k) in RESIZABLE:
                    grip = min(6,r.width()//4)      # a short key keeps its middle for moving it
                    if pos.x()<r.left()+grip:
                        edge = "left"
                    elif pos.x()>r.right()-grip:
                        edge = "right"
                return i,edge
        return -1,None

    def frame(self,x):
        return max(0,min(self.frames,round((x-30)*self.frames/max(1,self.width()-40))))

    def mousePressEvent(self,event):
        pos = event.position().toPoint()
        i,mode = self.hit(pos)
        frame = self.frame(pos.x())
        if i<0:
            self.insert_lane = (pos.y()-24)//self.pitch if pos.y()>=24 else None
            self.seek(min(frame,self.frames-1))
            self.drag = ("seek",0,0)
            return
        self.select(i)
        self.drag = (mode,frame-self.key["frame"],self.key["frame"]+self.extent(self.key))

    def mouseMoveEvent(self,event):
        pos = event.position().toPoint()
        if not self.drag:
            i,mode = self.hit(pos)
            self.setCursor(Qt.CursorShape.SizeHorCursor if mode in ("left","right") else
                           Qt.CursorShape.OpenHandCursor if mode else Qt.CursorShape.CrossCursor)
            self.setToolTip("" if i<0 else f"{tracks.kind(self.items[i])} · frame {self.items[i]['frame']}")
            return
        mode,offset,end = self.drag
        frame = self.frame(pos.x())
        if mode=="seek":
            self.seek(min(frame,self.frames-1))
        elif mode=="left":
            self.change(frame=min(end-1,frame),active=max(1,end-frame))
        elif mode=="right":
            self.change(active=max(1,frame-self.key["frame"]))
        else:
            lane = max(0,min(self.rows.value()-1,(pos.y()-24)//self.pitch))
            self.change(frame=max(0,frame-offset),row=lane)
        if mode in ("left","move"):
            self.seek(self.key["frame"])      # a dragged key takes the playhead along

    def mouseReleaseEvent(self,event):
        self.drag = None
