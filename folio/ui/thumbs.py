"""Page thumbnail grid used by the sidebar and the Organize Pages view.

Thumbnails render lazily (only visible ones, only while the main view is idle).
Supports drag & drop: reorder pages, drag pages into another open document, drop files to insert.
"""
from __future__ import annotations

import json
import os
import weakref

from PySide6.QtCore import (QAbstractListModel, QMimeData, QModelIndex, QPoint, QRect, QRectF, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QDrag, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate

from folio.ui import theme

MIME_PAGES = "application/x-folio-pages"
# id(PdfDocument) -> PdfDocument, so pages can be dragged between open documents
DOC_REGISTRY: "weakref.WeakValueDictionary[int, object]" = weakref.WeakValueDictionary()


class ThumbModel(QAbstractListModel):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.pixmaps: dict[int, QPixmap] = {}
        self.labels: dict[int, str] = {}

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else self.panel.view.page_count

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if role == Qt.DisplayRole:
            lab = self.labels.get(row)
            if lab is None:
                lab = self.labels[row] = self.panel.view.pdfdoc.page_label(row)
            return lab
        if role == Qt.UserRole:
            return self.pixmaps.get(row)
        if role == Qt.ToolTipRole:
            w, h = self.panel.view.page_sizes()[row] if row < len(self.panel.view.page_sizes()) else (0, 0)
            return f"Page {row + 1}  ·  {w / 72 * 25.4:.0f} × {h / 72 * 25.4:.0f} mm"
        return None

    def flags(self, index):
        f = super().flags(index)
        if index.isValid():
            return f | Qt.ItemIsDragEnabled
        return f | Qt.ItemIsDropEnabled

    def reset_all(self) -> None:
        self.beginResetModel()
        self.pixmaps.clear()
        self.labels.clear()
        self.endResetModel()

    def invalidate(self, pages) -> None:
        for p in pages:
            self.pixmaps.pop(p, None)
            idx = self.index(p)
            self.dataChanged.emit(idx, idx)


class ThumbDelegate(QStyledItemDelegate):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel

    def sizeHint(self, option, index) -> QSize:
        return QSize(self.panel.thumb_w + 22, self.panel.thumb_h + 30)

    def paint(self, p: QPainter, option, index) -> None:
        c = theme.colors()
        r = option.rect
        row = index.row()
        tw_max, th_max = self.panel.thumb_w, self.panel.thumb_h
        selected = bool(option.state & QStyle.State_Selected)
        current = row == self.panel.current
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        if selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["accent_soft"]))
            p.drawRoundedRect(QRectF(r).adjusted(3, 2, -3, -2), 8, 8)
        sizes = self.panel.view.page_sizes()
        w, h = sizes[row] if row < len(sizes) else (595, 842)
        k = min(tw_max / max(w, 1), th_max / max(h, 1))
        tw, th = max(8, int(w * k)), max(8, int(h * k))
        box = QRect(r.x() + (r.width() - tw) // 2, r.y() + 6 + (th_max - th) // 2, tw, th)
        pm = index.data(Qt.UserRole)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["page_shadow"]))
        p.drawRect(box.adjusted(1, 2, 2, 3))
        if pm is not None:
            p.drawPixmap(box, pm)
        else:
            p.fillRect(box, QColor("#ffffff"))
            self.panel.request(row)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setBrush(Qt.NoBrush)
        if current or selected:
            p.setPen(QPen(QColor(c["accent"]), 2))
            p.drawRect(box.adjusted(-1, -1, 0, 0))
        else:
            p.setPen(QColor(c["border"]))
            p.drawRect(box.adjusted(0, 0, -1, -1))
        p.setPen(QColor(c["accent"]) if current else QColor(c["dim"]))
        f = QFont(option.font)
        f.setPointSizeF(max(7.5, f.pointSizeF() - 1))
        f.setBold(current)
        p.setFont(f)
        p.drawText(QRect(r.x(), r.y() + 8 + th_max, r.width(), 18), Qt.AlignHCenter | Qt.AlignVCenter,
                   index.data(Qt.DisplayRole))
        p.restore()


