"""Incremental search controller + inline find bar + sidebar search panel."""
from __future__ import annotations

import bisect
import html
import time

from PySide6.QtCore import QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QTextDocument
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QStyle, QStyledItemDelegate, QToolButton,
                               QVBoxLayout, QWidget)

from folio.core.search import SearchOptions, compile_query, search_page
from folio.ui import icons, theme

MAX_HITS = 20000


class SearchController(QObject):
    """Searches a document page by page in short time slices (UI stays responsive)."""
    hitsAdded = Signal()
    progress = Signal(int, int)
    finished = Signal(int)
    currentChanged = Signal(int)
    error = Signal(str)
    cleared = Signal()

    def __init__(self, view, parent=None):
        super().__init__(parent)
        self.view = view
        self.opts: SearchOptions | None = None
        self.pattern = None
        self.hits: list = []
        self._keys: list[tuple[int, int]] = []
        self.index = -1
        self._order: list[int] = []
        self._pos = 0
        self.running = False
        self.truncated = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._step)

    def start(self, opts: SearchOptions) -> None:
        self.stop()
        self.hits, self._keys, self.index = [], [], -1
        self.truncated = False
        self.view.clear_search()
        if not opts.query.strip():
            self.opts = None
            self.cleared.emit()
            return
        try:
            self.pattern = compile_query(opts)
        except ValueError as e:
            self.error.emit(str(e))
            return
        self.opts = opts
        n = self.view.page_count
        cur = self.view.current_page
        self._order = list(range(cur, n)) + list(range(0, cur))
        self._pos = 0
        self.running = True
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.running = False

    def clear(self) -> None:
        self.stop()
        self.opts = None
        self.hits, self._keys, self.index = [], [], -1
        self.view.clear_search()
        self.cleared.emit()

    def rerun(self) -> None:
        if self.opts:
            self.start(self.opts)

    def _step(self) -> None:
        if not self.running:
            return
        doc = self.view.doc
        t0 = time.perf_counter()
        added = False
        while self._pos < len(self._order) and time.perf_counter() - t0 < 0.025:
            pno = self._order[self._pos]
            self._pos += 1
            if pno >= doc.page_count:
                continue
            try:
                page_hits = search_page(doc.load_page(pno), self.opts, self.pattern, self.view.page_text)
            except Exception:
                page_hits = []
            if not page_hits:
                continue
            self.view.add_search_hits(pno, [r for h in page_hits for r in h.rects])
            for h in page_hits:
                key = (h.page, h.start)
                i = bisect.bisect_left(self._keys, key)
                self._keys.insert(i, key)
                self.hits.insert(i, h)
                if 0 <= i <= self.index:
                    self.index += 1
            added = True
            if self.index < 0:
                self.index = self._first_at_or_after(self.view.current_page)
                self._show_current()
            if len(self.hits) >= MAX_HITS:
                self.truncated = True
                self._pos = len(self._order)
                break
        if added:
            self.hitsAdded.emit()
        self.progress.emit(self._pos, len(self._order))
        if self._pos >= len(self._order):
            self.running = False
            self.finished.emit(len(self.hits))
        else:
            self._timer.start()

    def _first_at_or_after(self, pno: int) -> int:
        i = bisect.bisect_left(self._keys, (pno, -1))
        return i if i < len(self.hits) else 0

    def _show_current(self) -> None:
        if 0 <= self.index < len(self.hits):
            h = self.hits[self.index]
            self.view.set_current_hit(h.page, h.rects)
            self.currentChanged.emit(self.index)

    def next(self) -> None:
        if not self.hits:
            return
        cur = self.view.current_page
        if self.index >= 0 and abs(self.hits[self.index].page - cur) <= 1:
            self.index = (self.index + 1) % len(self.hits)
        else:
            self.index = self._first_at_or_after(cur)
        self._show_current()

    def prev(self) -> None:
        if not self.hits:
            return
        cur = self.view.current_page
        if self.index >= 0 and abs(self.hits[self.index].page - cur) <= 1:
            self.index = (self.index - 1) % len(self.hits)
        else:
            i = bisect.bisect_left(self._keys, (cur, -1)) - 1
            self.index = i % len(self.hits)
        self._show_current()

    def goto(self, index: int) -> None:
        if 0 <= index < len(self.hits):
            self.index = index
            self._show_current()


