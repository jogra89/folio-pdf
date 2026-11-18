"""Sidebar panel listing all comments/annotations, grouped by page."""
from __future__ import annotations

import pymupdf as fitz
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from folio.core import annotations as A
from folio.ui import icons

ICON = {fitz.PDF_ANNOT_HIGHLIGHT: "marker", fitz.PDF_ANNOT_UNDERLINE: "format-underline",
        fitz.PDF_ANNOT_STRIKE_OUT: "format-strikethrough", fitz.PDF_ANNOT_SQUIGGLY: "format-underline",
        fitz.PDF_ANNOT_TEXT: "comment-text-outline", fitz.PDF_ANNOT_FREE_TEXT: "form-textbox",
        fitz.PDF_ANNOT_INK: "draw", fitz.PDF_ANNOT_SQUARE: "rectangle-outline",
        fitz.PDF_ANNOT_CIRCLE: "circle-outline", fitz.PDF_ANNOT_LINE: "vector-line",
        fitz.PDF_ANNOT_STAMP: "stamper", fitz.PDF_ANNOT_POLYGON: "vector-polygon"}


class CommentsPanel(QWidget):
    def __init__(self, tab, parent=None):
        super().__init__(parent)
        self.tab = tab
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter comments…")
        self.filter.textChanged.connect(self.refresh)
        top.addWidget(self.filter, 1)
        clear = QPushButton(icons.icon("trash-can-outline"), "")
        clear.setToolTip("Delete all comments")
        clear.clicked.connect(self._delete_all)
        top.addWidget(clear)
        lay.addLayout(top)
        self.count = QLabel("")
        self.count.setProperty("dim", True)
        lay.addWidget(self.count)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(10)
        self.tree.setWordWrap(True)
        self.tree.itemClicked.connect(self._activate)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.tree, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self.refresh)
        tab.pdfdoc.add_listener(lambda kind, pages: self.isVisible() and kind != "saved" and self._timer.start())

    def refresh(self) -> None:
        if not self.isVisible() and self.tree.topLevelItemCount():
            return
        flt = self.filter.text().lower().strip()
        self.tree.clear()
        try:
            items = A.list_annotations(self.tab.pdfdoc.doc)
        except Exception:
            items = []
        by_page: dict[int, list] = {}
        for it in items:
            text = f"{it.name} {it.author} {it.content}".lower()
            if flt and flt not in text:
                continue
            by_page.setdefault(it.page, []).append(it)
        for pno in sorted(by_page):
            group = QTreeWidgetItem([f"Page {self.tab.pdfdoc.page_label(pno)}  ({len(by_page[pno])})"])
            group.setFlags(Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(group)
            for it in by_page[pno]:
                content = (it.content or "").strip().replace("\n", " ")
                if len(content) > 120:
                    content = content[:117] + "…"
                label = f"{it.name}  ·  {it.author or 'Unknown'}  ·  {it.modified}" + (f"\n{content}" if content else "")
                child = QTreeWidgetItem([label])
                child.setIcon(0, icons.icon(ICON.get(it.type, "comment-outline")))
                child.setData(0, Qt.UserRole, (it.page, it.xref))
                child.setToolTip(0, it.content or it.name)
                group.addChild(child)
            group.setExpanded(True)
        self.count.setText(f"{len(items)} comment{'s' if len(items) != 1 else ''}")

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self.refresh()

    def _activate(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        data = item.data(0, Qt.UserRole)
        if not data:
            return
        pno, xref = data
        view = self.tab.view
        from folio.ui.annot_tools import AnnotSelectTool
        if view.tool.name != "edit_annots":
            view.set_tool(AnnotSelectTool(view))
        for x, _t, rect in view.annots_on_page(pno):
            if x == xref:
                view.scroll_to_view_rect(pno, rect, center=True)
                break
        view.set_selected_annot((pno, xref))

    def _menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None or not item.data(0, Qt.UserRole):
            return
        self._activate(item)
        m = QMenu(self)
        from folio.ui.annot_tools import delete_selected
        m.addAction(icons.icon("trash-can-outline"), "Delete", lambda: delete_selected(self.tab.view))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _delete_all(self) -> None:
        items = A.list_annotations(self.tab.pdfdoc.doc)
        if not items:
            return
        r = QMessageBox.question(self, "Delete comments", f"Delete all {len(items)} comments? (You can undo this.)")
        if r != QMessageBox.Yes:
            return
        with self.tab.pdfdoc.edit("Delete all comments", kind="content"):
            doc = self.tab.pdfdoc.doc
            for pno in sorted({it.page for it in items}):
                page = doc[pno]
                for x in [it.xref for it in items if it.page == pno]:
                    a = A.find(page, x)
                    if a is not None:
                        page.delete_annot(a)
        self.refresh()
