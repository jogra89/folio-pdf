"""Ctrl+K command palette: fuzzy-search and run any command."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QDialog, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout


def _score(query: str, label: str) -> int:
    q = query.lower().strip()
    if not q:
        return 1
    lab = label.lower()
    words = q.split()
    if all(w in lab for w in words):
        pos = lab.find(words[0])
        bonus = 40 if lab.startswith(words[0]) or f" {words[0]}" in lab else 0
        return 200 - pos + bonus
    # subsequence match
    i = 0
    for ch in lab:
        if i < len(q) and ch == q[i]:
            i += 1
    return 20 if i == len(q) else 0


class CommandPalette(QDialog):
    def __init__(self, actions: list[QAction], parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setProperty("card", True)
        self.actions = [a for a in actions if a.text()]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Type a command… (e.g. merge, ocr, rotate, dark)")
        self.list = QListWidget()
        self.list.setIconSize(QSize(18, 18))
        self.list.setUniformItemSizes(True)
        lay.addWidget(self.edit)
        lay.addWidget(self.list)
        self.resize(560, 420)
        self.edit.textChanged.connect(self._filter)
        self.edit.returnPressed.connect(self._run)
        self.list.itemActivated.connect(lambda _it: self._run())
        self._filter("")

    def _filter(self, text: str) -> None:
        scored = []
        for a in self.actions:
            cat = a.property("category") or ""
            label = f"{cat}: {a.text().replace('&', '')}" if cat else a.text().replace("&", "")
            s = _score(text, label + " " + (a.property("keywords") or ""))
            if s > 0:
                scored.append((-s, label, a))
        scored.sort(key=lambda t: (t[0], t[1]))
        self.list.clear()
        for _s, label, a in scored[:60]:
            sc = a.shortcut().toString(QKeySequence.NativeText)
            it = QListWidgetItem(a.icon(), f"{label}    {sc}" if sc else label)
            it.setData(Qt.UserRole, a)
            if not a.isEnabled():
                it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
            self.list.addItem(it)
        for i in range(self.list.count()):
            if self.list.item(i).flags() & Qt.ItemIsEnabled:
                self.list.setCurrentRow(i)
                break

    def _run(self) -> None:
        it = self.list.currentItem()
        if it is None or not it.flags() & Qt.ItemIsEnabled:
            return
        act = it.data(Qt.UserRole)
        self.accept()
        act.trigger()

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp):
            self.list.keyPressEvent(ev)
            return
        super().keyPressEvent(ev)

    def popup(self) -> None:
        par = self.parentWidget()
        if par is not None:
            g = par.geometry()
            self.move(g.x() + (g.width() - self.width()) // 2, g.y() + 90)
        self.show()
        self.edit.setFocus()
