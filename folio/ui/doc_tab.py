"""One open document: sidebar + page view + find bar."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QSplitter, QWidget

from folio.core.document import PdfDocument
from folio.ui.pageview import PageView
from folio.ui.search_ui import FindBar, SearchController, SearchPanel
from folio.ui.sidebar import OutlinePanel, Sidebar, ThumbnailPanel


class _ViewContainer(QWidget):
    """Hosts the page view and keeps the floating find bar at the top-right."""

    def __init__(self, view: PageView, parent=None):
        super().__init__(parent)
        self.view = view
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(view)
        self.findbar: FindBar | None = None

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
    modifiedChanged = Signal(bool)
    pageChanged = Signal(int)
    zoomChanged = Signal(float)
    message = Signal(str)
    documentChanged = Signal(str)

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

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self.sidebar.stack)
        self.splitter.addWidget(self.container)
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
        self.outline.destActivated.connect(lambda p, pt: self.view.goto_dest(p, pt))
        self.findbar.showAll.connect(self._show_all_results)
        pdfdoc.add_listener(self._on_doc_changed)
        self.sidebar.hide_panel()

    # ------------------------------------------------------------------ info
    @property
    def title(self) -> str:
        return self.pdfdoc.display_name

    def _page_changed(self, pno: int) -> None:
        self.thumbs.set_current(pno)
        self.pageChanged.emit(pno)

    def _on_doc_changed(self, kind: str, pages) -> None:
        if kind == "content":
            self.thumbs.model_.invalidate(range(self.pdfdoc.page_count) if pages is None else pages)
        elif kind in ("structure", "reload"):
            self.thumbs.reset_thumbnails()
            self.thumbs.set_current(self.view.current_page)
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
        text = self.view.selected_text() if self.view.has_selection() else None
        if text and ("\n" in text or len(text) > 80):
            text = None
        self.findbar.open_bar(text)
        self.container.place_findbar()

    def _show_all_results(self) -> None:
        self.sidebar.show_panel("search")
        self.search_panel.edit.setText(self.findbar.edit.text())
        self.search_panel._refill()

    def toggle_sidebar(self) -> None:
        if self.sidebar.is_open():
            self.sidebar.hide_panel()
        else:
            self.sidebar.show_panel(self.sidebar.current or "thumbs")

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
        self.search.stop()
        self.pdfdoc.remove_listener(self._on_doc_changed)
        self.view.detach()
        self.pdfdoc.close()
