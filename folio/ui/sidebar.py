"""Left sidebar: an icon rail switching between panels (thumbnails, bookmarks, search...)."""
from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QFrame, QLabel, QListView, QStackedWidget,
                               QStyle, QStyledItemDelegate, QToolButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from folio.ui import icons, theme

THUMB_W, THUMB_H = 112, 146


# ---------------------------------------------------------------- thumbnails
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
            return f"Page {row + 1}"
        return None

    def flags(self, index):
        f = super().flags(index)
        return f | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled if index.isValid() else f | Qt.ItemIsDropEnabled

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
        return QSize(THUMB_W + 22, THUMB_H + 30)

    def paint(self, p: QPainter, option, index) -> None:
        c = theme.colors()
        r = option.rect
        row = index.row()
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
        k = min(THUMB_W / max(w, 1), THUMB_H / max(h, 1))
        tw, th = max(8, int(w * k)), max(8, int(h * k))
        box = QRect(r.x() + (r.width() - tw) // 2, r.y() + 6 + (THUMB_H - th) // 2, tw, th)
        pm = index.data(Qt.UserRole)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["page_shadow"]))
        p.drawRect(box.adjusted(1, 2, 2, 3))
        if pm is not None:
            p.drawPixmap(box, pm)
        else:
            p.fillRect(box, QColor("#ffffff"))
            self.panel.request(row)
        border = QColor(c["accent"]) if current else QColor(c["border"])
        p.setPen(border)
        p.setBrush(Qt.NoBrush)
        p.setRenderHint(QPainter.Antialiasing, False)
        if current:
            p.setPen(QColor(c["accent"]))
            p.drawRect(box.adjusted(-2, -2, 1, 1))
            p.drawRect(box.adjusted(-1, -1, 0, 0))
        else:
            p.drawRect(box.adjusted(0, 0, -1, -1))
        p.setPen(QColor(c["accent"]) if current else QColor(c["dim"]))
        f = QFont(option.font)
        f.setPointSizeF(max(7.5, f.pointSizeF() - 1))
        if current:
            f.setBold(True)
        p.setFont(f)
        p.drawText(QRect(r.x(), r.y() + 8 + THUMB_H, r.width(), 18), Qt.AlignHCenter | Qt.AlignVCenter,
                   index.data(Qt.DisplayRole))
        p.restore()


class ThumbnailPanel(QListView):
    pageActivated = Signal(int)

    def __init__(self, view, parent=None):
        super().__init__(parent)
        self.view = view
        self.current = 0
        self._pending: set[int] = set()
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
        self.setMouseTracking(True)
        self.clicked.connect(lambda idx: self.pageActivated.emit(idx.row()))
        self.activated.connect(lambda idx: self.pageActivated.emit(idx.row()))
        self._timer = QTimer(self)
        self._timer.setInterval(15)
        self._timer.timeout.connect(self._render_some)

    def request(self, row: int) -> None:
        self._pending.add(row)
        if not self._timer.isActive():
            self._timer.start()

    def _visible_rows(self) -> set[int]:
        vr = self.viewport().rect()
        out = set()
        for row in list(self._pending):
            if self.visualRect(self.model_.index(row)).intersects(vr):
                out.add(row)
        return out

    def _render_some(self) -> None:
        if not self._pending:
            self._timer.stop()
            return
        if not self.view.idle:  # main view has priority
            return
        visible = self._visible_rows()
        self._pending &= visible
        if not self._pending:
            self._timer.stop()
            return
        row = min(self._pending)
        self._pending.discard(row)
        if row >= self.view.page_count:
            return
        sizes = self.view.page_sizes()
        w, h = sizes[row]
        dpr = self.devicePixelRatioF()
        scale = min(THUMB_W / max(w, 1), THUMB_H / max(h, 1)) * dpr
        try:
            img = self.view.renderer.render_thumbnail(row, scale, self.view.color_mode)
        except Exception:
            return
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        self.model_.pixmaps[row] = pm
        idx = self.model_.index(row)
        self.update(idx)

    def set_current(self, pno: int) -> None:
        old = self.current
        self.current = pno
        for r in (old, pno):
            self.update(self.model_.index(r))
        if self.isVisible():
            self.scrollTo(self.model_.index(pno), QAbstractItemView.EnsureVisible)

    def selected_pages(self) -> list[int]:
        return sorted(i.row() for i in self.selectionModel().selectedIndexes())

    def reset_thumbnails(self) -> None:
        # (not named reset(): that would override QAbstractItemView.reset, which the model calls)
        self._pending.clear()
        self.model_.reset_all()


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
