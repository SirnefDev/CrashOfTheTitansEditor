"""The node editor in the titan studio's Behavior tab (cotlib/behavior.py holds the data and its rules).

GraphView draws a graph dict and edits it in place; BehaviorEditor adds the buttons, the selected node's settings and
the list of things that won't do anything in the game."""
import copy

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGraphicsItem,
    QGraphicsPathItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QToolTip, QVBoxLayout, QWidget)
from cotlib import behavior

COLOURS = {"radius": "#3d7fc4", "walk": "#3c9a5f", "return": "#3c9a5f", "attack": "#c4503d", "guard": "#a0527a",
           "detect": "#2f8f9d", "damage": "#2f8f9d", "guardhit": "#2f8f9d", "and": "#7a68b8", "or": "#7a68b8", "not": "#7a68b8",
           "chance": "#b98a2c"}
GROUPS = (("When", ("radius", "detect", "damage", "guardhit")), ("Do", ("walk", "return", "attack", "guard")),
          ("Logic", ("and", "or", "not", "chance")))
HELP = {
    "radius": "Gives a signal while Crash is inside the radius.\nInverted: while he is outside it.\n"
              "It moves with the titan. Fixed location: it stays around the spot where the titan spawned.",
    "walk": "Walks to Crash while it gets a signal.\nInverted: walks away from him.",
    "return": "Walks back to the spot where the titan spawned when it gets a signal, all the way even if the signal is\n"
              "gone sooner. A newer signal for a Walk node takes over.",
    "attack": "Attacks when it gets a signal.\nGives a short signal of its own when the attack has been performed "
              "(not when Crash interrupts it).",
    "guard": "Puts its guard up when it gets a signal, for the seconds you set.\nGives a short signal of its own when "
             "that time is over. A new signal for an Attack ends the guard early.",
    "detect": "Watches what Crash does and gives a short signal when he does it, also with a titan he rides.\n"
              "It then waits the seconds you set before it looks again.",
    "damage": "Gives a short signal when Crash hurts the titan.",
    "guardhit": "Gives a short signal when Crash hits the titan's guard.",
    "and": "Gives a signal while ALL wires into it have one.",
    "or": "Gives a signal while ANY wire into it has one.",
    "not": "Gives a signal while it gets none.",
    "chance": "Rolls the dice when a signal comes in, and lets it through with this chance.",
}
SECTIONS = {"When": "Nodes that notice something and give a signal.", "Do": "Nodes that make the titan do something.",
            "Logic": "Nodes that combine or change signals."}
WIDTH, HEAD, PORT, GRID = 130, 24, 6, 10
TIP = ("Drag from a node's right dot to another node's left dot to connect them   ·   Right-click to add   ·   "
       "Del removes   ·   Wheel zooms, middle button moves the view")


def list_nodes(menu, kinds, add):
    """Fill a section's drop-down list. add(kind)"""
    menu.setToolTipsVisible(True)
    for kind in kinds:
        dot = QPixmap(10, 10)
        dot.fill(QColor(COLOURS[kind]))
        menu.addAction(QIcon(dot), behavior.TYPES[kind][0], lambda k=kind: add(k)).setToolTip(HELP[kind])


def summary(n):
    k = n["type"]
    if k == "radius":
        if n.get("fixed"):
            return f"{'Beyond' if n['inverted'] else 'Within'} {n['radius']:g}, fixed"
        return f"Crash {'beyond' if n['inverted'] else 'within'} {n['radius']:g}"
    if k == "walk":
        return "Away from Crash" if n["inverted"] else "Toward Crash"
    if k == "return":
        return "To its spawn spot"
    if k == "attack":
        return behavior.label("attack", n["attack"])
    if k == "guard":
        return f"For {n['seconds']:g} s"
    if k == "detect":
        return behavior.label("action", n["action"]).split(" (")[0]
    if k == "chance":
        return f"{n['percent']:g} %"
    return {"and": "All signals on", "or": "Any signal on", "not": "No signal", "damage": "Crash hurts it",
            "guardhit": "Crash hits its guard"}[k]


