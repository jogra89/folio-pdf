"""Tool bar of the opened tool (Edit, Comment, Protect ...): coloured name, its buttons, and Close.

It is a QToolBar, so buttons that don't fit collapse into the overflow (») menu automatically.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel, QSizePolicy, QToolBar, QToolButton, QWidget

from folio.ui import icons


class Ribbon(QToolBar):
    categoryChanged = Signal(str)
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__("Tool bar", parent)
        self.setObjectName("ribbon")
        self.setMovable(False)
        self.setFloatable(False)
        self.setIconSize(QSize(18, 18))
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.title = QLabel("")
        self.title.setProperty("toolname", True)
        self.addWidget(self.title)
        self._sep = self.addSeparator()
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._spacer = self.addWidget(spacer)
        close = QToolButton()
        close.setText("Close")
        icons.bind(close, "close")
        close.setToolTip("Close this tool")
        close.clicked.connect(self.close_tool)
        self._close = self.addWidget(close)
        self._titles: dict[str, str] = {}
        self._cats: dict[str, list] = {}
        self._shown: list[QAction] = []
        self.current: str | None = None
        self.hide()

    def add_category(self, key: str, title: str, icon_name: str | None = None) -> None:
        self._titles[key] = title.replace("&&", "&")
        self._cats.setdefault(key, [])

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
                self._shown.append(self.insertSeparator(self._spacer))
            else:
                self.insertAction(self._spacer, item)
                self._shown.append(item)
        self.title.setText(self._titles.get(key, key.title()))
        self.current = key
        self.categoryChanged.emit(key)

    def close_tool(self) -> None:
        self.current = None
        self.hide()
        self.closed.emit()

    def categories(self) -> list[str]:
        return list(self._cats)
