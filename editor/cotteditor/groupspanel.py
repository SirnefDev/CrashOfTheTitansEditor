"""Groups panel: one list of named groups for a level. A group holds
  - enemies / collectables: their spawn group (the first argument of the game's DO_SpawnEnemy step), and
  - objects (gates, crates, machines...): an editor list objectives use ("destroy X from group", "OPEN every gate").
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QLabel, QInputDialog,
    QMessageBox, QSplitter)

from . import editops


class GroupsPanel(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cur = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        for text, slot, tip in (("New group", self.new_group, "Make an empty group"),
                                ("Add selected", self.add_selected,
                                 "Put the object selected in the 3D view into this group"),
                                ("Delete group", self.delete_group,
                                 "Forget an object group (enemies keep their spawn group)")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            bar.addWidget(b)
        lay.addLayout(bar)
        split = QSplitter(Qt.Orientation.Vertical)
        self.groups = QListWidget()
        self.groups.currentItemChanged.connect(lambda *_: self._group_changed())
        split.addWidget(self.groups)
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel()
        v.addWidget(self.title)
        self.members = QListWidget()
        self.members.itemClicked.connect(self._member_clicked)
        self.members.itemDoubleClicked.connect(lambda it: (self._member_clicked(it), self.win.frame_selected()))
        v.addWidget(self.members)
        rm = QPushButton("Remove from group")
        rm.clicked.connect(self.remove_member)
        v.addWidget(rm)
        hint = QLabel("Enemies are moved between groups with the Group box in the Inspector (each enemy is in "
                      "exactly one spawn group). Objects can be in several groups.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8a92a3")
        v.addWidget(hint)
        split.addWidget(w)
        split.setSizes([220, 380])
        lay.addWidget(split)

    def refresh(self):
        if not self.win.level:
            return
        L = self.win.ledits()
        self.groups.blockSignals(True)
        self.groups.clear()
        for g in editops.all_groups(self.win.objects, L):
            sp, props = editops.group_members(self.win.objects, L, g)
            it = QListWidgetItem(f"{g}   ({len(sp)} enemies, {len(props)} objects)")
            it.setData(Qt.ItemDataRole.UserRole, g)
            self.groups.addItem(it)
            if g == self.cur:
                self.groups.setCurrentItem(it)
        self.groups.blockSignals(False)
        self._fill_members()

    def _group_changed(self):
        it = self.groups.currentItem()
        self.cur = it.data(Qt.ItemDataRole.UserRole) if it else None
        self._fill_members()

    def _fill_members(self):
        self.members.clear()
        if not self.cur:
            self.title.setText("Select a group")
            return
        L = self.win.ledits()
        sp, props = editops.group_members(self.win.objects, L, self.cur)
        self.title.setText(f"<b>{self.cur}</b>")
        from .app import display_name
        for o in sp:
            it = QListWidgetItem(f"enemy · {display_name(o)}")
            it.setData(Qt.ItemDataRole.UserRole, ("spawn", o["key"]))
            self.members.addItem(it)
        by_name = {o.get("name"): o for o in self.win.objects.values() if o["kind"] == "prop" and not o.get("deleted")}
        for n in props:
            o = by_name.get(n)
            it = QListWidgetItem(f"object · {n}" + ("" if o else "   (not in this level / deleted)"))
            it.setData(Qt.ItemDataRole.UserRole, ("prop", o["key"] if o else None, n))
            self.members.addItem(it)

    def _member_clicked(self, it):
        d = it.data(Qt.ItemDataRole.UserRole)
        if d and d[1]:
            self.win.select(d[1])

    def new_group(self):
        name, ok = QInputDialog.getText(self, "New group", "Group name:")
        name = (name or "").strip().replace(" ", "_")
        if not ok or not name:
            return
        if name in editops.all_groups(self.win.objects, self.win.ledits()):
            QMessageBox.information(self, "Groups", f"{name} already exists.")
            return
        self.cur = name

        def mutate(L):
            L.setdefault("groups", {})[name] = {"props": []}
        self.win._edit(f"new group {name}", mutate)

    def delete_group(self):
        g = self.cur
        if not g or g not in self.win.ledits().get("groups", {}):
            QMessageBox.information(self, "Groups", "Only groups made in the editor can be deleted. A spawn group "
                                    "disappears when no enemy uses it any more.")
            return

        def mutate(L):
            L.get("groups", {}).pop(g, None)
        self.cur = None
        self.win._edit(f"delete group {g}", mutate)

    def add_selected(self):
        o = self.win.selected_object()
        if not self.cur:
            QMessageBox.information(self, "Groups", "Select or create a group first.")
            return
        if o is None:
            QMessageBox.information(self, "Groups", "Select an object or enemy in the 3D view / hierarchy first.")
            return
        if o["kind"] == "prop":
            self.win.set_prop_groups(o, add=self.cur)
        elif o["kind"] == "spawn" and o["cls"] in editops.DELETABLE_CLS:
            self.win.set_group(o, self.cur)
        else:
            QMessageBox.information(self, "Groups", "Only objects (props) and enemy/collectable spawners can be in "
                                    "groups.")

    def remove_member(self):
        it = self.members.currentItem()
        d = it.data(Qt.ItemDataRole.UserRole) if it else None
        if not d:
            return
        if d[0] == "spawn":
            QMessageBox.information(self, "Groups", "An enemy always belongs to one spawn group: move it to another "
                                    "group with the Group box in the Inspector.")
            return
        name = d[2]
        g = self.cur

        def mutate(L):
            m = (L.get("groups", {}).get(g) or {}).get("props", [])
            if name not in m:
                return False
            m.remove(name)
        self.win._edit(f"remove {name} from group {g}", mutate)