class NodeItem(QGraphicsItem):
    def __init__(self, view, node):
        super().__init__()
        self.view, self.node, self.warning = view, node, ""
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setPos(node["x"], node["y"])
        self.setZValue(1)
        self.height = HEAD+30

    def boundingRect(self):
        return QRectF(-PORT-3, -3, WIDTH+2*PORT+6, self.height+6)

    def shape(self):
        path = QPainterPath()
        path.addRect(self.boundingRect())
        return path

    def port(self, out):
        """Middle of the left (in) or right (out) dot, in the scene."""
        return self.mapToScene(QPointF(WIDTH if out else 0, self.height/2))

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and not self.view.loading:
            return QPointF(round(value.x()/GRID)*GRID, round(value.y()/GRID)*GRID)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.node.update(x=self.x(), y=self.y())
            self.view.place_wires()
        return super().itemChange(change, value)

    def paint(self, p, _option, _widget=None):
        _title, takes, gives, _s = behavior.TYPES[self.node["type"]]
        colour = QColor(COLOURS[self.node["type"]])
        body = QRectF(0, 0, WIDTH, self.height)
        path = QPainterPath()
        path.addRoundedRect(body, 6, 6)
        p.fillPath(path, QColor("#2a2f3a"))
        p.save()
        p.setClipPath(path)
        p.fillRect(QRectF(0, 0, WIDTH, HEAD), colour)
        p.restore()
        p.setPen(QPen(QColor("white") if self.isSelected() else QColor("#f2b028") if self.warning else colour.darker(140),
                      2 if self.isSelected() or self.warning else 1))
        p.drawPath(path)
        p.setPen(QColor("white"))
        title = self.node.get("name") or _title+(" (inverted)" if self.node.get("inverted") else "")
        font = p.font()
        font.setBold(True)
        p.setFont(font)
        title = p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, WIDTH-18)
        p.drawText(QRectF(9, 0, WIDTH-18, HEAD), Qt.AlignmentFlag.AlignVCenter, title)
        font.setBold(False)
        p.setFont(font)
        p.setPen(QColor("#d9dde6"))
        p.drawText(QRectF(12, HEAD, WIDTH-24, self.height-HEAD), Qt.AlignmentFlag.AlignVCenter, summary(self.node))
        p.setPen(QPen(QColor("#15171c"), 1.5))
        p.setBrush(QColor("#d9dde6"))
        for shown, x in ((takes, 0), (gives, WIDTH)):
            if shown:
                p.drawEllipse(QPointF(x, self.height/2), PORT, PORT)


class WireItem(QGraphicsPathItem):
    def __init__(self, wire):
        super().__init__()
        self.wire = wire
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)

    def shape(self):
        stroke = QPainterPathStroker()
        stroke.setWidth(12)
        return stroke.createStroke(self.path())

    def paint(self, p, _option, _widget=None):
        p.setPen(QPen(QColor("white") if self.isSelected() else QColor("#8fb8dd"), 3 if self.isSelected() else 2))
        p.drawPath(self.path())


def curve(a, b):
    """From a node's right dot to a left dot. A wire that goes back passes below both nodes."""
    path = QPainterPath(a)
    if b.x() >= a.x()+10:
        bend = max(30., (b.x()-a.x())/2)
        path.cubicTo(a+QPointF(bend, 0), b-QPointF(bend, 0), b)
    else:
        low = max(a.y(), b.y())+60
        middle = QPointF((a.x()+b.x())/2, low)
        path.cubicTo(a+QPointF(60, 0), QPointF(a.x()+40, low), middle)
        path.cubicTo(QPointF(b.x()-40, low), b-QPointF(60, 0), b)
    return path


