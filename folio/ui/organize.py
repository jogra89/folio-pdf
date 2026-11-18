"""Organize Pages: a large thumbnail grid for reordering and page operations."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QSlider, QToolBar, QVBoxLayout, QWidget

from folio.ui.thumbs import ThumbnailPanel


class OrganizeView(QWidget):
    def __init__(self, tab, parent=None):
        super().__init__(parent)
        self.tab = tab
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.toolbar = QToolBar("Organize")
        self.toolbar.setIconSize(QSize(18, 18))
        self.toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        lay.addWidget(self.toolbar)
        self.grid = ThumbnailPanel(tab.view, thumb_w=150, thumb_h=195)
        self.grid.setSpacing(8)
        lay.addWidget(self.grid, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(10, 4, 10, 4)
        hint = QLabel("Drag pages to reorder · drop files or pages from another tab to insert · "
                      "Del removes · double-click opens a page")
        hint.setProperty("dim", True)
        foot.addWidget(hint, 1)
        foot.addWidget(QLabel("Size"))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(80, 360)
        self.slider.setValue(150)
        self.slider.setFixedWidth(160)
        self.slider.valueChanged.connect(self.grid.set_thumb_size)
        foot.addWidget(self.slider)
        w = QWidget()
        w.setLayout(foot)
        w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        lay.addWidget(w)
