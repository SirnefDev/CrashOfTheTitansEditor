"""Search dialog for the game's sound clips (titan voice lines): live search, category and speaker filters,
preview, several clips at once."""
from PySide6.QtCore import Qt, QSortFilterProxyModel
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton, QTableView, QVBoxLayout)

CATEGORIES = ["All", "Creatures", "Dialogue", "Effects", "Crash", "Music"]
SORT = Qt.ItemDataRole.UserRole + 1


def who(name, info):
    """The speaker (dialogue: its folder, "tiny", "labrat2") or creature / sound family (name before "_")."""
    if info["category"] in ("Dialogue", "Sound effects"):
        return info["folder"].rsplit("\\", 1)[-1]
    return name.split("_", 1)[0]


class _Filter(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.words, self.category, self.speaker = [], "All", "All"

    def filterAcceptsRow(self, row, parent):
        m = self.sourceModel()
        name, speaker, category = (m.index(row, c, parent).data() for c in range(3))
        if self.category != "All" and category != self.category:
            return False
        if self.speaker != "All" and speaker != self.speaker:
            return False
        text = f"{name} {speaker} {m.index(row, 0, parent).data(Qt.ItemDataRole.ToolTipRole)}".lower()
        return all(w in text for w in self.words)


class ClipPicker(QDialog):
    """Pick game clips. `index`: titanvoice.clip_index; `play(name)` previews; `suggest`: words listed first."""
    last = {"search": "", "category": "All"}

    def __init__(self, parent, index, play, title="Game clip", suggest=(), single=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 560)
        self.index, self.play, self.suggest = index, play, tuple(suggest)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit(self.last["search"])
        self.search.setPlaceholderText("Search: words in the name, speaker or folder (e.g. \"spike roar\", \"tiny\")")
        self.search.setClearButtonEnabled(True)
        top.addWidget(self.search, 1)
        self.category = QComboBox()
        present = {i["category"] for i in index.values()}
        self.category.addItems(["All"] + [c for c in ["Sound effects"] + CATEGORIES[1:] if c in present])
        self.category.setCurrentText(self.last["category"])
        top.addWidget(self.category)
        self.speaker = QComboBox()
        self.speaker.setMinimumContentsLength(14)
        top.addWidget(self.speaker)
        lay.addLayout(top)
        self.first = QCheckBox("Suggested clips first" + (f" ({', '.join(self.suggest[:3])}…)" if self.suggest else ""))
        self.first.setChecked(bool(self.suggest))
        self.first.setEnabled(bool(self.suggest))
        lay.addWidget(self.first)

        self.model = QStandardItemModel(0, 4)
        self.model.setHorizontalHeaderLabels(["Clip", "Who", "Category", "Length"])
        for name, info in index.items():
            cells = [QStandardItem(name), QStandardItem(who(name, info)), QStandardItem(info["category"]),
                     QStandardItem(f"{info['seconds']:.1f} s")]
            cells[0].setToolTip(info["folder"])
            cells[3].setData(info["seconds"], SORT)
            for c in cells:
                c.setEditable(False)
            self.model.appendRow(cells)
        self.filter = _Filter()
        self.filter.setSourceModel(self.model)
        self.filter.setSortRole(SORT)
        self.view = QTableView()
        self.view.setModel(self.filter)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection if single else
                                   QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setSortingEnabled(True)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(22)
        self.view.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.view.doubleClicked.connect(lambda _i: self.preview())
        lay.addWidget(self.view, 1)

        bottom = QHBoxLayout()
        self.count = QLabel()
        bottom.addWidget(self.count, 1)
        play = QPushButton("Play")
        play.clicked.connect(self.preview)
        bottom.addWidget(play)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use selected" if single else "Add selected")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        lay.addLayout(bottom)
        lay.addWidget(QLabel("Double-click or Play to listen" if single else
                             "Double-click or Play to listen · Ctrl/Shift-click to add several clips at once"))

        self.search.textChanged.connect(self.refresh)
        self.category.currentTextChanged.connect(self.category_changed)
        self.speaker.currentTextChanged.connect(self.refresh)
        self.first.toggled.connect(self.refresh)
        self.category_changed()
        self.search.setFocus()

    def category_changed(self):
        cat = self.category.currentText()
        speakers = sorted({who(n, i) for n, i in self.index.items() if cat == "All" or i["category"] == cat})
        self.speaker.blockSignals(True)
        self.speaker.clear()
        self.speaker.addItems(["All"] + speakers)
        self.speaker.blockSignals(False)
        self.refresh()

    def refresh(self):
        self.filter.words = self.search.text().lower().split()
        self.filter.category = self.category.currentText()
        self.filter.speaker = self.speaker.currentText() or "All"
        suggest = self.first.isChecked()
        for row in range(self.model.rowCount()):
            item = self.model.item(row, 0)
            name = item.text()
            hit = suggest and any(w in name for w in self.suggest)
            item.setData(("0" if hit else "1") + name, SORT)
        self.filter.invalidate()
        self.view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.count.setText(f"{self.filter.rowCount()} of {self.model.rowCount()} clips")
        self.last.update(search=self.search.text(), category=self.category.currentText())

    def selected(self):
        rows = sorted({i.row() for i in self.view.selectionModel().selectedRows()})
        return [self.filter.index(r, 0).data() for r in rows]

    def preview(self):
        names = self.selected()
        if names:
            self.play(names[0])

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.search.hasFocus():
            self.view.setFocus()
            self.view.selectRow(0)
            return
        super().keyPressEvent(event)
