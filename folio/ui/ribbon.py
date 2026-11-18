"""Compact category toolbar: pills (View, Organize, OCR, Convert...) + that category's tools.

It is a QToolBar, so tools that don't fit collapse into the overflow (») menu automatically.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QToolBar, QToolButton, QWidget

from folio.ui import icons


class Ribbon(QToolBar):
    categoryChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__("Tools", parent)
        self.setObjectName("ribbon")
        self.setMovable(False)
        self.setFloatable(False)
        self.setIconSize(QSize(18, 18))
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._pills = QWidget()
        self._pill_lay = QHBoxLayout(self._pills)
        self._pill_lay.setContentsMargins(2, 0, 8, 0)
        self._pill_lay.setSpacing(3)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.addWidget(self._pills)
        self._sep = self.addSeparator()
        self._cats: dict[str, list] = {}
        self._buttons: dict[str, QToolButton] = {}
        self._shown: list[QAction] = []
        self.current: str | None = None

    def add_category(self, key: str, title: str, icon_name: str | None = None) -> None:
        btn = QToolButton()
        btn.setText(title)
        btn.setCheckable(True)
        btn.setProperty("categorytab", True)
        btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        btn.clicked.connect(lambda _c=False, k=key: self.set_category(k))
        self._group.addButton(btn)
        self._pill_lay.addWidget(btn)
        self._buttons[key] = btn
        self._cats[key] = []

    def add_tool(self, category: str, action: QAction | None) -> None:
        """Append an action (or None for a separator) to a category."""
        self._cats.setdefault(category, []).append(action)
        if category == self.current:
            self.set_category(category, force=True)

    def set_category(self, key: str, force: bool = False) -> None:
        if key not in self._cats or (key == self.current and not force):
            return
        for a in self._shown:
            self.removeAction(a)
        self._shown = []
        for item in self._cats[key]:
            if item is None:
                self._shown.append(self.addSeparator())
            else:
                self.addAction(item)
                self._shown.append(item)
        self._buttons[key].setChecked(True)
        self.current = key
        self.categoryChanged.emit(key)

    def categories(self) -> list[str]:
        return list(self._cats)