class OptionsMixin:
    def _make_options(self) -> dict[str, QAction]:
        acts = {}
        for key, text, default in (("case", "Match case", False), ("words", "Whole words", False),
                                   ("regex", "Regular expression", False),
                                   ("accents", "Ignore accents (ά = α)", True)):
            a = QAction(text, self)
            a.setCheckable(True)
            a.setChecked(default)
            a.toggled.connect(lambda _=False: self._run_now())
            acts[key] = a
        return acts

    def options(self, query: str) -> SearchOptions:
        o = self._opts
        return SearchOptions(query, o["case"].isChecked(), o["words"].isChecked(), o["regex"].isChecked(),
                             o["accents"].isChecked())


class FindBar(QFrame, OptionsMixin):
    """Floating find bar (Ctrl+F) shown over the top-right of the page view."""
    closed = Signal()
    showAll = Signal()

    def __init__(self, controller: SearchController, parent=None):
        super().__init__(parent)
        self.ctl = controller
        self.setProperty("findbar", True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 6, 5)
        lay.setSpacing(4)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Find in document")
        self.edit.setClearButtonEnabled(True)
        self.edit.setMinimumWidth(220)
        self.count = QLabel("")
        self.count.setProperty("dim", True)
        self.count.setMinimumWidth(64)
        self._opts = self._make_options()
        opt_btn = QToolButton()
        icons.bind(opt_btn, "cog-outline")
        opt_btn.setToolTip("Search options")
        menu = QMenu(opt_btn)
        for a in self._opts.values():
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction("Show all results in sidebar", self.showAll.emit)
        opt_btn.setMenu(menu)
        opt_btn.setPopupMode(QToolButton.InstantPopup)
        prev_btn, next_btn, close_btn = QToolButton(), QToolButton(), QToolButton()
        icons.bind(prev_btn, "chevron-up")
        icons.bind(next_btn, "chevron-down")
        icons.bind(close_btn, "close")
        prev_btn.setToolTip("Previous result (Shift+Enter)")
        next_btn.setToolTip("Next result (Enter)")
        close_btn.setToolTip("Close (Esc)")
        for w in (self.edit, self.count, opt_btn, prev_btn, next_btn, close_btn):
            lay.addWidget(w)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(220)
        self._debounce.timeout.connect(self._run_now)
        self.edit.textChanged.connect(lambda _t: self._debounce.start())
        self.edit.returnPressed.connect(self._enter)
        prev_btn.clicked.connect(self.ctl.prev)
        next_btn.clicked.connect(self.ctl.next)
        close_btn.clicked.connect(self.close_bar)
        self.ctl.hitsAdded.connect(self._update_count)
        self.ctl.currentChanged.connect(lambda _i: self._update_count())
        self.ctl.finished.connect(lambda _n: self._update_count())
        self.ctl.error.connect(lambda msg: self.count.setText("⚠"))
        self.ctl.cleared.connect(lambda: self.count.setText(""))
        self.hide()

    def _run_now(self) -> None:
        self._debounce.stop()
        text = self.edit.text()
        if self.ctl.opts and self.ctl.opts == self.options(text):
            return
        self.ctl.start(self.options(text))

    def _enter(self) -> None:
        from PySide6.QtWidgets import QApplication
        if self._debounce.isActive() or (self.ctl.opts is None and self.edit.text()):
            self._run_now()
            return
        if QApplication.keyboardModifiers() & Qt.ShiftModifier:
            self.ctl.prev()
        else:
            self.ctl.next()

    def _update_count(self) -> None:
        n = len(self.ctl.hits)
        if not self.ctl.opts:
            self.count.setText("")
        elif n == 0:
            self.count.setText("searching…" if self.ctl.running else "no results")
        else:
            more = "+" if self.ctl.truncated or self.ctl.running else ""
            self.count.setText(f"{self.ctl.index + 1} / {n}{more}")

    def open_bar(self, text: str | None = None) -> None:
        self.show()
        self.raise_()
        if text:
            self.edit.setText(text)
        self.edit.setFocus()
        self.edit.selectAll()

    def close_bar(self) -> None:
        self.hide()
        self.ctl.clear()
        self.closed.emit()

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key_Escape:
            self.close_bar()
            return
        super().keyPressEvent(ev)