class ThumbnailPanel(QListView):
    pageActivated = Signal(int)
    pageDoubleClicked = Signal(int)
    pagesMoved = Signal(list, int)              # pages, target position
    pagesCopiedIn = Signal(int, list, int)      # source doc id, pages, target
    filesDropped = Signal(list, int)            # paths, target
    deleteRequested = Signal(list)
    contextMenuRequested = Signal(list, QPoint, int)  # pages, global pos, row under cursor (-1 = none)

    def __init__(self, view, parent=None, thumb_w: int = 112, thumb_h: int = 146):
        super().__init__(parent)
        self.view = view
        self.thumb_w, self.thumb_h = thumb_w, thumb_h
        self.current = 0
        self._pending: set[int] = set()
        self._drop_row: int | None = None
        self.model_ = ThumbModel(self)
        self.setModel(self.model_)
        self.setItemDelegate(ThumbDelegate(self))
        self.setViewMode(QListView.IconMode)
        self.setFlow(QListView.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(2)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDropIndicatorShown(False)
        self.setMouseTracking(True)
        self.clicked.connect(lambda idx: self.pageActivated.emit(idx.row()))
        self.activated.connect(lambda idx: self.pageActivated.emit(idx.row()))
        self.doubleClicked.connect(lambda idx: self.pageDoubleClicked.emit(idx.row()))
        self._timer = QTimer(self)
        self._timer.setInterval(15)
        self._timer.timeout.connect(self._render_some)
        DOC_REGISTRY[id(view.pdfdoc)] = view.pdfdoc

    # ---------------------------------------------------------------- render
    def set_thumb_size(self, w: int) -> None:
        self.thumb_w, self.thumb_h = int(w), int(w * 1.3)
        self.model_.pixmaps.clear()
        self.setGridSize(QSize())  # force relayout with the new sizeHint
        self.doItemsLayout()
        self.viewport().update()

    def request(self, row: int) -> None:
        self._pending.add(row)
        if not self._timer.isActive():
            self._timer.start()

    def _render_some(self) -> None:
        if not self._pending:
            self._timer.stop()
            return
        if not self.view.idle and self.view.isVisible():  # the main view has priority
            return
        vr = self.viewport().rect()
        visible = {r for r in self._pending if self.visualRect(self.model_.index(r)).intersects(vr)}
        self._pending = visible
        if not visible:
            self._timer.stop()
            return
        row = min(visible)
        self._pending.discard(row)
        if row >= self.view.page_count:
            return
        w, h = self.view.page_sizes()[row]
        dpr = self.devicePixelRatioF()
        scale = min(self.thumb_w / max(w, 1), self.thumb_h / max(h, 1)) * dpr
        try:
            img = self.view.renderer.render_thumbnail(row, scale, self.view.color_mode)
        except Exception:
            return
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        self.model_.pixmaps[row] = pm
        self.update(self.model_.index(row))

    # ------------------------------------------------------------- selection
    def set_current(self, pno: int) -> None:
        old = self.current
        self.current = pno
        for r in (old, pno):
            self.update(self.model_.index(r))
        if self.isVisible():
            self.scrollTo(self.model_.index(pno), QAbstractItemView.EnsureVisible)

    def selected_pages(self) -> list[int]:
        return sorted(i.row() for i in self.selectionModel().selectedIndexes())

    def select_pages(self, pages: list[int]) -> None:
        sm = self.selectionModel()
        sm.clearSelection()
        n = self.model_.rowCount()
        valid = [p for p in pages if 0 <= p < n]
        for p in valid:
            sm.select(self.model_.index(p), sm.SelectionFlag.Select)
        if valid:
            sm.setCurrentIndex(self.model_.index(valid[0]), sm.SelectionFlag.NoUpdate)
            self.scrollTo(self.model_.index(valid[0]), QAbstractItemView.EnsureVisible)

    def reset_thumbnails(self) -> None:
        # (not named reset(): that would override QAbstractItemView.reset, which the model calls)
        self._pending.clear()
        self.model_.reset_all()

    # ----------------------------------------------------------- drag & drop
    def startDrag(self, actions) -> None:
        pages = self.selected_pages()
        if not pages:
            return
        mime = QMimeData()
        mime.setData(MIME_PAGES, json.dumps({"doc": id(self.view.pdfdoc), "pages": pages}).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        pm = self.model_.pixmaps.get(pages[0])
        if pm is not None:
            icon = pm.scaled(int(64 * pm.devicePixelRatio()), int(84 * pm.devicePixelRatio()),
                             Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon.setDevicePixelRatio(pm.devicePixelRatio())
            if len(pages) > 1:
                painter = QPainter(icon)
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setBrush(QColor(theme.colors()["accent"]))
                painter.setPen(Qt.NoPen)
                painter.drawEllipse(QRectF(2, 2, 24, 24))
                painter.setPen(QColor("white"))
                painter.drawText(QRectF(2, 2, 24, 24), Qt.AlignCenter, str(len(pages)))
                painter.end()
            drag.setPixmap(icon)
        drag.exec(Qt.MoveAction | Qt.CopyAction, Qt.MoveAction)
        self._set_drop_row(None)

    def _accepts(self, mime) -> bool:
        if mime.hasFormat(MIME_PAGES):
            return True
        return mime.hasUrls() and any(u.isLocalFile() and os.path.isfile(u.toLocalFile()) for u in mime.urls())

    def _drop_target(self, pos: QPoint) -> int:
        n = self.model_.rowCount()
        if n == 0:
            return 0
        for dx, dy in ((0, 0), (-30, 0), (30, 0), (0, -30), (0, 30), (-60, 0), (60, 0)):
            idx = self.indexAt(pos + QPoint(dx, dy))
            if idx.isValid():
                r = self.visualRect(idx)
                return idx.row() + (1 if pos.x() > r.center().x() else 0)
        last = self.visualRect(self.model_.index(n - 1))
        if pos.y() > last.bottom() or (pos.y() >= last.top() and pos.x() > last.right()):
            return n
        return 0

    def _set_drop_row(self, row: int | None) -> None:
        if row != self._drop_row:
            self._drop_row = row
            self.viewport().update()

    def dragEnterEvent(self, ev) -> None:
        if self._accepts(ev.mimeData()):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragMoveEvent(self, ev) -> None:
        if not self._accepts(ev.mimeData()):
            ev.ignore()
            return
        self._set_drop_row(self._drop_target(ev.position().toPoint()))
        internal = ev.mimeData().hasFormat(MIME_PAGES) and ev.source() is self
        ev.setDropAction(Qt.MoveAction if internal else Qt.CopyAction)
        ev.accept()
        # auto-scroll near the edges
        y = ev.position().y()
        sb = self.verticalScrollBar()
        if y < 30:
            sb.setValue(sb.value() - 20)
        elif y > self.viewport().height() - 30:
            sb.setValue(sb.value() + 20)

    def dragLeaveEvent(self, ev) -> None:
        self._set_drop_row(None)

    def dropEvent(self, ev) -> None:
        target = self._drop_target(ev.position().toPoint())
        self._set_drop_row(None)
        mime = ev.mimeData()
        if mime.hasFormat(MIME_PAGES):
            data = json.loads(bytes(mime.data(MIME_PAGES)).decode())
            if data.get("doc") == id(self.view.pdfdoc):
                self.pagesMoved.emit(list(data["pages"]), target)
            else:
                self.pagesCopiedIn.emit(int(data["doc"]), list(data["pages"]), target)
            ev.setDropAction(Qt.CopyAction)
            ev.accept()
            return
        paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile() and os.path.isfile(u.toLocalFile())]
        if paths:
            self.filesDropped.emit(paths, target)
            ev.acceptProposedAction()

    def paintEvent(self, ev) -> None:
        super().paintEvent(ev)
        if self._drop_row is None:
            return
        n = self.model_.rowCount()
        if n == 0:
            return
        if self._drop_row < n:
            r = self.visualRect(self.model_.index(self._drop_row))
            x = r.left() + 1
        else:
            r = self.visualRect(self.model_.index(n - 1))
            x = r.right() - 1
        p = QPainter(self.viewport())
        p.setPen(QPen(QColor(theme.colors()["accent"]), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(x, r.top() + 6, x, r.bottom() - 6)
        p.end()

    # ------------------------------------------------------------ menus/keys
    def contextMenuEvent(self, ev) -> None:
        idx = self.indexAt(ev.pos())
        if idx.isValid() and not self.selectionModel().isSelected(idx):
            self.select_pages([idx.row()])
        pages = self.selected_pages() or ([idx.row()] if idx.isValid() else [])
        self.contextMenuRequested.emit(pages, ev.globalPos(), idx.row() if idx.isValid() else -1)

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key_Delete and self.selected_pages():
            self.deleteRequested.emit(self.selected_pages())
            return
        super().keyPressEvent(ev)
