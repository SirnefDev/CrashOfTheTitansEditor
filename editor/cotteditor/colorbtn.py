"""A button that shows a colour and opens the colour picker (colours as [r, g, b] floats 0..1)."""
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QPushButton


class ColorButton(QPushButton):
    changed = Signal(list)

    def __init__(self, rgb=(1.0, 1.0, 1.0), title="Colour", parent=None):
        super().__init__(parent)
        self._title = title
        self.setMinimumWidth(90)
        self.set_rgb(rgb)
        self.clicked.connect(self._pick)

    def rgb(self):
        return list(self._rgb)

    def set_rgb(self, rgb):
        self._rgb = [max(0.0, min(1.0, float(c))) for c in (list(rgb) + [1.0, 1.0, 1.0])[:3]]
        c = QColor.fromRgbF(*self._rgb)
        text = "#000" if c.lightnessF() > 0.55 else "#fff"
        self.setText(c.name().upper())
        self.setStyleSheet(f"background:{c.name()}; color:{text}; border:1px solid #555; padding:3px 8px")

    def _pick(self):
        c = QColorDialog.getColor(QColor.fromRgbF(*self._rgb), self, self._title)
        if c.isValid():
            self.set_rgb([c.redF(), c.greenF(), c.blueF()])
            self.changed.emit(self.rgb())
