"""Custom species workspace. All editing is local until the user applies the dialog."""
import base64
import copy
import math
import time
import moderngl
import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QColor, QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (QApplication, QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QComboBox,
    QFormLayout, QTabWidget, QWidget, QLabel, QLineEdit, QPlainTextEdit, QSlider, QDoubleSpinBox,
    QDialogButtonBox, QMessageBox, QInputDialog, QCheckBox, QFileDialog, QListWidget, QColorDialog, QScrollArea)
from cotlib import actiontracks, behavior, roll, customtitan, titansize, titanvoice, titanparts
from .titanpreview import Layers
from .titantimeline import AxisSpin, Timeline, rider_controls, row, spin, check
from . import behaviorgraph, core, titanmain, titanpassive, titantattoo, titanpreview
from .gfx import VS, FS, gl, perspective, look_at, trs


class Preview(QOpenGLWidget):
    def __init__(self, model, gd, cfg):
        super().__init__()
        fmt = QSurfaceFormat()
        fmt.setVersion(3,3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setDepthBufferSize(24)
        self.setFormat(fmt)
        self.model = model
        self.clip = cfg["actions"]["Idle"]
        self.t, self.yaw, self.pitch = 0., math.pi, .14
        self.layers = Layers(gd,cfg,model)
        self.centre()
        self.distance = 8.5*max(.35,self.size)
        self.outlines = None        # Main Settings: the physics body and the hurtboxes
        self.effect = None
        self.shot = None        # the selected Projectile key: its launch point and front arrow
        self.show_mount_joints = False
        self.show_travel = False
        self.tattoos = titantattoo.Overlay()
        self.setMinimumSize(300,300)

    def initializeGL(self):
        ctx = self.ctx = moderngl.create_context()
        self.program = ctx.program(vertex_shader=VS,fragment_shader=FS)
        self.buffer = ctx.buffer(reserve=len(self.model.positions)*32,dynamic=True)
        self.mesh = ctx.vertex_array(self.program,[(self.buffer,"3f 2f 3f","in_pos","in_uv","in_col")],
                                     ctx.buffer(self.model.indices.astype("u4").tobytes()))
        img = QImage.fromData(self.model.image).convertToFormat(QImage.Format.Format_RGBA8888)
        # The shared level shader flips Pure3D UVs. glTF already uses a top-left origin.
        img = img.mirrored(False,True)
        self.texture = ctx.texture((img.width(),img.height()),4,bytes(img.constBits()))
        self.texture.build_mipmaps()
        rings = [np.roll([math.sin(t),math.cos(t),0],i) for i in range(3)
                 for n in range(64) for t in (n*math.pi/32,(n+1)*math.pi/32)]
        v = np.hstack([rings,np.ones((len(rings),5))]).astype("f4")
        self.wire = ctx.vertex_array(self.program,[(ctx.buffer(v.tobytes()),"3f 2f 3f","in_pos","in_uv","in_col")])
        # A tube of length 2 and radius 1 along X: three rings and four lines.
        rings = [[x,math.sin(t),math.cos(t)] for x in (-1,0,1) for n in range(32)
                 for t in (n*math.pi/16,(n+1)*math.pi/16)]
        lines = [[x,math.sin(t),math.cos(t)] for t in np.arange(4)*math.pi/2 for x in (-1,1)]
        v = np.hstack([rings+lines,np.ones((len(rings+lines),5))]).astype("f4")
        self.tube = ctx.vertex_array(self.program,[(ctx.buffer(v.tobytes()),"3f 2f 3f","in_pos","in_uv","in_col")])
        self.arrow_buffer = ctx.buffer(reserve=9*32,dynamic=True)
        self.arrow = ctx.vertex_array(self.program,[(self.arrow_buffer,"3f 2f 3f","in_pos","in_uv","in_col")])

    def centre(self):
        """The size the view is made for, in titans of the usual 3 units."""
        self.size = titansize.measure(self.model,self.layers.cfg["actions"]["Idle"])[0]["height"]/3

    def paintGL(self):
        ctx = self.ctx
        fbo = ctx.detect_framebuffer(self.defaultFramebufferObject())
        fbo.use()
        ctx.viewport = (0,0,int(self.width()*self.devicePixelRatio()),int(self.height()*self.devicePixelRatio()))
        fbo.clear(.10,.13,.18,1,depth=1)
        ctx.enable_only(moderngl.DEPTH_TEST)
        c = np.array([0,1.9*self.size,0])
        yaw,pitch,distance = self.yaw,self.pitch,self.distance
        def far(m):
            if m["mode"] in ("Beam","Flamethrower"):
                return m["length"]
            if m["mode"]=="Ground Trail":
                return m["count"]*m["spacing"]
            if m["mode"]=="Ground Radius":
                rings = customtitan.groundradius.rings(m)
                return abs(m["center"][2])+(customtitan.groundradius.FALLBACK_AHEAD if m["at_enemy"] else 0)+rings[-1][0]
            if m["mode"]=="Growing AoE":
                return m["end_radius"]*.8
            return 0
        reach = max((far(m) for m in actiontracks.attacks(self.layers.cfg,self.layers.action)),default=0)
        if reach:
            c[2] = -reach*.5
            yaw -= 1.15
            pitch = np.clip(pitch+.24,-1.45,1.45)
            distance *= max(1,(reach+4)*1.45/(8.5*max(.35,self.size)))
        eye = c+distance*np.array([math.cos(pitch)*math.sin(yaw),math.sin(pitch),
                                   math.cos(pitch)*math.cos(yaw)])
        view = look_at(eye,c)
        pv = perspective(40,self.width()/self.height(),.02,max(200,distance*3)) @ view
        origin = pv
        action = self.layers.action or ""
        path = actiontracks.travel(self.layers.cfg,action) if action in self.layers.cfg.get("move_keys",{}) else None
        if path is not None:
            travel = np.interp(getattr(self.layers,"frame",0),np.arange(len(path)),path)
            pv = pv.copy()
            pv[:,3] -= travel*pv[:,2]
        pos,nrm = self.model.skin(self.clip,self.t)
        light = .72+.28*np.maximum(0,nrm@np.array([.3,.7,-.65]))
        self.buffer.write(np.column_stack([pos,self.model.uv,light,light,light]).astype("f4").tobytes())
        prog = self.program
        prog["u_mvp"].write(gl(pv))
        prog["u_color"].value = (1,1,1,1)
        prog["u_hasTex"].value = True
        self.texture.use(0)
        self.mesh.render()
        self.tattoos.draw(self)
        self.layers.draw(self,pv,view)
        effect = self.effect and dict(self.effect,center=titanparts.middle(self.effect,self.model))
        markers = [(effect,(.2,1,.95,1))]
        markers.extend((box,(1,.55,.12,1)) for box in self.layers.special_boxes)
        if self.show_travel and path is not None and abs(path[-1])>.01:
            ctx.disable(moderngl.DEPTH_TEST)
            distance,sign = abs(path[-1]),np.sign(path[-1])
            h = min(.38,distance*.4)
            z,w = h-distance,h*.14
            points = [(-w,0),(w,0),(w,z),(-w,0),(w,z),(-w,z),(-h*.55,z),(h*.55,z),(0,-distance)]
            v = np.array([[x,.035,t*sign,0,0,1,1,1] for x,t in points],dtype="f4")
            self.arrow_buffer.write(v.tobytes())
            prog["u_mvp"].write(gl(origin))
            prog["u_color"].value = (.42,1,.22,1)
            prog["u_hasTex"].value = False
            self.arrow.render(moderngl.TRIANGLES)
        shots = [e for e in actiontracks.attacks(self.layers.cfg,self.layers.action) if e["mode"]=="Projectile"
                 and (e is self.shot or abs(e["frame"]-self.layers.frame)<3)]
        for e in shots:
            # Launch point (titan space, like the game's transform at the shot) or the spawn bone.
            c = customtitan.shot_settings(e)
            if c["launch_custom"]:
                start = np.array(c["center"],dtype=float)
                ctx.disable(moderngl.DEPTH_TEST)
                prog["u_mvp"].write(gl(pv @ trs(start,None,[.18]*3)))
                prog["u_color"].value = (.25,.9,1,1)
                prog["u_hasTex"].value = False
                self.wire.render(moderngl.LINES)
            else:
                markers.append((dict(joint="Pelvis",center=[0,0,0],radius=.18),(.25,.7,1,1)))
                joint = self.model.pose(self.clip,self.t)[self.model.names.index("Pelvis")]
                start = joint[:3,3].copy()
            if e is self.shot:
                self.arrow_to(pv,start,np.array(customtitan.shot_direction(e)),1.6,eye,(.25,.9,1,1))
        if self.show_mount_joints:
            # Mark bone origins before applying each attachment's local offset.
            for key,radius,color in (("rider",.14,(1,.95,.1,1)),("mask",.11,(1,.3,.85,1))):
                part = self.layers.cfg[key]
                if self.layers.visible[key] and part["preset"]!="None":
                    markers.append((dict(joint=part["joint"],center=[0,0,0],radius=radius),color))
        for b,color in markers:
            if not b:
                continue
            ctx.disable(moderngl.DEPTH_TEST)
            joint = self.model.pose(self.clip,self.t)[self.model.names.index(b["joint"])]
            radius = b.get("radius",.13*b.get("scale",1))
            prog["u_mvp"].write(gl(pv @ joint @ trs(b["center"],None,[radius]*3)))
            prog["u_color"].value = color
            prog["u_hasTex"].value = False
            self.wire.render(moderngl.LINES)
        if self.outlines:
            ctx.disable(moderngl.DEPTH_TEST)
            prog["u_hasTex"].value = False
            for m,color,shape in self.outlines(self.model.pose(self.clip,self.t)):
                prog["u_mvp"].write(gl(pv @ m))
                prog["u_color"].value = color
                (self.wire if shape=="sphere" else self.tube).render(moderngl.LINES)
        for b in self.layers.special_boxes:
            if "Launch" in b.get("statuses",()):
                joint = self.model.pose(self.clip,self.t)[self.model.names.index(b["joint"])]
                start = (joint @ [*b["center"],1])[:3]
                self.launch_arrow(pv,start,eye,{**customtitan.LAUNCH,**b.get("launch",{})})

    def launch_arrow(self,pv,start,eye,launch):
        """Red arrow: the launch's first direction (the target assumed in front, as the game
        throws away from the attacker; model forward is -Z, the titan's right -X). Longer = more power."""
        a,u = math.radians(launch["angle"]),math.radians(launch["up"])
        d = np.array([-math.sin(a)*math.cos(u),math.sin(u),-math.cos(a)*math.cos(u)])
        self.arrow_to(pv,start,d,min(4.,.6+launch["power"]/30),eye,(1,.25,.25,1))

    def arrow_to(self,pv,start,d,length,eye,color):
        """A flat arrow from start along unit direction d, turned to face the camera."""
        side = np.cross(d,eye-start)
        if np.linalg.norm(side)<1e-6:
            side = np.cross(d,[1,0,0])
        side /= np.linalg.norm(side)
        h,w = min(.5,length*.35),.06
        tip,neck = start+d*length,start+d*(length-h)
        points = [start-side*w,start+side*w,neck+side*w,start-side*w,neck+side*w,neck-side*w,
                  neck-side*h*.6,neck+side*h*.6,tip]
        v = np.array([[*p,0,0,1,1,1] for p in points],dtype="f4")
        self.ctx.disable(moderngl.DEPTH_TEST)
        self.arrow_buffer.write(v.tobytes())
        prog = self.program
        prog["u_mvp"].write(gl(pv))
        prog["u_color"].value = color
        prog["u_hasTex"].value = False
        self.arrow.render(moderngl.TRIANGLES)

    def mousePressEvent(self,e):
        self.last = e.position()

    def mouseMoveEvent(self,e):
        delta = e.position()-self.last
        self.last = e.position()
        self.yaw -= delta.x()*.01
        self.pitch = np.clip(self.pitch+delta.y()*.01,-1.45,1.45)
        self.update()

    def wheelEvent(self,e):
        self.distance = np.clip(self.distance*math.exp(-e.angleDelta().y()*.001),1,60)
        self.update()


def button(label, fn):
    b = QPushButton(label)
    b.setAutoDefault(False)
    b.clicked.connect(lambda:fn())
    return b


def choice(values, initial, fn):
    cb = QComboBox()
    cb.addItems(list(values))
    cb.setCurrentText(initial)
    cb.currentTextChanged.connect(fn)
    return cb


class Studio(QDialog):
    def __init__(self, win, titan):
        super().__init__(win)
        self.setWindowTitle("Custom Titan  /  "+titan["name"])
        self.resize(min(1390,win.width()),min(900,win.height()))
        self.cfg = copy.deepcopy(titan["custom_rig"])
        self.stats = dict(titan.get("stats",{}))
        titansize.defaults(self.cfg)
        self.model = titansize.load(self.cfg)
        customtitan.upgrade(self.cfg,self.model)
        actiontracks.migrate(self.cfg,self.model)
        self.step_index = 0
        self.stale = False          # the scale changed: the other tabs are rebuilt when one is opened
        self.gd = getattr(win,'gd',None) or core.GameData()
        titanpreview.recentre(self.gd,self.cfg,self.model)
        templates = getattr(win,"_templates",None) or self.gd.templates()
        self.projectiles = sorted({t["name"] for t in templates
                                   if t["name"].startswith("Weapons:Projectile:")})
        layout = QVBoxLayout(self)
        body = QHBoxLayout()
        layout.addLayout(body,1)
        left = QVBoxLayout()
        body.addLayout(left,1)
        self.preview = Preview(self.model,self.gd,self.cfg)
        left.addWidget(self.preview,1)
        bar = QHBoxLayout()
        self.play = button("Pause",self.toggle)
        self.clips = choice(self.model.clips,self.preview.clip,self.watch)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setRange(0,1000)
        self.seek.sliderMoved.connect(self.scrub)
        self.clock = QLabel()
        # Sound keys play as the playhead passes them (keysounds); the button mutes them.
        from .keysounds import KeySounds
        self.key_sounds = KeySounds(self,self.gd)
        self.sound_frame = None
        self.mute = QPushButton("🔊")
        self.mute.setCheckable(True)
        self.mute.setFixedWidth(34)
        self.mute.setToolTip("Sound keys play while the timeline plays. Click to mute.")
        def muted(on):
            self.key_sounds.enabled = not on
            self.mute.setText("🔇" if on else "🔊")
            if on:
                self.key_sounds.stop()
        self.mute.toggled.connect(muted)
        for w in (self.play,self.mute,self.clips,self.seek,self.clock):
            bar.addWidget(w)
        left.addLayout(bar)
        tip = QLabel("Drag to orbit   ·   Wheel to zoom   ·   Orange shows damage volumes   ·   Cyan marks effect origins   ·   "
                     "Main Settings: blue is the physics body, green the hurtboxes")
        tip.setWordWrap(True)
        left.addWidget(tip)
        self.tabs = QTabWidget()
        self.tabs.tabBar().setStyleSheet("QTabBar::tab {padding: 7px 8px;}")
        self.tabs.setMinimumWidth(570)
        body.addWidget(self.tabs)
        self.copied_keys = {}
        self.build_tabs()
        self.tabs.currentChanged.connect(self.tab_changed)
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel(f"Strong   /   {len(self.model.names)} bones   /   {len(self.model.clips)} clips"))
        bottom.addStretch()
        bottom.addWidget(button("Export GLB…",self.export))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)
        # Interpolate between game frames without changing the 30 Hz timeline.
        self.timer = QTimer(self,interval=16,timeout=self.tick)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.last = time.monotonic()
        self.timer.start()

    def tab_changed(self,index):
        if index<0 or getattr(self,"building",False):
            return
        tab = self.tabs.tabText(index)
        if self.stale and tab!=titanmain.TITLE:
            self.stale = False
            QTimer.singleShot(0,self.build_tabs)
        main = tab==titanmain.TITLE
        if main:
            self.main.refresh()
            if hasattr(self,"timer"):
                self.main.show_pose()
        self.preview.outlines = (lambda pose:titanmain.outlines(self,pose)) if main else None
        self.preview.layers.stars = self.main.star_place if main else None
        self.preview.layers.passive = tab==titanpassive.TITLE or getattr(self,"passive_always",True)
        self.preview.tattoos.on = tab=="Tattoos" or getattr(self,"tattoos_always",False)
        timelines = {"Heavy":"Heavy","Specials":"Special"}
        if tab=="Guard" and getattr(self,"guard_walk_page",False):
            self.preview.show_travel = False
            self.preview.show_mount_joints = False
            if hasattr(self,"timer"):
                self.watch(self.cfg["guard_walk_clip"])
            return
        if tab=="Guard":
            timelines["Guard"] = actiontracks.GUARD
        timelines["Forced Roll"] = roll.ACTION
        self.preview.show_travel = tab=="Combo" or tab in timelines
        self.preview.show_mount_joints = tab=="Mounts"
        self.preview.effect = None
        if tab==titanpassive.TITLE:
            self.passive.opened()
        if (tab=="Combo" or tab in timelines) and hasattr(self,"timer"):
            self.watch_action(self.combo_line.action if tab=="Combo" else timelines[tab])
        self.preview.update()

    def export(self):
        path,_ = QFileDialog.getSaveFileName(self,"Export rig and animations","Titan.glb","GLB (*.glb)")
        if path:
            from pathlib import Path
            Path(path).write_bytes(base64.b64decode(self.cfg["glb"]))

    def watch_action(self,action):
        clip = (self.cfg["combo"][int(action.split()[1])-1]["clip"] if action.startswith("Swipe ")
                else self.cfg["actions"][action])
        self.watch(clip,action)

    def watch(self,clip,action=None):
        self.preview.clip = clip
        self.preview.t = 0.
        self.preview.layers.time = 0.
        self.clips.blockSignals(True)
        self.clips.setCurrentText(clip)
        self.clips.blockSignals(False)
        self.preview.layers.action = action
        self.progress = 0.
        self.preview.effect = None
        if action in self.cfg.get("sound_keys",{}):
            self.key_sounds.prepare(k["sound"] for k in self.cfg["sound_keys"][action])
        # From the very start, so a key on frame 0 plays; decoding time doesn't count as playback.
        self.sound_frame = -1.
        self.last = time.monotonic()
        self.tick()

    def tick(self):
        now = time.monotonic()
        layers = self.preview.layers
        action = layers.action
        timeline = action in self.cfg["animation_keys"]
        length = (88/30 if action=="Jack" else customtitan.duration(self.cfg,action)/30 if timeline else
                  max(.001,self.model.duration(self.preview.clip)))
        self.progress = getattr(self,"progress",0.)
        if self.timer.isActive() and not self.seek.isSliderDown():
            self.progress = (self.progress+(now-self.last)/length)%1
            layers.time += now-self.last
        self.last = now
        self.seek.setValue(round(self.progress*1000))
        layers.frame = self.progress*length*30
        if self.timer.isActive() and timeline and self.progress==0 and self.sound_frame is not None:
            self.sound_frame = -1.            # (re)started at the beginning
        if self.timer.isActive() and timeline:
            from .keysounds import crossed
            for k in crossed(self.cfg.get("sound_keys",{}).get(action,[]),self.sound_frame,layers.frame):
                self.key_sounds.play(k["sound"])
            self.sound_frame = layers.frame
        else:
            self.sound_frame = None
        if timeline:
            clip,t = actiontracks.pose_at(self.cfg,self.model,action,layers.frame)
            self.preview.clip,self.preview.t = clip,t
            self.clips.blockSignals(True)
            self.clips.setCurrentText(clip)
            self.clips.blockSignals(False)
        else:
            self.preview.t = self.progress*(self.model.duration(self.preview.clip) if action=="Jack" else length)
        for line in self.timelines:
            if line.action==action:
                line.cursor = layers.frame
                line.update()
        self.clock.setText(f"{self.progress*length:.2f} / {length:.2f} s")
        self.preview.update()

    def toggle(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play.setText("Play")
            self.key_sounds.stop()
        else:
            self.last = time.monotonic()
            self.timer.start()
            self.play.setText("Pause")

    def scrub(self,n):
        if self.timer.isActive():
            self.toggle()
        self.progress = min(.999999,n/1000)
        self.preview.layers.time = self.progress*(customtitan.duration(self.cfg,self.preview.layers.action)/30
            if self.preview.layers.action in self.cfg["animation_keys"] else self.model.duration(self.preview.clip))
        self.tick()

    def build_tabs(self):
        self.building = True
        self.timelines = []
        self.rider_boxes = {}
        page = self.tabs.currentIndex()
        while self.tabs.count():
            w = self.tabs.widget(0)
            self.tabs.removeTab(0)
            w.deleteLater()
        def form(title):
            w = QWidget()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(w)
            self.tabs.addTab(scroll,title)
            f = QFormLayout(w)
            f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            return f
        def clip_row(f,label,record,key,action=None):
            def change(value):
                record[key] = value
                self.watch(value,action)
            row = QHBoxLayout()
            row.addWidget(choice(self.model.clips,record[key],change),1)
            row.addWidget(button("View",lambda:self.watch(record[key],action)))
            f.addRow(label,row)
        cfg = self.cfg
        self.main = titanmain.MainSettings(self,form(titanmain.TITLE))
        f = form("Actions")
        for key in cfg["actions"]:
            if key not in ("Heavy","Special",actiontracks.GUARD,roll.ACTION):
                label = {"Jack":"Jacking reaction","Jack roar":"Jack roar (slow-mo jack)"}.get(key,key)
                clip_row(f,label,cfg["actions"],key,key)
        f = form("Combo")
        self.combo_form(f)
        self.passive = titanpassive.PassiveEffects(self,form(titanpassive.TITLE))
        f = form("Tutorial")
        info = cfg["tutorial"]
        for key,label in (("title","Titan name"),("name","Combo name"),("special","Special name")):
            field = QLineEdit(info[key])
            field.setMaxLength(127)
            field.textChanged.connect(lambda text,k=key:info.update({k:text}))
            f.addRow(label,field)
        f.addRow(QLabel("Combo inputs on the in-game tutorial screen"))
        editor = QPlainTextEdit(info["text"])
        editor.setMinimumHeight(130)
        editor.textChanged.connect(lambda:info.update(text=editor.toPlainText()))
        f.addRow(button("West   X / □",lambda:editor.insertPlainText("[West]")),
                 button("North   Y / △",lambda:editor.insertPlainText("[North]")))
        f.addRow(editor)
        f.addRow(QLabel("The game supplies the special button and controller icons."))
        f = form("Behavior")
        self.behavior_form(f)
        slow = QCheckBox("Slow-motion jacking (first jack, then sometimes, like other titans)")
        slow.setChecked(cfg.get("slow_mo_jack",True))
        slow.setToolTip("Uncheck to always use the quick jack without slow motion.")
        slow.toggled.connect(lambda on:cfg.update(slow_mo_jack=on))
        f.addRow(slow)
        toggle = QCheckBox("Unkillable - recover when the stun timer expires")
        toggle.setChecked(cfg["unkillable"])
        toggle.toggled.connect(lambda on:cfg.update(unkillable=on))
        f.addRow(toggle)
        self.voice_form(form("Sounds"))
        self.timelines.append(Timeline(self,form("Heavy"),"Heavy"))
        self.mount_form(form("Mounts"))
        self.timelines.append(Timeline(self,form("Specials"),"Special"))
        self.guard_form(form("Guard"))
        self.forced_roll_form(form("Forced Roll"))
        titantattoo.form(self,form("Tattoos"))
        self.tabs.setCurrentIndex(max(0,page))
        self.building = False
        self.tab_changed(max(0,page))

    def behavior_form(self,f):
        """Who drives the titan while nobody rides it: its own behavior graph, or one of the game's AIs."""
        cfg = self.cfg
        labels = ["Behavior graph"]+["Game AI: "+name for name in customtitan.AI]
        self.controlled = choice(labels,labels[0] if cfg["behavior_on"] else "Game AI: "+cfg["ai"],lambda _text:show())
        self.controlled.setToolTip("Behavior graph: you build what the titan does below.\n"
                                   "Game AI: it thinks like a Spike, Parafox, Scorporilla or Uka Uka.")
        f.addRow("Controlled by",self.controlled)
        self.graph = behaviorgraph.BehaviorEditor(cfg,self,self.graph_attack)
        f.addRow(self.graph)
        patrol = QWidget()
        g = QFormLayout(patrol)
        g.setContentsMargins(0,0,0,0)
        radius = QDoubleSpinBox()
        radius.setRange(1,150)
        radius.setValue(cfg.get("patrol_radius",10.0))
        radius.valueChanged.connect(lambda value:cfg.update(patrol_radius=value))
        g.addRow("Patrol radius",radius)
        f.addRow(patrol)
        def show():
            i = self.controlled.currentIndex()
            cfg["behavior_on"] = i==0
            if i:
                cfg["ai"] = list(customtitan.AI)[i-1]
            self.graph.setVisible(i==0)
            patrol.setVisible(cfg["ai"]=="Patrol" and i>0)
        show()

    def graph_attack(self,kind):
        """An Attack or Guard node was clicked: play it. A full combo shows its first step."""
        step = behavior.STEP.match(kind)
        action = (f"Swipe {min(int(step[1]),len(self.cfg['combo']))}" if step else
                  {"heavy":"Heavy","special":"Special","guard":actiontracks.GUARD,"block":"Block"}.get(kind,"Swipe 1"))
        if not getattr(self,"building",False) and (action.startswith("Swipe ") or self.cfg["actions"].get(action)):
            self.watch_action(action)

    def combo_form(self,f):
        cfg = self.cfg
        combo = cfg["combo"]
        def resize(add):
            banks = ("effects","timeline_frames","animation_keys","attack_events","timeline_rows","move_keys",
                     "sound_keys")
            if add:
                source = f"Swipe {self.step_index+1}"
                combo.append(copy.deepcopy(combo[self.step_index]))
                dest = f"Swipe {len(combo)}"
                for bank in banks:
                    if source in cfg[bank]:
                        cfg[bank][dest] = copy.deepcopy(cfg[bank][source])
                self.step_index = len(combo)-1
            elif len(combo)>1:
                combo.pop(self.step_index)
                for bank in banks:
                    data = cfg[bank]
                    for i in range(self.step_index+1,len(combo)+1):
                        item = data.pop(f"Swipe {i+1}",None)
                        data.pop(f"Swipe {i}",None)
                        if item is not None:
                            data[f"Swipe {i}"] = item
                    data.pop(f"Swipe {len(combo)+1}",None)
                self.step_index = min(self.step_index,len(combo)-1)
            self.build_tabs()
        picker = QComboBox()
        picker.addItems([f"Step {i+1}" for i in range(len(combo))])
        picker.setCurrentIndex(self.step_index)
        remove = button("Remove",lambda:resize(False))
        remove.setEnabled(len(combo)>1)
        f.addRow(row(picker,button("+ Duplicate step",lambda:resize(True)),remove,
                     check("Infinite",cfg.get("infinite",False),lambda v:cfg.update(infinite=v))))
        def update(key,value):
            combo[self.step_index][key] = value
            self.preview.update()
        step = combo[self.step_index]
        inputs = choice(["West","North"],step["button"],lambda v:update("button",v))
        inputs.setToolTip("West = X / Square, North = Y / Triangle")
        wait = spin(step.get("wait",0),0,.5,lambda v:update("wait",v),.05)
        wait.setSuffix(" s")
        f.addRow(row(inputs,QLabel("Wait"),wait))
        tip = QLabel("Forward movement: add a Move key on the timeline below (also on Heavy and Specials).")
        tip.setWordWrap(True)
        f.addRow(tip)
        self.combo_line = Timeline(self,f,f"Swipe {self.step_index+1}")
        self.timelines.append(self.combo_line)
        def select(index):
            self.step_index = index
            step = combo[index]
            inputs.setCurrentText(step["button"])
            wait.setValue(step.get("wait",0))
            self.combo_line.bind(f"Swipe {index+1}")
            self.watch_action(self.combo_line.action)
        picker.currentIndexChanged.connect(select)

    def guard_form(self,f):
        """Guard: a drop-down between the guard attack (Scorporilla's jab out of a block, a timeline) and the
        guard walk (Battler's walking block: a loop clip and a speed). Each stays grayed out until turned on."""
        from PySide6.QtWidgets import QStackedWidget
        cfg = self.cfg
        actiontracks.migrate_guard(cfg,self.model)
        kind = QComboBox()
        kind.addItems(["Guard attack","Guard walk"])
        f.addRow("Guard",kind)
        lockon = QCheckBox("Aim lock on special")
        lockon.setChecked(bool(cfg.get("lockon_special")))
        lockon.setToolTip("Like Parafox / Eelectric: hold special to aim, tap special to lock enemies, release to "
                          "fire. Then turn on 'Lock on features' on one Projectile, Ground Trail or Ground Radius "
                          "key in the Special tab.")
        lockon.toggled.connect(lambda v:cfg.update(lockon_special=v))
        f.addRow(lockon)
        pages = QStackedWidget()
        f.addRow(pages)
        # Guard attack
        page = QWidget()
        a = QFormLayout(page)
        a.setContentsMargins(0,0,0,0)
        a.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        pages.addWidget(page)
        enable = QPushButton()
        enable.setCheckable(True)
        enable.setChecked(cfg["guard_attack"])
        a.addRow(enable)
        tip = QLabel("Like Scorporilla: while you block with this titan, press West (X / □) to hit back out of the "
                     "block. The AI hits back with it too after holding its block for a moment. Plays the model's own "
                     "guard attack clip (e.g. GuardAttack) when it has one, else a copy of combo step 1; edit it on "
                     "the timeline like the other attacks.")
        tip.setWordWrap(True)
        a.addRow(tip)
        box = QWidget()
        inner = QFormLayout(box)
        inner.setContentsMargins(0,0,0,0)
        inner.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        a.addRow(box)
        aim = QCheckBox("Guard aim")
        aim.setChecked(bool(cfg.get("guard_aim")))
        aim.setToolTip("Like Eelectric, Parafox and Stinky: while you block, an aiming cursor shows (move it with "
                       "the stick); the guard attack's Projectile keys fly where you aim - Straight ones in a line, "
                       "Lob ones on the game's arc onto the spot. Launch point, launcher, follow ground and speed "
                       "apply; the front arrow, auto aim and delay are not used. Can't be on together with "
                       "Guard walk: turning one on turns the other off.")
        inner.addRow(aim)
        self.timelines.append(Timeline(self,inner,actiontracks.GUARD))
        def toggled(on):
            cfg["guard_attack"] = on
            enable.setText("Guard attack ON   ·   click to turn it off" if on else "Enable guard attack")
            box.setEnabled(on)
            tip.setEnabled(on)
        toggled(cfg["guard_attack"])
        enable.toggled.connect(toggled)
        # Guard walk
        page = QWidget()
        w = QFormLayout(page)
        w.setContentsMargins(0,0,0,0)
        w.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        pages.addWidget(page)
        walk_on = QCheckBox("Enable guard walk")
        walk_on.setChecked(cfg["guard_walk"])
        w.addRow(walk_on)
        note = QLabel("Like Battler: while you block with this titan, move the stick to walk and turn without "
                      "dropping the block. Standing still plays the Block clip (Actions tab); moving plays the loop "
                      "below. You can still guard attack while walking.")
        note.setWordWrap(True)
        w.addRow(note)
        walk_box = QWidget()
        settings = QFormLayout(walk_box)
        settings.setContentsMargins(0,0,0,0)
        w.addRow(walk_box)
        def pick(clip):
            cfg["guard_walk_clip"] = clip
            self.watch(clip)
        clips = QHBoxLayout()
        clips.addWidget(choice(self.model.clips,cfg["guard_walk_clip"],pick),1)
        clips.addWidget(button("View",lambda:self.watch(cfg["guard_walk_clip"])))
        settings.addRow("Walk loop",clips)
        speed = QDoubleSpinBox()
        speed.setRange(.5,50)
        speed.setSingleStep(.5)
        speed.setDecimals(2)
        speed.setSuffix(" units/s")
        speed.setValue(cfg["guard_walk_speed"])
        speed.setToolTip("Top walking speed while blocking (Battler walks at 6, the titan's normal run is about 11). "
                         "The loop plays at its own rate at this speed.")
        speed.valueChanged.connect(lambda v:cfg.update(guard_walk_speed=v))
        settings.addRow("Walk speed",speed)
        def walk_toggled(on):
            cfg["guard_walk"] = on
            walk_box.setEnabled(on)
            note.setEnabled(on)
        # Guard aim and guard walk can't both be on (the stick would walk and aim at once).
        if cfg["guard_walk"] and cfg.get("guard_aim"):
            cfg["guard_aim"] = False
            aim.setChecked(False)
        def aim_toggled(on):
            cfg["guard_aim"] = on
            if on and walk_on.isChecked():
                walk_on.setChecked(False)
        def walk_exclusive(on):
            if on and aim.isChecked():
                aim.setChecked(False)
        aim.toggled.connect(aim_toggled)
        walk_on.toggled.connect(walk_exclusive)
        walk_toggled(cfg["guard_walk"])
        walk_on.toggled.connect(walk_toggled)
        def switch(index):
            pages.setCurrentIndex(index)
            self.guard_walk_page = index==1
            self.tab_changed(self.tabs.currentIndex())
        kind.currentIndexChanged.connect(switch)
        self.guard_walk_page = False

    def rolling_clip(self):
        """The model's rolling clip; one is made from Idle when it has none (roll.generate)."""
        found = roll.clip(self.model)
        if found:
            return found
        old = list(self.model.clips)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = roll.generate(self.model,self.cfg["actions"]["Idle"])
            titansize.store(self.cfg,self.model)
        finally:
            QApplication.restoreOverrideCursor()
        for box in self.findChildren(QComboBox):        # every clip list
            if [box.itemText(i) for i in range(box.count())]==old:
                box.addItem(found)
        return found

    def forced_roll_form(self,f):
        """Forced Roll: on slide floors (the mask-grind sections) the jacked titan rolls like Rhinoroller."""
        cfg = self.cfg
        enable = QPushButton()
        enable.setCheckable(True)
        enable.setChecked(bool(cfg["forced_roll"]))
        f.addRow(enable)
        tip = QLabel("Like Rhinoroller: when the jacked titan comes onto a slide floor (the parts of a level where "
                     "Crash has to ride his mask), it is forced to roll until it is off it. The timeline repeats for "
                     "as long as it rolls and takes VFX, Hitbox and Sound keys.")
        tip.setWordWrap(True)
        f.addRow(tip)
        box = QWidget()
        inner = QFormLayout(box)
        inner.setContentsMargins(0,0,0,0)
        inner.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        f.addRow(box)
        def show():
            line.fit_roll()
            self.watch_action(roll.ACTION)
        def pick(clip):
            cfg["forced_roll_clip"] = clip
            show()
        clips = choice(self.model.clips,cfg["forced_roll_clip"],pick)
        row = QHBoxLayout()
        row.addWidget(clips,1)
        row.addWidget(button("View",lambda:self.watch_action(roll.ACTION)))
        inner.addRow("Rolling clip",row)
        self.roll_speed = QDoubleSpinBox()
        self.roll_speed.setRange(.05,20)
        self.roll_speed.setSingleStep(.1)
        self.roll_speed.setSuffix(" ×")
        self.roll_speed.setKeyboardTracking(False)
        self.roll_speed.setValue(cfg["forced_roll_speed"])
        self.roll_speed.setToolTip("How fast the clip plays, rounded so that whole turns fill the timeline and the "
                                   "roll repeats without a jump. How fast the titan travels is the game's.")
        def set_speed(value):
            cfg["forced_roll_speed"] = value
            show()
        inner.addRow("Clip speed",self.roll_speed)
        rider_controls(self,inner,roll.ACTION)
        line = Timeline(self,inner,roll.ACTION)
        self.timelines.append(line)
        self.roll_speed.valueChanged.connect(set_speed)
        def toggled(on):
            cfg["forced_roll"] = on
            enable.setText("Forced roll ON   ·   click to turn it off" if on else "Enable forced roll")
            box.setEnabled(on)
            tip.setEnabled(on)
        def switched(on):
            if on and roll.clip(self.model) is None:
                clips.setCurrentText(self.rolling_clip())
            if on and not cfg.get("forced_roll_used"):
                # The first time: Roller's own hit for the whole roll, to start from.
                cfg["forced_roll_used"] = True
                if not line.keys():
                    line.add("Hitbox")
                    line.key.update(frame=0,active=line.frames,row=0)
                    line.key["volume"] = dict(copy.deepcopy(roll.VOLUME),joint="Pelvis",center=[0.,0.,0.])
                    line.refresh(0)
            toggled(on)
            self.watch_action(roll.ACTION)
        toggled(bool(cfg["forced_roll"]))
        enable.toggled.connect(switched)
        self.enable_forced_roll = enable

    def save(self):
        try:
            for i,action in enumerate(actiontracks.actions(self.cfg)):
                cfg = self.cfg
                frames = customtitan.duration(cfg,action)
                actiontracks.validate(cfg,action,frames)
                attacks = actiontracks.attacks(cfg,action)
                customtitan.special_plan(dict(cfg,special_events=attacks,timeline_frames={"Special":frames}))
                for e in attacks:
                    if e["mode"]=="Projectile" and e["projectile"] not in self.projectiles:
                        raise ValueError(f"Choose a replacement for the missing projectile in {action}.")
                animations = sorted(cfg["animation_keys"][action],key=lambda k:k["frame"])
                clip = animations[0]["clip"] if animations else cfg["actions"]["Idle"]
                if action.startswith("Swipe "):
                    step = cfg["combo"][i]
                    step["clip"] = clip
                    step.pop("hit",None)
                    step.pop("projectile",None)
                    if len(attacks)==1 and attacks[0]["mode"]=="Projectile":
                        step["projectile"] = attacks[0]["projectile"]
                else:
                    cfg["actions"][action] = clip
            cfg.pop("hits",None)
            cfg.pop("boxes",None)
            customtitan.tutorial(self.cfg["tutorial"])
            titantattoo.check(self.cfg)
        except ValueError as e:
            QMessageBox.warning(self,"Custom Titan",str(e))
            return
        self.accept()

    def mount_form(self,form):
        preview = self.preview
        def upload():
            path,_ = QFileDialog.getOpenFileName(self,"Import mask","","Mask (*.glb *.gltf *.obj)")
            if path:
                try:
                    data = titanparts.import_mask(path)
                    self.cfg["mask"].update(data=data,preset="Uploaded")
                    preview.layers.visible["mask"] = True
                    self.build_tabs()
                    preview.update()
                except Exception as e:
                    QMessageBox.warning(self,"Import mask",str(e))
        def controls(key,title,presets):
            part = self.cfg[key]
            show = QCheckBox("Show "+title+" in preview")
            show.setChecked(preview.layers.visible[key])
            show.toggled.connect(lambda on:(preview.layers.visible.update({key:on}),preview.update()))
            form.addRow(show)
            if key=="rider":
                self.show_rider = show
                def jump():
                    show.setChecked(True)
                    self.watch(self.cfg["actions"]["Jack"],"Jack")
                form.addRow(button("Preview jacking",jump))
            def change(field,value):
                part[field] = value
                show.setChecked(True)
                preview.update()
            row = QHBoxLayout()
            row.addWidget(choice(presets,part["preset"],lambda s:change("preset",s)),1)
            if key=="mask":
                row.addWidget(button("Import mask…",upload))
            form.addRow("Sitting animation" if key=="rider" else "Mask model",row)
            form.addRow("Attach to",choice(self.model.names,part["joint"],lambda s:change("joint",s)))
            for field,label in (("center","Position"),("rotation","Rotation"),("scale","Scale")):
                if field not in part:
                    continue
                row = QHBoxLayout()
                for i,x in enumerate([part[field]] if field=="scale" else part[field]):
                    spin = QDoubleSpinBox() if field=="scale" else AxisSpin()
                    spin.setDecimals(3)
                    spin.setRange(.001 if field=="scale" else -360,360)
                    spin.setSingleStep(.05)
                    spin.setValue(x)
                    if field!="scale":
                        spin.setPrefix("XYZ"[i]+"  ")
                    if field=="rotation":
                        spin.setSuffix("°")
                    def edit(v,k=field,j=i):
                        if k=="scale":
                            change(k,v)
                        else:
                            values = part[k].copy()
                            values[j] = v
                            change(k,values)
                    spin.valueChanged.connect(edit)
                    row.addWidget(spin)
                form.addRow(label,row)
        controls("rider","Crash",titanparts.SEATS)
        form.addRow(QLabel("Yellow rings mark Crash’s attachment bone. Crash pivots at the hips.\n"
                           "Position and Rotation use the titan’s own axes, however the bone is turned."))
        controls("mask","mask",["None",*titanparts.MASKS]+(["Uploaded"] if "data" in self.cfg["mask"] else []))
        form.addRow(QLabel("Pink rings mark the mask’s attachment bone."))

    def voice_form(self,form):
        """The titan's voice, as the game plays it (titanvoice): each line fires on the same events as a stock
        titan's and picks one of its clips at random. Sound effects (whooshes, impacts, blocks, jacking,
        footsteps) are Spike's own and need no setup."""
        from pathlib import Path
        import winsound
        lines = self.cfg["voice_lines"]
        intro = QLabel("Voice lines play at the same moments as a stock titan's, and the game picks one clip at "
                       "random each time, so add several clips for variety. Attack sounds (whooshes, impacts) "
                       "are Sound keys on the Combo, Heavy and Specials timelines.\nClips: any game sound or "
                       "dialogue, or a 16-bit PCM WAV up to 30 s.")
        intro.setWordWrap(True)
        form.addRow(intro)
        def play(clip):
            try:
                path = Path(core.WORKING)/"studio_voice.wav"
                winsound.PlaySound(None,0)
                path.write_bytes(titanvoice.wav(self.gd,clip,core.VGMSTREAM))
                winsound.PlaySound(str(path),winsound.SND_FILENAME|winsound.SND_ASYNC)
            except Exception as e:
                QMessageBox.warning(self,"Voice clip",str(e))
        for line,label,_events in titanvoice.LINES:
            clips = lines.setdefault(line,[])
            box = QVBoxLayout()
            hint = QLabel(titanvoice.HELP[line])
            hint.setWordWrap(True)
            box.addWidget(hint)
            items = QListWidget()
            items.setMaximumHeight(92)
            def refresh(items=items,clips=clips):
                items.clear()
                for clip in clips:
                    items.addItem(titanvoice.clip_name(clip))
                if not clips:
                    items.addItem("(silent)")
            refresh()
            box.addWidget(items)
            row = QHBoxLayout()
            def add_game(line=line,label=label,clips=clips,refresh=refresh):
                from .clippicker import ClipPicker
                import os
                index = titanvoice.clip_index(self.gd,os.path.join(core.CACHE,"clip_index.json"))
                picker = ClipPicker(self,index,play,f"{label}: add game clips",titanvoice.SUGGEST.get(line,()))
                if picker.exec():
                    clips.extend(n for n in picker.selected() if n not in clips)
                    refresh()
            def add_wav(clips=clips,refresh=refresh):
                path,_ = QFileDialog.getOpenFileName(self,"Voice clip","","WAV (*.wav)")
                if path:
                    try:
                        data = Path(path).read_bytes()
                        titanvoice.check_wav(data)
                        clips.append(dict(name=Path(path).name,wav=base64.b64encode(data).decode()))
                        refresh()
                    except Exception as e:
                        QMessageBox.warning(self,"Voice clip",str(e))
            def selected(items=items,clips=clips):
                i = items.currentRow()
                return i if 0<=i<len(clips) else (len(clips)-1 if clips else None)
            def remove(clips=clips,refresh=refresh,selected=selected):
                i = selected()
                if i is not None:
                    clips.pop(i)
                    refresh()
            def listen(clips=clips,selected=selected):
                i = selected()
                if i is not None:
                    play(clips[i])
            for name,fn in [("+ Game",add_game),("+ WAV",add_wav),("Play",listen),("Remove",remove)]:
                w = button(name,fn)
                w.setMaximumWidth(70)
                row.addWidget(w)
            row.addStretch(1)
            box.addLayout(row)
            form.addRow(label,box)
