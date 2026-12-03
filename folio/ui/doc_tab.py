"""One open document: sidebar + page view (or Organize grid) + find bar, and page operations."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QTimer, Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSplitter, QStackedWidget, QVBoxLayout,
                               QWidget)

from folio.core import pages as core
from folio.core.document import PdfDocument
from folio.ui.pageview import PageView
from folio.ui.search_ui import FindBar, SearchController, SearchPanel
from folio.ui.sidebar import OutlinePanel, Sidebar
from folio.ui.thumbs import DOC_REGISTRY, ThumbnailPanel


class _ViewContainer(QWidget):
    """Hosts the page view, an optional info banner, and the floating find bar at the top-right."""

    def __init__(self, view: PageView, parent=None):
        super().__init__(parent)
        self.view = view
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.banner = QFrame()
        self.banner.setProperty("ribbon", True)
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(12, 6, 8, 6)
        self.banner_icon = QLabel()
        self.banner_text = QLabel()
        self.banner_text.setWordWrap(True)
        bl.addWidget(self.banner_icon)
        bl.addWidget(self.banner_text, 1)
        self._banner_buttons = QHBoxLayout()
        bl.addLayout(self._banner_buttons)
        self.banner.hide()
        lay.addWidget(self.banner)
        lay.addWidget(view, 1)
        self.findbar: FindBar | None = None

    def show_banner(self, text: str, buttons) -> None:
        from folio.ui import icons
        while self._banner_buttons.count():
            w = self._banner_buttons.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.banner_icon.setPixmap(icons.icon("information-outline").pixmap(18, 18))
        self.banner_text.setText(text)
        for i, (label, cb) in enumerate(buttons):
            b = QPushButton(label)
            if i == 0:
                b.setProperty("accent", True)
            b.clicked.connect(cb)
            self._banner_buttons.addWidget(b)
        self.banner.show()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self.place_findbar()

    def place_findbar(self) -> None:
        fb = self.findbar
        if fb is None:
            return
        fb.adjustSize()
        sb = self.view.verticalScrollBar().width() if self.view.verticalScrollBar().isVisible() else 0
        fb.move(max(8, self.width() - fb.width() - sb - 14), 10)


class DocumentTab(QWidget):
    titleChanged = Signal()
    aboutToClose = Signal()
    modifiedChanged = Signal(bool)
    pageChanged = Signal(int)
    zoomChanged = Signal(float)
    message = Signal(str)
    documentChanged = Signal(str)
    pageMenuRequested = Signal(list, QPoint, int)
    organizeModeChanged = Signal(bool)

    def __init__(self, pdfdoc: PdfDocument, parent=None):
        super().__init__(parent)
        self.pdfdoc = pdfdoc
        self.view = PageView(pdfdoc)
        self.search = SearchController(self.view, self)
        self.sidebar = Sidebar()
        self.thumbs = ThumbnailPanel(self.view)
        self.outline = OutlinePanel(self.view)
        self.search_panel = SearchPanel(self.search)
        self.sidebar.add_panel("thumbs", "view-grid-outline", "Page thumbnails", self.thumbs, "Pages")
        self.sidebar.add_panel("outline", "bookmark-multiple-outline", "Bookmarks", self.outline, "Bookmarks",
                               on_show=self.outline.ensure_loaded)
        self.sidebar.add_panel("search", "text-search", "Search results", self.search_panel)

        self.container = _ViewContainer(self.view)
        self.findbar = FindBar(self.search, self.container)
        self.container.findbar = self.findbar
        self.center = QStackedWidget()
        self.center.addWidget(self.container)
        self.organize = None

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self.sidebar.stack)
        self.splitter.addWidget(self.center)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(1, False)
        self.splitter.setSizes([230, 1000])

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.sidebar.rail)
        lay.addWidget(self.splitter, 1)

        self.view.currentPageChanged.connect(self._page_changed)
        self.view.zoomChanged.connect(self.zoomChanged)
        self.view.message.connect(self.message)
        self.thumbs.pageActivated.connect(lambda p: self.view.goto_page(p))
        self._wire_panel(self.thumbs)
        self.outline.destActivated.connect(lambda p, pt: self.view.goto_dest(p, pt))
        self.findbar.showAll.connect(self._show_all_results)
        pdfdoc.add_listener(self._on_doc_changed)
        DOC_REGISTRY[id(pdfdoc)] = pdfdoc
        self.sidebar.hide_panel()

    # ------------------------------------------------------------------ info
    @property
    def title(self) -> str:
        return self.pdfdoc.display_name

    def _page_changed(self, pno: int) -> None:
        self.thumbs.set_current(pno)
        if self.organize is not None:
            self.organize.grid.set_current(pno)
        self.pageChanged.emit(pno)

    def _panels(self) -> list[ThumbnailPanel]:
        return [self.thumbs] + ([self.organize.grid] if self.organize is not None else [])

    def _on_doc_changed(self, kind: str, pages) -> None:
        if kind == "content":
            targets = range(self.pdfdoc.page_count) if pages is None else pages
            for panel in self._panels():
                panel.model_.invalidate(targets)
        elif kind in ("structure", "reload"):
            if kind == "reload":
                self.hide_banner()
            for panel in self._panels():
                panel.reset_thumbnails()
                panel.set_current(self.view.current_page)
            if self.outline._loaded:
                self.outline.load()
            if self.search.opts:
                QTimer.singleShot(0, self.search.rerun)
        elif kind == "meta":
            if self.outline._loaded:
                self.outline.load()
        self.modifiedChanged.emit(self.pdfdoc.modified)
        self.titleChanged.emit()
        self.documentChanged.emit(kind)

    # --------------------------------------------------------------- actions
    def open_find(self) -> None:
        if self.in_organize():
            self.set_organize_mode(False)
        text = self.view.selected_text() if self.view.has_selection() else None
        if text and ("\n" in text or len(text) > 80):
            text = None
        self.findbar.open_bar(text)
        self.container.place_findbar()

    def _show_all_results(self) -> None:
        self.sidebar.show_panel("search")
        self.search_panel.edit.setText(self.findbar.edit.text())
        self.search_panel._refill()

    def show_banner(self, text: str, buttons) -> None:
        self.container.show_banner(text, buttons)

    def hide_banner(self) -> None:
        self.container.banner.hide()

    def toggle_sidebar(self) -> None:
        if self.sidebar.is_open():
            self.sidebar.hide_panel()
        else:
            self.sidebar.show_panel(self.sidebar.current or "thumbs")

    # -------------------------------------------------------- organize mode
    def in_organize(self) -> bool:
        return self.organize is not None and self.center.currentWidget() is self.organize

    def set_organize_mode(self, on: bool) -> None:
        if on == self.in_organize():
            return
        if on:
            if self.organize is None:
                from folio.ui.organize import OrganizeView
                self.organize = OrganizeView(self)
                populate = getattr(self.window(), "populate_organize_toolbar", None)
                if populate:
                    populate(self.organize.toolbar)
                grid = self.organize.grid
                self._wire_panel(grid)
                grid.pageDoubleClicked.connect(self._open_page_from_grid)
                self.center.addWidget(self.organize)
            self.organize.grid.set_current(self.view.current_page)
            sel = self.thumbs.selected_pages() if self.sidebar.is_open() else []
            self.organize.grid.select_pages(sel or [self.view.current_page])
            self.center.setCurrentWidget(self.organize)
            self.organize.grid.setFocus()
        else:
            self.center.setCurrentWidget(self.container)
            self.view.setFocus()
        self.organizeModeChanged.emit(on)

    def _open_page_from_grid(self, pno: int) -> None:
        self.set_organize_mode(False)
        self.view.goto_page(pno)

    def _wire_panel(self, panel: ThumbnailPanel) -> None:
        panel.pagesMoved.connect(lambda pages, target: self._safe(self.move_pages, pages, target))
        panel.pagesCopiedIn.connect(self._pages_copied_in)
        panel.filesDropped.connect(lambda paths, target: self._safe(self.insert_files, paths, target))
        panel.deleteRequested.connect(lambda pages: self._safe(self.delete_pages, pages))
        panel.contextMenuRequested.connect(self.pageMenuRequested)

    def _safe(self, fn, *args):
        try:
            return fn(*args)
        except Exception as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Pages", str(e))
            return None

    def _pages_copied_in(self, doc_id: int, pages: list, target: int) -> None:
        src = DOC_REGISTRY.get(doc_id)
        if src is None:
            return
        self._safe(self.insert_from, src, pages, target)

    # ------------------------------------------------------- page selection
    def has_page_selection(self) -> bool:
        if self.in_organize():
            return bool(self.organize.grid.selected_pages())
        return self.sidebar.is_open() and self.sidebar.current == "thumbs" and \
            len(self.thumbs.selected_pages()) > 0 and self.thumbs.hasFocus()

    def selected_pages(self) -> list[int]:
        """Pages an action should apply to: organize/thumbnail selection, else the current page."""
        if self.in_organize():
            sel = self.organize.grid.selected_pages()
            if sel:
                return sel
        elif self.sidebar.is_open() and self.sidebar.current == "thumbs":
            sel = self.thumbs.selected_pages()
            if len(sel) > 1 or (sel and sel[0] != self.view.current_page and self.thumbs.hasFocus()):
                return sel
        return [self.view.current_page]

    def _select_after(self, pages: list[int]) -> None:
        n = self.pdfdoc.page_count
        pages = [p for p in pages if 0 <= p < n]
        for panel in self._panels():
            panel.select_pages(pages)
        if pages and not self.in_organize():
            self.view.goto_page(pages[0], record=False)

    # ------------------------------------------------------- page operations
    def rotate_pages(self, pages: list[int], delta: int) -> None:
        if not pages:
            return
        with self.pdfdoc.edit(f"Rotate {_count(pages)}", kind="structure"):
            core.rotate_pages(self.pdfdoc.doc, pages, delta)
        self._select_after(pages)

    def delete_pages(self, pages: list[int]) -> None:
        pages = sorted(set(pages))
        if not pages:
            return
        with self.pdfdoc.edit(f"Delete {_count(pages)}", kind="structure"):
            core.delete_pages(self.pdfdoc.doc, pages)
        self._select_after([min(pages[0], self.pdfdoc.page_count - 1)])

    def move_pages(self, pages: list[int], target: int) -> None:
        if not pages:
            return
        with self.pdfdoc.edit(f"Move {_count(pages)}", kind="structure"):
            new = core.move_pages(self.pdfdoc.doc, pages, target)
        self._select_after(new)

    def insert_blank(self, at: int, count: int = 1, size=None) -> None:
        like = max(0, min(at - 1, self.pdfdoc.page_count - 1))
        with self.pdfdoc.edit(f"Insert {count} blank page{'s' if count != 1 else ''}", kind="structure"):
            new = core.insert_blank(self.pdfdoc.doc, at, count, size, like_page=like)
        self._select_after(new)

    def insert_files(self, paths: list[str], at: int, page_spec: str | None = None) -> None:
        new: list[int] = []
        with self.pdfdoc.edit(f"Insert {len(paths)} file{'s' if len(paths) != 1 else ''}", kind="structure"):
            pos = at
            for path in paths:
                got = core.insert_file(self.pdfdoc.doc, path, pos, page_spec)
                new.extend(got)
                pos += len(got)
        self._select_after(new)

    def insert_from(self, src: PdfDocument, pages: list[int], at: int) -> None:
        with self.pdfdoc.edit(f"Insert {_count(pages)} from {src.display_name}", kind="structure"):
            new = core.insert_from_document(self.pdfdoc.doc, src.doc, sorted(pages), at)
        self._select_after(new)

    def duplicate_pages(self, pages: list[int]) -> None:
        with self.pdfdoc.edit(f"Duplicate {_count(pages)}", kind="structure"):
            new = core.duplicate_pages(self.pdfdoc.doc, pages)
        self._select_after(new)

    def reverse_pages(self, pages: list[int] | None) -> None:
        with self.pdfdoc.edit("Reverse page order", kind="structure"):
            core.reverse_pages(self.pdfdoc.doc, pages)
        if pages:
            self._select_after(pages)

    def replace_pages(self, first: int, path: str, page_spec: str | None) -> None:
        with self.pdfdoc.edit("Replace pages", kind="structure"):
            new = core.replace_pages(self.pdfdoc.doc, first, path, page_spec)
        self._select_after(new)

    # ------------------------------------------------------------ view state
    def view_state(self) -> dict:
        return {"page": self.view.current_page, "zoom": round(self.view.zoom, 4), "fit": self.view.fit_mode,
                "mode": self.view.layout_mode, "sidebar": self.sidebar.current if self.sidebar.is_open() else None}

    def apply_view_state(self, st: dict | None, default_mode: str = "continuous", default_fit: str = "width") -> None:
        st = st or {}
        mode = st.get("mode") or default_mode
        if mode != self.view.layout_mode:
            self.view.set_layout_mode(mode)
        fit = st.get("fit", default_fit) if st else default_fit
        page = int(st.get("page", 0) or 0)

        def apply():
            if fit:
                self.view.set_fit(fit)
            elif st.get("zoom"):
                self.view.set_zoom(float(st["zoom"]))
            if 0 < page < self.pdfdoc.page_count:
                self.view.goto_page(page, record=False)
        QTimer.singleShot(0, apply)
        if st.get("sidebar"):
            self.sidebar.show_panel(st["sidebar"])

    def close_document(self) -> None:
        self.aboutToClose.emit()
        self.search.stop()
        self.pdfdoc.remove_listener(self._on_doc_changed)
        self.view.detach()
        self.pdfdoc.close()
        for panel in self._panels():
            panel.reset_thumbnails()  # rowCount() is now 0


def _count(pages) -> str:
    n = len(set(pages))
    return f"{n} page{'s' if n != 1 else ''}"
