"""Document tabs whose tab bar can live somewhere else (in the Home / Tools / documents strip)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QStackedWidget, QTabBar, QVBoxLayout, QWidget


class DocTabs(QWidget):
    """The part of QTabWidget's interface that Folio uses, with a detached QTabBar (`bar`)."""
    currentChanged = Signal(int)
    tabCloseRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        lay.addWidget(self.pages)
        self.bar = QTabBar()
        self.bar.setDocumentMode(True)
        self.bar.setTabsClosable(True)
        self.bar.setMovable(True)
        self.bar.setExpanding(False)
        self.bar.setUsesScrollButtons(True)
        self.bar.setElideMode(Qt.ElideMiddle)
        self.bar.setDrawBase(False)
        self._order: list[QWidget] = []
        self.bar.currentChanged.connect(self._bar_changed)
        self.bar.tabCloseRequested.connect(self.tabCloseRequested)
        self.bar.tabMoved.connect(self._moved)

    def _bar_changed(self, i: int) -> None:
        if 0 <= i < len(self._order):
            self.pages.setCurrentWidget(self._order[i])
        self.currentChanged.emit(i)

    def _moved(self, a: int, b: int) -> None:
        self._order.insert(b, self._order.pop(a))

    # -- QTabWidget-like interface
    def tabBar(self) -> QTabBar:
        return self.bar

    def count(self) -> int:
        return len(self._order)

    def widget(self, i: int):
        return self._order[i] if 0 <= i < len(self._order) else None

    def indexOf(self, w) -> int:
        return self._order.index(w) if w in self._order else -1

    def currentIndex(self) -> int:
        return self.bar.currentIndex()

    def currentWidget(self):
        return self.widget(self.bar.currentIndex())

    def addTab(self, w, icon, text: str) -> int:
        return self.insertTab(len(self._order), w, icon, text)

    def insertTab(self, i: int, w, icon, text: str) -> int:
        i = max(0, min(i, len(self._order)))
        self.pages.addWidget(w)
        self._order.insert(i, w)
        self.bar.insertTab(i, icon, text)
        return i

    def removeTab(self, i: int) -> None:
        w = self.widget(i)
        if w is None:
            return
        self._order.pop(i)
        self.bar.removeTab(i)
        self.pages.removeWidget(w)
        cur = self.currentWidget()
        if cur is not None:
            self.pages.setCurrentWidget(cur)

    def setCurrentIndex(self, i: int) -> None:
        self.bar.setCurrentIndex(i)
        if self.widget(i) is not None:
            self.pages.setCurrentWidget(self.widget(i))

    def setCurrentWidget(self, w) -> None:
        self.setCurrentIndex(self.indexOf(w))

    def setTabText(self, i: int, text: str) -> None:
        self.bar.setTabText(i, text)

    def setTabToolTip(self, i: int, text: str) -> None:
        self.bar.setTabToolTip(i, text)

    def tabText(self, i: int) -> str:
        return self.bar.tabText(i)
