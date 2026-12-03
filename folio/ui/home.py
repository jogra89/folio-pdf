"""Home screen: quick tools + recent files."""
from __future__ import annotations

import datetime as _dt
import os

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget)

from folio import __version__
from folio.ui import i18n, icons
from folio.util import human_size


class _ToolCard(QToolButton):
    def __init__(self, action: QAction, description: str, icon_name: str):
        super().__init__()
        self.setProperty("card", True)
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(26, 26))
        icons.bind(self, icon_name)
        title = "&".join(x.replace("&", "") for x in action.text().replace("…", "").split("&&"))
        title, description = i18n.tr(title), i18n.tr(description)
        self.setText(f"  {title.replace(chr(38), chr(38) * 2)}\n  {description}")
        self.setToolTip(action.toolTip() or title)
        self.setMinimumSize(250, 64)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().verticalPolicy())
        self.clicked.connect(action.trigger)
        self.setStyleSheet("QToolButton { text-align: left; padding: 10px 12px; border-radius: 12px; }")


class HomeView(QWidget):
    openPath = Signal(str)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        center = QHBoxLayout(body)
        center.addStretch(1)
        col = QWidget()
        col.setMaximumWidth(1040)
        col.setMinimumWidth(560)
        center.addWidget(col, 8)
        center.addStretch(1)
        self.col = QVBoxLayout(col)
        self.col.setContentsMargins(24, 28, 24, 24)
        self.col.setSpacing(14)
        title = QLabel("Folio")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        sub = QLabel(f"{i18n.tr('Fast PDF reader & editor')} · v{__version__}")
        sub.setProperty("dim", True)
        self.col.addWidget(title)
        self.col.addWidget(sub)
        tools_lab = QLabel("Quick tools")
        tools_lab.setProperty("subheading", True)
        self.col.addWidget(tools_lab)
        self.grid = QGridLayout()
        self.grid.setSpacing(10)
        self.col.addLayout(self.grid)
        head = QHBoxLayout()
        rec_lab = QLabel("Recent files")
        rec_lab.setProperty("subheading", True)
        head.addWidget(rec_lab)
        head.addStretch(1)
        clear = QPushButton("Clear list")
        clear.clicked.connect(self._clear_recent)
        head.addWidget(clear)
        self.col.addLayout(head)
        self.recent = QListWidget()
        self.recent.setIconSize(QSize(22, 22))
        self.recent.setMinimumHeight(260)
        self.recent.itemActivated.connect(self._open_item)
        self.recent.itemClicked.connect(self._open_item)
        self.col.addWidget(self.recent, 1)
        hint = QLabel("Tip: drop files anywhere on this window to open them · Ctrl+K opens the command palette")
        hint.setProperty("dim", True)
        self.col.addWidget(hint)
        self._cards = 0

    def add_tool(self, action: QAction, description: str, icon_name: str) -> None:
        card = _ToolCard(action, description, icon_name)
        self.grid.addWidget(card, self._cards // 3, self._cards % 3)
        self._cards += 1

    def refresh(self) -> None:
        self.recent.clear()
        files = self.settings.recent_files()
        for path in files:
            try:
                st = os.stat(path)
                when = _dt.datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y %H:%M")
                info = f"{human_size(st.st_size)} · modified {when}"
            except OSError:
                info = ""
            it = QListWidgetItem(icons.icon("file-pdf-box"), f"{os.path.basename(path)}\n{os.path.dirname(path)}  ·  {info}")
            it.setData(Qt.UserRole, path)
            it.setToolTip(path)
            self.recent.addItem(it)
        if not files:
            it = QListWidgetItem(i18n.tr("No recent files yet — open a PDF to get started."))
            it.setFlags(Qt.NoItemFlags)
            self.recent.addItem(it)

    def _open_item(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.UserRole)
        if path:
            self.openPath.emit(path)

    def _clear_recent(self) -> None:
        self.settings.clear_recent()
        self.refresh()