class GraphView(QGraphicsView):
    changed = Signal()              # the graph was edited
    picked = Signal(object)         # the one selected node, or None

    def __init__(self, graph, parent=None):
        self.stage = QGraphicsScene()
        super().__init__(self.stage, parent)
        self.graph, self.nodes, self.wires = graph, {}, []
        self.loading = False
        self.pull = None            # (node item, from its right dot) while a wire is being drawn
        self.pan = None
        self.past, self.future, self.saved = [], [], copy.deepcopy(graph)
        self.ghost = QGraphicsPathItem()
        self.ghost.setPen(QPen(QColor("#f2b028"), 2, Qt.PenStyle.DashLine))
        self.ghost.setZValue(2)
        self.stage.addItem(self.ghost)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSceneRect(-4000, -4000, 8000, 8000)
        self.setMinimumHeight(300)
        self.fitted = False
        self.stage.selectionChanged.connect(self.selection)
        self.load()

    # -- the graph and its items
    def load(self, keep=()):
        """Draw the graph afresh. keep: ids that stay selected."""
        self.loading = True
        self.stage.blockSignals(True)
        for item in [*self.nodes.values(), *self.wires]:
            self.stage.removeItem(item)
        self.nodes = {n["id"]: NodeItem(self, n) for n in self.graph["nodes"]}
        self.wires = [WireItem(w) for w in self.graph["wires"]]
        for item in [*self.wires, *self.nodes.values()]:
            self.stage.addItem(item)
        for i in keep:
            if i in self.nodes:
                self.nodes[i].setSelected(True)
        self.stage.blockSignals(False)
        self.loading = False
        self.place_wires()
        self.selection()

    def place_wires(self):
        if self.loading:
            return
        for w in self.wires:
            a, b = w.wire
            w.setPath(curve(self.nodes[a].port(True), self.nodes[b].port(False)))

    def commit(self):
        """Call after an edit: remembers the graph before it, for Undo."""
        if self.graph != self.saved:
            self.past.append(self.saved)
            self.future.clear()
            self.saved = copy.deepcopy(self.graph)
            self.changed.emit()

    def replace(self, graph):
        for key in ("nodes", "wires"):
            self.graph[key][:] = copy.deepcopy(graph[key])
        self.graph["next"] = max(self.graph.get("next", 1), graph.get("next", 1))

    def step(self, source, target):
        if source:
            target.append(self.saved)
            self.replace(source.pop())
            self.saved = copy.deepcopy(self.graph)
            self.load()
            self.changed.emit()

    def undo(self):
        self.step(self.past, self.future)

    def redo(self):
        self.step(self.future, self.past)

    def start_from(self, kind):
        self.replace(behavior.starter(kind, self.graph.get("next", 1)))
        self.commit()
        self.load()
        self.fit()

    def add(self, kind, at=None):
        if at is None:              # a free spot near the middle of the view
            at = self.mapToScene(self.viewport().rect().center())-QPointF(WIDTH/2, HEAD)
            taken = [i.sceneBoundingRect() for i in self.nodes.values()]
            while any(r.intersects(QRectF(at.x(), at.y(), WIDTH, HEAD+30)) for r in taken):
                at += QPointF(0, HEAD+50)
        n = behavior.add(self.graph, kind, round(at.x()/GRID)*GRID, round(at.y()/GRID)*GRID)
        self.commit()
        self.load([n["id"]])
        self.ensureVisible(self.nodes[n["id"]])
        return n

    def connect_nodes(self, a, b):
        why = behavior.connect(self.graph, a, b)
        if not why:
            self.commit()
            self.load([i.node["id"] for i in self.selected()])
        return why

    def selected(self):
        return [i for i in self.stage.selectedItems() if isinstance(i, NodeItem)]

    def selection(self):
        items = self.selected()
        self.picked.emit(items[0].node if len(items) == 1 else None)

    def remove(self):
        items = self.stage.selectedItems()
        for i in items:
            if isinstance(i, WireItem) and i.wire in self.graph["wires"]:
                self.graph["wires"].remove(i.wire)
        behavior.remove(self.graph, [i.node["id"] for i in items if isinstance(i, NodeItem)])
        self.commit()
        self.load()

    def duplicate(self):
        new = {}
        for i in self.selected():
            n = behavior.add(self.graph, i.node["type"], i.node["x"]+30, i.node["y"]+80)
            n.update({k: v for k, v in i.node.items() if k not in ("id", "x", "y", "name")})
            if "name" in n:
                n["name"] = behavior.free_name(self.graph, i.node["name"], n["id"])
            new[i.node["id"]] = n["id"]
        for a, b in list(self.graph["wires"]):
            if a in new and b in new:
                behavior.connect(self.graph, new[a], new[b])
        self.commit()
        self.load(new.values())

    def refresh(self, warnings):
        for i, item in self.nodes.items():
            item.warning = warnings.get(i, "")
            item.setToolTip(HELP[item.node["type"]]+("\n\n"+item.warning if item.warning else ""))
            item.update()

    # -- the view
    def sizeHint(self):
        return QSize(540, 340)      # not the whole scene

    def fit(self):
        if not self.nodes:
            self.resetTransform()
            self.centerOn(0, 0)
            return
        area = QRectF()
        for i in self.nodes.values():
            area = area.united(i.sceneBoundingRect())
        self.fitInView(area.adjusted(-12, -12, 12, 30), Qt.AspectRatioMode.KeepAspectRatio)
        if self.transform().m11() > 1:
            self.resetTransform()
            self.centerOn(area.center())

    def showEvent(self, e):
        super().showEvent(e)
        if not self.fitted:
            self.fitted = True
            self.fit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.isVisible() and not self.past and not self.future:
            self.fit()

    def drawBackground(self, p, rect):
        p.fillRect(rect, QColor("#15171c"))
        if self.transform().m11() < .4:
            return
        p.setPen(QPen(QColor("#2a2f3a"), 1.5))
        step = 4*GRID
        x0, y0 = int(rect.left()//step*step), int(rect.top()//step*step)
        p.drawPoints([QPointF(x, y) for x in range(x0, int(rect.right())+step, step)
                      for y in range(y0, int(rect.bottom())+step, step)])

    def wheelEvent(self, e):
        f = 1.15 if e.angleDelta().y() > 0 else 1/1.15
        if .25 < self.transform().m11()*f < 2.5:
            self.scale(f, f)
        e.accept()

    def port_at(self, pos):
        """(node item, is its right dot) under the mouse, or None."""
        at = self.mapToScene(pos)
        for item in self.nodes.values():
            _t, takes, gives, _s = behavior.TYPES[item.node["type"]]
            for shown, out in ((gives, True), (takes, False)):
                d = item.port(out)-at
                if shown and abs(d.x()) <= PORT+5 and abs(d.y()) <= PORT+5:
                    return item, out
        return None

    def node_at(self, pos):
        return next((i for i in self.items(pos) if isinstance(i, NodeItem)), None)

    def mousePressEvent(self, e):
        pos = e.position().toPoint()
        if e.button() == Qt.MouseButton.MiddleButton:
            self.pan = pos
            return
        if e.button() == Qt.MouseButton.LeftButton and (port := self.port_at(pos)):
            self.pull = port
            return
        if e.button() == Qt.MouseButton.RightButton:
            return                  # contextMenuEvent
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        if self.pan is not None:
            d = pos-self.pan
            self.pan = pos
            for bar, by in ((self.horizontalScrollBar(), d.x()), (self.verticalScrollBar(), d.y())):
                bar.setValue(bar.value()-by)
            return
        if self.pull:
            item, out = self.pull
            here = self.mapToScene(pos)
            self.ghost.setPath(curve(item.port(True), here) if out else curve(here, item.port(False)))
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        pos = e.position().toPoint()
        if e.button() == Qt.MouseButton.MiddleButton:
            self.pan = None
            return
        if self.pull:
            (item, out), self.pull = self.pull, None
            self.ghost.setPath(QPainterPath())
            other = self.node_at(pos)           # anywhere on the other node will do
            if other and other is not item or self.port_at(pos) not in (None, (item, out)):
                other = other or item
                a, b = (item, other) if out else (other, item)
                why = self.connect_nodes(a.node["id"], b.node["id"])
                if why:
                    QToolTip.showText(e.globalPosition().toPoint(), why, self)
            return
        super().mouseReleaseEvent(e)
        self.commit()               # nodes may have been moved

    def contextMenuEvent(self, e):
        pos = e.pos()
        item = self.itemAt(pos)
        if isinstance(item, (NodeItem, WireItem)) and not item.isSelected():
            self.stage.clearSelection()
            item.setSelected(True)
        self.menu(self.mapToScene(pos), item).exec(e.globalPos())

    def menu(self, at, item):
        m = QMenu(self)
        if isinstance(item, (NodeItem, WireItem)):
            if isinstance(item, NodeItem):
                m.addAction("Duplicate", self.duplicate)
            m.addAction("Delete", self.remove)
        else:
            for name, kinds in GROUPS:
                list_nodes(m.addMenu("Add "+name), kinds, lambda kind: self.add(kind, at))
        return m

    def keyPressEvent(self, e):
        for keys, fn in ((QKeySequence.StandardKey.Undo, self.undo), (QKeySequence.StandardKey.Redo, self.redo)):
            if e.matches(keys):
                fn()
                return
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove()
        elif e.key() == Qt.Key.Key_D and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.duplicate()
        elif e.key() == Qt.Key.Key_F:
            self.fit()
        else:
            super().keyPressEvent(e)


def button(text, fn, tip=""):
    b = QPushButton(text)
    b.setAutoDefault(False)
    b.setToolTip(tip)
    b.clicked.connect(lambda: fn())
    return b


class NameEdit(QLineEdit):
    """Return takes the name over; it doesn't also press the window's Save button."""

    def keyPressEvent(self, e):
        super().keyPressEvent(e)
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            e.accept()


class BehaviorEditor(QWidget):
    def __init__(self, cfg, parent=None, attack_picked=None, big=False):
        """attack_picked(kind): called when an Attack or Guard ("block") node is clicked or its attack changes."""
        super().__init__(parent)
        self.cfg, self.attack_picked = cfg, attack_picked
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(QLabel("Add node"))
        self.lists = {}
        for name, kinds in GROUPS:
            b = QPushButton(name)
            b.setAutoDefault(False)
            b.setMinimumWidth(84)
            b.setToolTip(SECTIONS[name])
            self.lists[name] = QMenu(b)
            list_nodes(self.lists[name], kinds, lambda kind: self.view.add(kind))
            b.setMenu(self.lists[name])
            top.addWidget(b)
        top.addStretch()
        layout.addLayout(top)
        self.view = GraphView(cfg["behavior"], self)
        layout.addWidget(self.view, 1)
        bar = QHBoxLayout()
        self.starters = QComboBox()
        self.starters.addItems(["Start from…", *behavior.STARTERS])
        self.starters.setToolTip("Replaces the whole graph. Ctrl+Z in the graph brings the old one back.")
        self.starters.activated.connect(self.start_from)
        self.undo = button("Undo", lambda: self.view.undo(), "Ctrl+Z")
        self.redo = button("Redo", lambda: self.view.redo(), "Ctrl+Y")
        top.addWidget(self.starters)
        for w in (self.undo, self.redo, button("Fit", lambda: self.view.fit(), "Show the whole graph (F)")):
            bar.addWidget(w)
        bar.addStretch()
        if not big:
            bar.addWidget(button("Bigger window…", self.enlarge))
        layout.addLayout(bar)
        tip = QLabel(TIP)
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8a92a3")
        layout.addWidget(tip)
        self.settings = QWidget()
        self.settings.setMinimumHeight(118)
        self.fields = QFormLayout(self.settings)
        self.fields.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(self.settings)
        self.notes = QLabel()
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet("color:#f2b028")
        layout.addWidget(self.notes)
        self.view.changed.connect(self.refresh)
        self.view.picked.connect(self.show_node)
        self.show_node(None)
        self.refresh()

    def start_from(self, index):
        self.starters.setCurrentIndex(0)
        if index:
            self.view.start_from(behavior.STARTERS[index-1])

    def refresh(self):
        found = behavior.problems(self.cfg["behavior"], self.cfg)
        self.view.refresh({i: text for i, text in found if i is not None})
        lines = list(dict.fromkeys(text for _i, text in found))
        self.notes.setText("\n".join(lines[:4])+(f"\n… and {len(lines)-4} more" if len(lines) > 4 else ""))
        self.undo.setEnabled(bool(self.view.past))
        self.redo.setEnabled(bool(self.view.future))

    def enlarge(self):
        d = QDialog(self)
        d.setWindowTitle("Behavior graph")
        d.resize(min(1300, self.window().width()), min(860, self.window().height()))
        layout = QVBoxLayout(d)
        big = BehaviorEditor(self.cfg, d, self.attack_picked, big=True)
        layout.addWidget(big, 1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(d.reject)
        layout.addWidget(close)
        self.big = big              # (tests)
        d.exec()
        self.view.commit()          # one Undo step here for everything done there
        self.view.load()
        self.view.fit()
        self.refresh()

    # -- the selected node's settings
    def show_node(self, node):
        while self.fields.rowCount():
            self.fields.removeRow(0)
        if node is None:
            hint = QLabel("Click a node to change its settings.")
            hint.setStyleSheet("color:#8a92a3")
            self.fields.addRow(hint)
            return

        def change(key, value):
            node[key] = value
            self.view.commit()
            self.refresh()

        def number(key, tip="", suffix=""):
            w = QDoubleSpinBox()
            w.setRange(*behavior.LIMITS[key])
            w.setDecimals(1 if key != "percent" else 0)
            w.setSingleStep(5 if key == "percent" else .5)
            w.setSuffix(suffix)
            w.setValue(node[key])
            w.setToolTip(tip)
            w.valueChanged.connect(lambda v: change(key, v))
            return w

        def tick(text, tip, key="inverted"):
            w = QCheckBox(text)
            w.setChecked(node.get(key, False))
            w.setToolTip(tip)
            w.toggled.connect(lambda on: change(key, on))
            return w

        def pick(key, then=lambda: None):
            w = QComboBox()
            for value, label in behavior.choices(key, self.cfg):
                w.addItem(label, value)
            if w.findData(node[key]) < 0:       # a combo step this titan no longer has
                w.addItem(behavior.label(key, node[key])+" (missing)", node[key])
            w.setCurrentIndex(w.findData(node[key]))
            w.currentIndexChanged.connect(lambda _i: (change(key, w.currentData()), then()))
            return w
        kind = node["type"]
        about = QLabel(f"<b>{behavior.TYPES[kind][0]}</b> - "+HELP[kind].replace("\n", " "))
        about.setWordWrap(True)
        self.fields.addRow(about)
        if kind == "radius":
            name = NameEdit(node["name"])
            name.setMaxLength(behavior.NAME_MAX)
            name.setToolTip("Your name for this radius, such as Sight or Attack range. An enemy you spawn with an "
                            "objective can have\nits own value for it: you find it there under this name.")

            def rename():
                fresh = behavior.free_name(self.cfg["behavior"], name.text(), node["id"])
                name.setText(fresh)
                if fresh != node["name"]:
                    change("name", fresh)
            name.editingFinished.connect(rename)
            self.fields.addRow("Name", name)
            self.fields.addRow("Radius", number("radius", "In game units. Crash is about 2 units tall."))
            self.fields.addRow(tick("Inverted: signal while Crash is NOT in the radius", ""))
            self.fields.addRow(tick("Fixed location: stays where the titan spawned", "Off: the radius is around the titan "
                                    "and moves with it.\nOn: Crash has to leave (or enter) the area itself, wherever the "
                                    "titan is.", "fixed"))
        elif kind == "walk":
            self.fields.addRow(tick("Inverted: walk away from Crash", ""))
            if not node["inverted"]:
                self.fields.addRow("Stop at distance", number("stop", "Stops and faces Crash when it is this close to him."))
            self.fields.addRow("Keep walking at least", number(
                "keep", "Goes on for this long after the signal came on, even if it is gone sooner.", " s"))
        elif kind == "attack":
            self.fields.addRow("Attack", pick("attack", lambda: self.show_attack(node)))
            self.fields.addRow("Rest afterwards", number("rest", "This node doesn't attack again for this long.", " s"))
            self.show_attack(node)
        elif kind == "guard":
            self.fields.addRow("Guard for", number("seconds", "The guard comes down after this long.", " s"))
            self.fields.addRow("Rest afterwards", number("pause", "This node doesn't guard again for this long.", " s"))
            self.show_attack(node)
        elif kind == "detect":
            self.fields.addRow("Crash's action", pick("action"))
            self.fields.addRow("Look again after", number(
                "again", "After a signal it doesn't look for this long. While Crash goes on doing it, you get a signal "
                "every time this is over.", " s"))
        elif kind == "chance":
            self.fields.addRow("Chance", number("percent", "", " %"))
            self.fields.addRow("Roll again every", number(
                "every", "While the signal stays on, it rolls again after this long.", " s"))

    def show_attack(self, node):
        if self.attack_picked:
            self.attack_picked(node.get("attack", "block"))