class _HitDelegate(QStyledItemDelegate):
    def paint(self, p, option, index):
        self.initStyleOption(option, index)
        c = theme.colors()
        p.save()
        if option.state & QStyle.State_Selected:
            p.setPen(Qt.NoPen)
            from PySide6.QtGui import QColor
            p.setBrush(QColor(c["accent_soft"]))
            p.drawRoundedRect(QRectF(option.rect).adjusted(2, 1, -2, -1), 5, 5)
        doc = QTextDocument()
        doc.setDefaultFont(option.font)
        doc.setHtml(index.data(Qt.UserRole + 1) or "")
        doc.setTextWidth(option.rect.width() - 12)
        p.translate(option.rect.left() + 6, option.rect.top() + 3)
        doc.drawContents(p)
        p.restore()

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 46)


class SearchPanel(QWidget, OptionsMixin):
    """Sidebar panel listing all results with context."""

    def __init__(self, controller: SearchController, parent=None):
        super().__init__(parent)
        self.ctl = controller
        self.setProperty("sidepanel", True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 4)
        lay.setSpacing(6)
        title = QLabel("Search")
        title.setProperty("subheading", True)
        lay.addWidget(title)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Search text…")
        self.edit.setClearButtonEnabled(True)
        lay.addWidget(self.edit)
        self._opts = self._make_options()
        opts_row = QWidget()
        orow = QVBoxLayout(opts_row)
        orow.setContentsMargins(2, 0, 0, 0)
        orow.setSpacing(1)
        for a in self._opts.values():
            cb = QCheckBox(a.text())
            cb.setChecked(a.isChecked())
            cb.toggled.connect(a.setChecked)
            a.toggled.connect(cb.setChecked)
            orow.addWidget(cb)
        lay.addWidget(opts_row)
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        lay.addWidget(self.status)
        self.list = QListWidget()
        self.list.setItemDelegate(_HitDelegate(self.list))
        self.list.setUniformItemSizes(True)
        lay.addWidget(self.list, 1)
        self.edit.returnPressed.connect(self._run_now)
        self.list.currentRowChanged.connect(self._row_changed)
        self.ctl.hitsAdded.connect(self._refill)
        self.ctl.finished.connect(lambda n: self._refill())
        self.ctl.cleared.connect(self._refill)
        self.ctl.error.connect(lambda msg: self.status.setText(msg))
        self.ctl.currentChanged.connect(self._sync_current)
        self._filling = False

    def _run_now(self) -> None:
        self.ctl.start(self.options(self.edit.text()))

    def focus_search(self, text: str | None = None) -> None:
        if text is not None:
            self.edit.setText(text)
        self.edit.setFocus()
        self.edit.selectAll()

    def _refill(self) -> None:
        self._filling = True
        self.list.setUpdatesEnabled(False)
        self.list.clear()
        pdfdoc = self.ctl.view.pdfdoc
        for i, h in enumerate(self.ctl.hits[:3000]):
            left, mid, right = h.context
            ctx = (f"{html.escape(left)}<b style='background:#ffd84d;color:#000'>{html.escape(mid)}</b>"
                   f"{html.escape(right)}")
            label = pdfdoc.page_label(h.page)
            it = QListWidgetItem()
            it.setData(Qt.UserRole + 1, f"<span style='color:gray'>Page {html.escape(label)}</span><br>{ctx}")
            it.setData(Qt.UserRole, i)
            self.list.addItem(it)
        self.list.setUpdatesEnabled(True)
        n = len(self.ctl.hits)
        if self.ctl.opts is None:
            self.status.setText("")
        else:
            pages = len({h.page for h in self.ctl.hits})
            state = " (searching…)" if self.ctl.running else ""
            more = " — showing first 3000" if n > 3000 else ""
            self.status.setText(f"{n}{'+' if self.ctl.truncated else ''} results on {pages} pages{state}{more}")
        self._filling = False
        self._sync_current(self.ctl.index)

    def _row_changed(self, row: int) -> None:
        if not self._filling and row >= 0:
            self.ctl.goto(row)

    def _sync_current(self, index: int) -> None:
        if 0 <= index < self.list.count() and self.list.currentRow() != index:
            self._filling = True
            self.list.setCurrentRow(index)
            self._filling = False
