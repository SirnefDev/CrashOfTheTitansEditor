"""Main window commands, panel navigation and layout."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QToolBar, QToolButton, QSizePolicy, QWidget


_PATHS = {
    "save": "M4 3H16L21 8V21H3V3Z M7 3V10H16V3 M7 21V14H17V21",
    "undo": "M8 5L3 10L8 15 M3 10H15A6 6 0 0 1 15 22",
    "redo": "M16 5L21 10L16 15 M21 10H9A6 6 0 0 0 9 22",
    "translate": "M2 12H22M12 2V22 M5 9L2 12L5 15 M19 9L22 12L19 15 M9 5L12 2L15 5 M9 19L12 22L15 19",
    "rotate": "M4 10A8.5 8.5 0 1 1 5 17 M4 4V10H10",
    "scale": "M4 4H11 M4 4V20H20V13 M13 4H20V11 M20 4L9 15",
    "frame": "M3 9V3H9 M15 3H21V9 M3 15V21H9 M15 21H21V15 M9 9H15V15H9Z",
    "add": "M4 12H20 M12 4V20",
    "play": "M6 3L21 12L6 21Z",
    "focus": "M3 9V3H9 M15 3H21V9 M3 15V21H9 M15 21H21V15",
    "tree": "M3 3H9V9H3Z M6 9V19H13 M6 13H13 M13 10H21V15H13Z M13 17H21V22H13Z",
    "objectives": "M4 22V3 M4 4C9 0 14 8 20 4V15C14 19 9 11 4 15",
    "groups": "M3 3H10V10H3Z M14 3H21V10H14Z M3 14H10V21H3Z M14 14H21V21H14Z",
    "camera": "M3 6H15V18H3Z M15 10L21 6V18L15 14",
    "cuts": "M3 9L21 5L20 2L2 6Z M3 9H21V21H3Z M8 5L6 8 M14 4L12 7 M19 3L17 6 M3 13H21",
    "titan": "M3 3L8 7H16L21 3L20 16L15 21H9L4 16Z M7 11L10 13 M17 11L14 13 M10 17H14",
    "assets": "M12 2L22 7V17L12 22L2 17V7Z M2 7L12 12L22 7 M12 12V22",
}


def icon(name):
    result = QIcon()
    for mode, color in ((QIcon.Mode.Normal, "#d0d7e4"), (QIcon.Mode.Active, "#ffffff")):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 24 24">'
               f'<path d="{_PATHS[name]}" stroke="{color}" stroke-width="1.8" stroke-linejoin="round" '
               f'stroke-linecap="round" fill="none"/></svg>')
        pixmap = QPixmap()
        pixmap.loadFromData(svg.encode(), "SVG")
        result.addPixmap(pixmap, mode)
    return result


def inspector_guide(layout):
    hint = QLabel("Select an object in the viewport or hierarchy to edit its properties.")
    hint.setWordWrap(True)
    layout.addWidget(hint)
    for title, rows in (
            ("Viewport", (("Orbit", "Drag empty space"), ("Pan", "Middle drag or Shift + drag"),
                          ("Zoom", "Mouse wheel"), ("Fly", "Hold right mouse + WASD"),
                          ("Fly up / down", "E / Q"), ("Fly faster", "Hold Shift"))),
            ("Selection", (("Find object", "Ctrl + F"), ("Frame selection", "F"),
                           ("Move / rotate / scale", "W / E / R"), ("Duplicate", "Ctrl + D"))),
            ("Workspace", (("Switch panels", "Alt + 1–6"), ("Focus viewport", "F11"),
                           ("Set test start", "Alt + click"), ("Test level", "F5")))):
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for label, keys in rows:
            value = QLabel(keys)
            value.setStyleSheet("color:#a7c7e9")
            form.addRow(label, value)
        layout.addWidget(box)


def build_toolbar(win, save, undo, redo, modes, frame, add, play):
    bar = QToolBar("Editing tools", win)
    bar.setObjectName("tools")
    bar.setMovable(False)
    bar.setIconSize(QSize(17, 17))
    win.addToolBar(bar)
    bar.addWidget(QLabel("  Level  "))
    bar.addWidget(win.level_box)
    bar.addSeparator()
    bar.addActions([save, undo, redo])
    bar.addSeparator()
    for mode in modes:
        bar.addAction(mode)
        bar.widgetForAction(mode).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    bar.addAction(frame)
    bar.addSeparator()
    create = QToolButton()
    create.setText("Add")
    create.setIcon(icon("add"))
    create.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    create.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    create.setMenu(add)
    bar.addWidget(create)
    space = QWidget()
    space.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    bar.addWidget(space)
    bar.addAction(play)
    run = bar.widgetForAction(play)
    run.setObjectName("run")
    run.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    win.tools = bar


class Navigation:
    def __init__(self, win):
        self.win = win
        self.panels = {}
        self.widths = {}
        self.rail = QToolBar("Panel shortcuts", win)
        self.rail.setObjectName("panels")
        self.rail.setMovable(False)
        self.rail.setIconSize(QSize(21, 21))
        self.rail.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        win.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self.rail)
        view = win.view_menu
        view.addAction("Search Hierarchy", self.search, "Ctrl+F")
        self.focus = QAction(icon("focus"), "Focus Viewport", win, checkable=True, shortcut="F11",
                             toolTip="Toggle viewport focus (F11)")
        win.tools.insertAction(win.tools.actions()[-1], self.focus)
        self.focus.toggled.connect(self.focus_view)
        view.addAction(self.focus)
        view.addSeparator()
        for i, (dock, label, symbol, width) in enumerate((
                (win.dock_tree, "Hierarchy", "tree", 300),
                (win.dock_obj, "Objectives", "objectives", 440),
                (win.dock_groups, "Groups", "groups", 340),
                (win.dock_cameras, "Cameras", "camera", 350),
                (win.dock_cuts, "Cutscenes", "cuts", 470),
                (win.dock_titans, "Titans", "titan", 480)), 1):
            key = f"Alt+{i}"
            action = QAction(icon(symbol), dock.windowTitle(), win, shortcut=key, checkable=True)
            action.setIconText(label)
            action.setToolTip(f"{dock.windowTitle()} ({key})")
            action.triggered.connect(lambda checked, d=dock: self.show_dock(d) if checked else d.hide())
            dock.visibilityChanged.connect(action.setChecked)
            self.panels[dock] = action
            self.widths[dock] = width
            self.rail.addAction(action)
            view.addAction(action)
            if dock is not win.dock_tree:
                win.gameplay_menu.addAction(action)
                dock.hide()
        self.panels[win.dock_tree].setChecked(True)
        view.addSeparator()
        self.others = [win.dock_insp, win.dock_assets, win.dock_log]
        for dock in self.others:
            action = QAction(dock.windowTitle(), win, checkable=True)
            dock.visibilityChanged.connect(action.setChecked)
            action.triggered.connect(lambda checked, d=dock: self.show_dock(d) if checked else d.hide())
            view.addAction(action)
        view.addSeparator()
        view.addAction(self.rail.toggleViewAction())
        view.addAction(win.tools.toggleViewAction())
        view.addAction("Reset Layout", self.reset)
        self.default_widths = self.widths.copy()
        self.default_state = win.saveState()
        self.initial_sizes()

    def initial_sizes(self):
        w = self.win
        w.resizeDocks([w.dock_tree, w.dock_insp], [min(300, w.width() // 4), min(385, int(w.width() * .27))],
                      Qt.Orientation.Horizontal)
        w.resizeDocks([w.dock_assets], [225], Qt.Orientation.Vertical)

    def reset(self):
        self.focus.setChecked(False)
        self.widths = self.default_widths.copy()
        self.win.restoreState(self.default_state)
        self.win.dock_assets.raise_()
        self.initial_sizes()

    def focus_view(self, enabled):
        if enabled:
            self.previous = self.win.saveState()
            for dock in [*self.panels, *self.others]:
                dock.hide()
            self.win.view.setFocus()
        else:
            self.win.restoreState(self.previous)

    def search(self):
        self.show_dock(self.win.dock_tree)
        self.win.search.setFocus()
        self.win.search.selectAll()

    def show_dock(self, dock):
        self.focus.setChecked(False)
        if dock in self.panels and not dock.isFloating():
            for other in self.panels:
                if other is not dock and not other.isFloating() and other.isVisible():
                    self.widths[other] = other.width()
                    other.hide()
            if dock.isHidden():
                dock.show()
                width = min(self.widths[dock], int(self.win.width() * 0.35))
                self.win.resizeDocks([dock], [width], Qt.Orientation.Horizontal)
        dock.show()
        dock.raise_()
        if dock in self.panels:
            self.panels[dock].setChecked(True)
