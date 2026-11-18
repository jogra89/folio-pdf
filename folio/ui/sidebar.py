"""Left sidebar: an icon rail switching between panels (thumbnails, bookmarks, search...)."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QFrame, QLabel, QStackedWidget, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from folio.ui import icons
from folio.ui.thumbs import ThumbnailPanel  # noqa: F401 - re-exported for callers


# ---------------------------------------------------------------- bookmarks
class OutlinePanel(QTreeWidget):
    destActivated = Signal(int, object)

    def __init__(self, view, parent=None):
        super().__init__(parent)
        self.view = view
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)
        self.setExpandsOnDoubleClick(False)
        self.setIndentation(14)
        self.itemClicked.connect(self._activate)
        self.itemActivated.connect(self._activate)
        self._loaded = False

    def load(self) -> None:
        self.clear()
        self._loaded = True
        try:
            toc = self.view.doc.get_toc(simple=False)
        except Exception:
            toc = []
        if not toc:
            it = QTreeWidgetItem(["No bookmarks"])
            it.setFlags(Qt.NoItemFlags)
            self.addTopLevelItem(it)
            return
        stack: list[QTreeWidgetItem] = []
        for entry in toc:
            lvl, title, page = entry[0], entry[1], entry[2]
            dest = entry[3] if len(entry) > 3 else {}
            it = QTreeWidgetItem([title.strip() or "(untitled)"])
            it.setData(0, Qt.UserRole, (page - 1, (dest or {}).get("to")))
            it.setToolTip(0, f"{title}\nPage {page}")
            while len(stack) >= lvl:
                stack.pop()
            if stack:
                stack[-1].addChild(it)
            else:
                self.addTopLevelItem(it)
            stack.append(it)
            if isinstance(dest, dict) and dest.get("collapse") is False:
                it.setExpanded(True)
        if self.topLevelItemCount() <= 12:
            for i in range(self.topLevelItemCount()):
                self.topLevelItem(i).setExpanded(True)

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.load()

    def _activate(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        data = item.data(0, Qt.UserRole)
        if data and data[0] >= 0:
            self.destActivated.emit(data[0], data[1])


# ---------------------------------------------------------------- container
class Sidebar(QWidget):
    """Rail of panel buttons + stacked panels. Clicking the active button collapses the panel."""
    visibilityChanged = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rail = QFrame()
        self.rail.setProperty("rail", True)
        self.rail.setFixedWidth(44)
        self._rail_lay = QVBoxLayout(self.rail)
        self._rail_lay.setContentsMargins(4, 8, 4, 8)
        self._rail_lay.setSpacing(4)
        self._rail_lay.addStretch(1)
        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(170)
        self._group = QButtonGroup(self)
        self._group.setExclusive(False)
        self._buttons: dict[str, QToolButton] = {}
        self._panels: dict[str, QWidget] = {}
        self._on_show: dict[str, callable] = {}
        self.current: str | None = None

    def add_panel(self, key: str, icon_name: str, tip: str, widget: QWidget, title: str | None = None,
                  on_show=None) -> None:
        btn = QToolButton()
        btn.setProperty("railtab", True)
        btn.setCheckable(True)
        btn.setToolTip(tip)
        btn.setIconSize(QSize(20, 20))
        icons.bind(btn, icon_name)
        btn.clicked.connect(lambda checked, k=key: self.toggle(k))
        self._rail_lay.insertWidget(self._rail_lay.count() - 1, btn)
        self._buttons[key] = btn
        container = QWidget()
        container.setProperty("sidepanel", True)
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        if title:
            lab = QLabel(title)
            lab.setProperty("subheading", True)
            lab.setContentsMargins(10, 8, 8, 6)
            lay.addWidget(lab)
        lay.addWidget(widget, 1)
        self.stack.addWidget(container)
        self._panels[key] = container
        if on_show:
            self._on_show[key] = on_show

    def show_panel(self, key: str) -> None:
        if key not in self._panels:
            return
        for k, b in self._buttons.items():
            b.setChecked(k == key)
        self.stack.setCurrentWidget(self._panels[key])
        self.current = key
        if key in self._on_show:
            self._on_show[key]()
        # isHidden() (explicit state) rather than isVisible(): works before the window is shown
        if self.stack.isHidden():
            self.stack.show()
            self.visibilityChanged.emit(True)

    def hide_panel(self) -> None:
        for b in self._buttons.values():
            b.setChecked(False)
        if not self.stack.isHidden():
            self.stack.hide()
            self.visibilityChanged.emit(False)

    def toggle(self, key: str) -> None:
        if self.current == key and not self.stack.isHidden():
            self.hide_panel()
        else:
            self.show_panel(key)

    def is_open(self) -> bool:
        return not self.stack.isHidden()
