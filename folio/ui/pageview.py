"""The page viewer widget.

Speed strategy
--------------
* Only visible pages are rendered, nearest-to-centre first, one page per event-loop tick so
  input stays responsive; the next/previous pages are prefetched when idle.
* Pages are rendered from cached MuPDF display lists, so zooming re-rasterises without
  re-parsing content streams.
* While zooming (wheel/pinch) cached pixmaps are scaled instantly; a crisp render follows
  once the gesture settles.
* Very large rasters (high zoom / huge pages) are rendered as 1024px tiles of the visible area.
* Edited pages keep their previous pixmap as a placeholder until the new one is ready.
"""
from __future__ import annotations

import bisect
import time
from collections import OrderedDict

import pymupdf as fitz
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QMenu

from folio.core.textmodel import PageText
from folio.ui import theme
from folio.ui.render import PageRenderer, PixmapCache, rot_matrix

FULL_PAGE_LIMIT = 14_000_000  # device pixels; larger pages are rendered as tiles
TILE = 1024


class Hit:
    """Mouse location resolved to a page."""
    __slots__ = ("pno", "pt", "vpos", "inside")

    def __init__(self, pno: int, pt: fitz.Point, vpos: QPointF, inside: bool):
        self.pno, self.pt, self.vpos, self.inside = pno, pt, vpos, inside


class PageView(QAbstractScrollArea):
    currentPageChanged = Signal(int)
    zoomChanged = Signal(float)
    layoutChanged = Signal()
    selectionChanged = Signal(bool)
    message = Signal(str)
    externalLinkRequested = Signal(dict)
    toolChanged = Signal(str)
    historyChanged = Signal()
    documentReloaded = Signal()
    contextMenuHook = None  # callable(menu, hit) set by the owner to add items

    MARGIN = 18
    GAP = 14
    MIN_ZOOM, MAX_ZOOM = 0.05, 64.0
    ZOOM_STEPS = (0.08, 0.1, 0.125, 0.167, 0.25, 0.333, 0.5, 0.667, 0.75, 0.9, 1.0, 1.1, 1.25, 1.5,
                  1.75, 2.0, 2.5, 3.0, 4.0, 5.0, 6.4, 8.0, 12.0, 16.0, 24.0, 32.0, 48.0, 64.0)
    MODES = ("continuous", "facing", "cover", "single")

    def __init__(self, pdfdoc, parent=None):
        super().__init__(parent)
        self.pdfdoc = pdfdoc
        self.renderer = PageRenderer(pdfdoc)
        self.cache = PixmapCache()
        self._zoom = 1.0
        self._fit: str | None = "width"
        self._mode = "continuous"
        self._view_rot = 0
        self._color_mode = "normal"
        self._presentation = False
        self._base_sizes: list[tuple[float, float]] = []
        self._sizes: list[tuple[float, float]] = []
        self._rects: list[QRectF] = []
        self._rows: list[list[int]] = []
        self._row_of: list[int] = []
        self._row_top: list[float] = []
        self._row_bottom: list[float] = []
        self._content_w = self._content_h = 0.0
        self._current = 0
        self._spread = 0
        self._mats: dict[int, fitz.Matrix] = {}
        self._texts: OrderedDict[int, PageText] = OrderedDict()
        self._links: OrderedDict[int, list] = OrderedDict()
        self._named_dests = None
        self._sel: dict[int, tuple[int, int]] = {}
        self._sel_rects: dict[int, list] = {}
        self._sel_column: tuple[int, list, str] | None = None
        self._search_hits: dict[int, list] = {}
        self._current_hit = None
        self._history: list[tuple[int, float]] = []
        self._future: list[tuple[int, float]] = []
        self._failed: set = set()
        self._zooming = False
        self.idle = True
        self._last_flip = 0.0
        self._hcenter = True  # centre horizontally until the user scrolls sideways
        self._hprog = False
        self._annots: dict[int, list] = {}
        self._widgets: dict[int, list] = {}
        self.selected_annot: tuple[int, int] | None = None
        self.highlight_fields = True
        self.formClickHook = None  # callable(view, hit, widget) -> bool, installed by the forms feature

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(0)
        self._render_timer.timeout.connect(self._render_next)
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.setInterval(140)
        self._settle_timer.timeout.connect(self._zoom_settled)
        self._autoscroll_timer = QTimer(self)
        self._autoscroll_timer.setInterval(30)
        self._autoscroll_timer.timeout.connect(self._autoscroll_tick)
        self._autoscroll_pos: QPointF | None = None
        self._space_down = False
        self._space_panned = False
        self._pan: tuple | None = None

        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.viewport().setMouseTracking(True)
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.horizontalScrollBar().valueChanged.connect(self._on_scroll)
        self.horizontalScrollBar().actionTriggered.connect(self._user_hscroll)
        self.horizontalScrollBar().sliderPressed.connect(self._user_hscroll)
        pdfdoc.add_listener(self._on_doc_changed)

        from folio.ui.tools import SelectTool  # local import: tools import this module's types
        self._tool = SelectTool(self)
        self._reload_sizes()
        self._relayout()

    # ================================================================ properties
    @property
    def doc(self) -> fitz.Document:
        return self.pdfdoc.doc

    @property
    def page_count(self) -> int:
        return self.pdfdoc.page_count

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def fit_mode(self) -> str | None:
        return self._fit

    @property
    def layout_mode(self) -> str:
        return self._mode

    @property
    def view_rotation(self) -> int:
        return self._view_rot

    @property
    def color_mode(self) -> str:
        return self._color_mode

    @property
    def scale(self) -> float:
        """Logical pixels per PDF point."""
        return self._zoom * self.logicalDpiX() / 72.0

    @property
    def current_page(self) -> int:
        return self._current

    @property
    def tool(self):
        return self._tool

    def _dpr(self) -> float:
        return self.viewport().devicePixelRatioF()

    def page_size(self, pno: int) -> tuple[float, float]:
        return self._sizes[pno]

    def page_sizes(self) -> list[tuple[float, float]]:
        return list(self._base_sizes)

    # ================================================================ layout
    def _reload_sizes(self) -> None:
        self._base_sizes = self.pdfdoc.page_sizes()
        self._apply_view_rotation_sizes()
        self._mats.clear()

    def _apply_view_rotation_sizes(self) -> None:
        if self._view_rot in (90, 270):
            self._sizes = [(h, w) for (w, h) in self._base_sizes]
        else:
            self._sizes = list(self._base_sizes)

    def _compute_rows(self) -> list[list[int]]:
        n = len(self._sizes)
        if self._mode == "facing":
            return [list(range(i, min(i + 2, n))) for i in range(0, n, 2)]
        if self._mode == "cover":
            rows = [[0]] if n else []
            rows += [list(range(i, min(i + 2, n))) for i in range(1, n, 2)]
            return rows
        return [[i] for i in range(n)]

    def _spread_sides(self) -> list[tuple[int | None, int | None]]:
        """(left page, right page) per row in two-page modes (book convention)."""
        sides = []
        for row in self._rows:
            if len(row) == 2:
                sides.append((row[0], row[1]))
                continue
            p = row[0]
            if self._mode == "cover":
                sides.append((None, p) if p % 2 == 0 else (p, None))
            else:
                sides.append((p, None) if p % 2 == 0 else (None, p))
        return sides

    def _relayout(self) -> None:
        s = self.scale
        vw = max(1, self.viewport().width())
        vh = max(1, self.viewport().height())
        M = 0 if self._presentation else self.MARGIN
        G = 0 if self._presentation else self.GAP
        n = len(self._sizes)
        self._rows = self._compute_rows()
        self._row_of = [0] * n
        for ri, row in enumerate(self._rows):
            for p in row:
                self._row_of[p] = ri
        row_top = [0.0] * n
        row_bottom = [0.0] * n

        def row_dims(row):
            ws = [self._sizes[p][0] * s for p in row]
            hs = [self._sizes[p][1] * s for p in row]
            return ws, hs, sum(ws) + G * (len(row) - 1), max(hs)

        if self._mode == "single":
            rects = [QRectF() for _ in range(n)]
            self._spread = max(0, min(self._spread, len(self._rows) - 1))
            if self._rows:
                row = self._rows[self._spread]
                ws, hs, rw, rh = row_dims(row)
                cw = max(vw, rw + 2 * M)
                ch = max(vh, rh + 2 * M)
                x = (cw - rw) / 2
                y = (ch - rh) / 2
                for p, w, h in zip(row, ws, hs):
                    rects[p] = QRectF(x, y, w, h)
                    row_top[p], row_bottom[p] = y, y + rh
                    x += w + G
            else:
                cw, ch = vw, vh
        elif self._mode in ("facing", "cover") and n > 1:
            rects = [QRectF() for _ in range(n)]
            sides = self._spread_sides()
            max_l = max((self._sizes[lp][0] * s for lp, _rp in sides if lp is not None), default=0.0)
            max_r = max((self._sizes[rp][0] * s for _lp, rp in sides if rp is not None), default=0.0)
            total = max_l + G + max_r + 2 * M
            cw = max(vw, total)
            cx = (cw - total) / 2 + M + max_l + G / 2  # the spine
            y = M
            for (lp, rp), row in zip(sides, self._rows):
                rh = max(self._sizes[p][1] * s for p in row)
                if lp is not None:
                    w, h = self._sizes[lp][0] * s, self._sizes[lp][1] * s
                    rects[lp] = QRectF(cx - G / 2 - w, y, w, h)
                if rp is not None:
                    w, h = self._sizes[rp][0] * s, self._sizes[rp][1] * s
                    rects[rp] = QRectF(cx + G / 2, y, w, h)
                for p in row:
                    row_top[p], row_bottom[p] = y, y + rh
                y += rh + G
            ch = max(vh, y - G + M)
        else:
            # Each row has one page in continuous mode. Calculate its dimensions only once.
            scaled_sizes = [(w * s, h * s) for w, h in self._sizes]
            widest = max((w for w, _h in scaled_sizes), default=0.0)
            cw = max(vw, widest + 2 * M)
            y = M
            rects = []
            for p, (w, h) in enumerate(scaled_sizes):
                rects.append(QRectF((cw - w) / 2, y, w, h))
                row_top[p], row_bottom[p] = y, y + h
                y += h + G
            ch = max(vh, y - G + M) if n else vh
        self._rects = rects
        self._row_top = row_top
        self._row_bottom = row_bottom
        self._content_w, self._content_h = cw, ch
        hb, vb = self.horizontalScrollBar(), self.verticalScrollBar()
        hb.blockSignals(True)
        vb.blockSignals(True)
        hb.setRange(0, max(0, int(cw - vw + 0.5)))
        vb.setRange(0, max(0, int(ch - vh + 0.5)))
        hb.setPageStep(vw)
        vb.setPageStep(vh)
        hb.setSingleStep(40)
        vb.setSingleStep(48)
        if self._hcenter:
            # keep the page column centred when a wider page makes the canvas wider than the view
            hb.setValue(hb.maximum() // 2)
        hb.blockSignals(False)
        vb.blockSignals(False)
        self.layoutChanged.emit()

    def _visible_content_rect(self, margin: float = 0) -> QRectF:
        return QRectF(self.horizontalScrollBar().value() - margin, self.verticalScrollBar().value() - margin,
                      self.viewport().width() + 2 * margin, self.viewport().height() + 2 * margin)

    def visible_pages(self, margin: float = 0) -> list[int]:
        if not self._rects:
            return []
        vr = self._visible_content_rect(margin)
        if self._mode == "single":
            if not self._rows:
                return []
            return [p for p in self._rows[self._spread] if self._rects[p].intersects(vr)]
        top, bottom = vr.top(), vr.bottom()
        i = bisect.bisect_left(self._row_bottom, top)
        out = []
        n = len(self._rects)
        while i < n and self._row_top[i] <= bottom:
            if self._rects[i].intersects(vr):
                out.append(i)
            i += 1
        return out

    # ================================================================ coordinates
    def _page_matrix(self, pno: int) -> fitz.Matrix:
        """Unrotated page coords -> displayed page coords (page + view rotation), in points."""
        m = self._mats.get(pno)
        if m is None:
            page = self.doc.load_page(pno)
            m = fitz.Matrix(page.rotation_matrix)
            if self._view_rot:
                w, h = self._base_sizes[pno]
                m = m * rot_matrix(self._view_rot, w, h)
            self._mats[pno] = m
        return m

    def page_rect_to_view(self, pno: int, rect) -> QRectF:
        rr = fitz.Rect(rect) * self._page_matrix(pno)
        s = self.scale
        r = self._rects[pno]
        hs, vs = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
        return QRectF(r.x() - hs + rr.x0 * s, r.y() - vs + rr.y0 * s, rr.width * s, rr.height * s)

    def page_point_to_view(self, pno: int, pt) -> QPointF:
        p = fitz.Point(pt) * self._page_matrix(pno)
        s = self.scale
        r = self._rects[pno]
        return QPointF(r.x() - self.horizontalScrollBar().value() + p.x * s,
                       r.y() - self.verticalScrollBar().value() + p.y * s)

    def view_to_page(self, pno: int, vpos: QPointF) -> fitz.Point:
        r = self._rects[pno]
        s = self.scale
        dx = (vpos.x() + self.horizontalScrollBar().value() - r.x()) / s
        dy = (vpos.y() + self.verticalScrollBar().value() - r.y()) / s
        return fitz.Point(dx, dy) * ~self._page_matrix(pno)

    def view_rect_to_page(self, pno: int, rect: QRectF) -> fitz.Rect:
        a = self.view_to_page(pno, rect.topLeft())
        b = self.view_to_page(pno, rect.bottomRight())
        return fitz.Rect(a, b).normalize()

    def page_view_rect(self, pno: int) -> QRectF:
        return self._rects[pno].translated(-self.horizontalScrollBar().value(), -self.verticalScrollBar().value())

    def hit_at(self, vpos: QPointF, clamp: bool = False) -> Hit | None:
        if not self._rects:
            return None
        cx = vpos.x() + self.horizontalScrollBar().value()
        cy = vpos.y() + self.verticalScrollBar().value()
        cand = self.visible_pages(margin=200)
        for p in cand:
            if self._rects[p].contains(QPointF(cx, cy)):
                return Hit(p, self.view_to_page(p, vpos), vpos, True)
        if clamp and cand:
            def dist(p):
                r = self._rects[p]
                dx = max(r.left() - cx, 0, cx - r.right())
                dy = max(r.top() - cy, 0, cy - r.bottom())
                return dx * dx + dy * dy
            p = min(cand, key=dist)
            return Hit(p, self.view_to_page(p, vpos), vpos, False)
        return None

    # ================================================================ zoom
    def _locate(self, vpos: QPointF):
        """(page, x, y) in displayed page points for a viewport position."""
        if not self._rects:
            return None
        cx = vpos.x() + self.horizontalScrollBar().value()
        cy = vpos.y() + self.verticalScrollBar().value()
        cand = self.visible_pages(margin=50) or [self._current]
        best = None
        for p in cand:
            r = self._rects[p]
            if r.isNull():
                continue
            d = 0.0 if r.contains(QPointF(cx, cy)) else min(abs(cy - r.top()), abs(cy - r.bottom())) + \
                min(abs(cx - r.left()), abs(cx - r.right())) * 0.1
            if best is None or d < best[0]:
                best = (d, p)
        if best is None:
            return None
        p = best[1]
        r = self._rects[p]
        s = self.scale
        return p, (cx - r.x()) / s, (cy - r.y()) / s

    def _restore(self, loc, vpos: QPointF, horizontal: bool = True) -> None:
        if not loc or loc[0] >= len(self._rects):
            return
        p, x, y = loc
        if self._mode == "single" and self._rows and self._row_of[p] != self._spread:
            return
        r = self._rects[p]
        s = self.scale
        if horizontal and not self._hcenter:
            self.horizontalScrollBar().setValue(int(r.x() + x * s - vpos.x()))
        self.verticalScrollBar().setValue(int(r.y() + y * s - vpos.y()))

    def _fit_zoom(self, fit: str) -> float:
        if not self._base_sizes:
            return 1.0
        k = self.logicalDpiX() / 72.0
        M = 0 if self._presentation else self.MARGIN
        G = 0 if self._presentation else self.GAP
        vw = max(50, self.viewport().width() - 2 * M)
        vh = max(50, self.viewport().height() - 2 * M)
        rows = self._rows or self._compute_rows()
        row = rows[min(self._row_of[self._current] if self._row_of else 0, len(rows) - 1)] if rows else [0]
        if self._mode in ("facing", "cover") and len(self._sizes) > 1:
            # fit the whole two-column layout: widest left page + widest right page
            self._rows = rows
            sides = self._spread_sides()
            sum_w = (max((self._sizes[lp][0] for lp, _ in sides if lp is not None), default=0.0)
                     + max((self._sizes[rp][0] for _, rp in sides if rp is not None), default=0.0))
            gaps = G
        else:
            sum_w = sum(self._sizes[p][0] for p in row)
            gaps = G * (len(row) - 1)
        rh = max(self._sizes[p][1] for p in row)
        zw = max(10, vw - gaps) / (sum_w * k)
        if fit == "width":
            return max(self.MIN_ZOOM, min(self.MAX_ZOOM, zw))
        zh = vh / (rh * k)
        return max(self.MIN_ZOOM, min(self.MAX_ZOOM, min(zw, zh)))

    def set_zoom(self, z: float, anchor: QPointF | None = None, fit: str | None = None,
                 smooth: bool = False) -> None:
        z = max(self.MIN_ZOOM, min(self.MAX_ZOOM, z))
        if anchor is None:
            anchor = QPointF(self.viewport().width() / 2, self.viewport().height() / 2)
        loc = self._locate(anchor)
        self._zoom = z
        self._fit = fit
        # fit modes keep the page column centred; free zoom keeps the anchor point under the cursor
        self._hcenter = bool(fit)
        self._relayout()
        self._restore(loc, anchor)
        if not fit and self.horizontalScrollBar().maximum() == 0:
            self._hcenter = True
        self.zoomChanged.emit(z)
        self._after_zoom(smooth)

    def _after_zoom(self, smooth: bool) -> None:
        if smooth:
            self._zooming = True
            self._settle_timer.start()
        else:
            self._zooming = False
            self._schedule()
        self.viewport().update()

    def set_fit(self, fit: str) -> None:
        anchor = QPointF(self.viewport().width() / 2, 0)
        if fit == "page" and self._rects:
            # keep the current page in view
            self.set_zoom(self._fit_zoom(fit), anchor, fit)
            self.goto_page(self._current, record=False)
        else:
            self.set_zoom(self._fit_zoom(fit), anchor, fit)

    def zoom_in(self, anchor: QPointF | None = None) -> None:
        nxt = next((zz for zz in self.ZOOM_STEPS if zz > self._zoom * 1.01), self.MAX_ZOOM)
        self.set_zoom(nxt, anchor)

    def zoom_out(self, anchor: QPointF | None = None) -> None:
        prv = next((zz for zz in reversed(self.ZOOM_STEPS) if zz < self._zoom / 1.01), self.MIN_ZOOM)
        self.set_zoom(prv, anchor)

    def zoom_to_view_rect(self, rect: QRectF) -> None:
        if rect.width() < 4 or rect.height() < 4:
            return
        hit = self.hit_at(rect.center(), clamp=True)
        if not hit:
            return
        factor = min(self.viewport().width() / rect.width(), self.viewport().height() / rect.height())
        self.set_zoom(self._zoom * factor, rect.center())
        # centre the rectangle
        c = self.page_point_to_view(hit.pno, hit.pt)
        self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() + c.x() - self.viewport().width() / 2))
        self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() + c.y() - self.viewport().height() / 2))

    def _zoom_settled(self) -> None:
        self._zooming = False
        self._schedule()
        self.viewport().update()

    # ================================================================ modes
    def set_layout_mode(self, mode: str) -> None:
        if mode not in self.MODES or mode == self._mode:
            return
        cur = self._current
        self._mode = mode
        if mode == "single":
            self._spread = 0
        self._relayout()
        if self._rows:
            self._spread = self._row_of[min(cur, len(self._row_of) - 1)] if self._row_of else 0
        if self._fit:
            self._zoom = self._fit_zoom(self._fit)
            self.zoomChanged.emit(self._zoom)
        self._relayout()
        self.goto_page(cur, record=False)
        self._schedule()
        self.viewport().update()

    def rotate_view(self, delta: int) -> None:
        cur = self._current
        self._view_rot = (self._view_rot + delta) % 360
        self._apply_view_rotation_sizes()
        self._mats.clear()
        self.cache.clear()
        self._invalidate_overlays()
        if self._fit:
            self._zoom = self._fit_zoom(self._fit)
            self.zoomChanged.emit(self._zoom)
        self._relayout()
        self.goto_page(cur, record=False)
        self._schedule()

    def set_color_mode(self, mode: str) -> None:
        if mode == self._color_mode:
            return
        self._color_mode = mode
        self.cache.clear()
        self._schedule()
        self.viewport().update()

    def set_presentation(self, on: bool) -> None:
        self._presentation = on
        cur = self._current
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff if on else Qt.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff if on else Qt.ScrollBarAsNeeded)
        self._relayout()
        self.goto_page(cur, record=False)

    def set_show_annotations(self, show: bool) -> None:
        self.renderer.show_annots = show
        self.renderer.invalidate()
        self.cache.clear()
        self._schedule()

    # ================================================================ navigation
    def _probe_current(self) -> int:
        n = len(self._rects)
        if not n:
            return 0
        if self._mode == "single":
            return self._rows[self._spread][0] if self._rows else 0
        vb = self.verticalScrollBar()
        if vb.value() >= vb.maximum() - 1 and vb.maximum() > 0:
            vis = self.visible_pages()
            if vis:
                last_row = self._rows[self._row_of[vis[-1]]]
                return last_row[0]
        y = vb.value() + self.viewport().height() * 0.3
        i = bisect.bisect_left(self._row_bottom, y)
        return max(0, min(i, n - 1))

    def _user_hscroll(self, *_):
        self._hcenter = False

    def pan_by_user(self, dx: float, dy: float) -> None:
        if dx:
            self._hcenter = False
        self.pan_by(dx, dy)

    def _on_scroll(self, *_):
        cur = self._probe_current()
        if cur != self._current:
            self._current = cur
            self.currentPageChanged.emit(cur)
        self._schedule()
        self.viewport().update()

    def _position(self) -> tuple[int, float]:
        p = self._current
        if not self._rects or p >= len(self._rects):
            return p, 0.0
        return p, (self.verticalScrollBar().value() - self._rects[p].y()) / self.scale

    def _push_history(self) -> None:
        pos = self._position()
        if not self._history or self._history[-1] != pos:
            self._history.append(pos)
            del self._history[:-100]
        self._future.clear()
        self.historyChanged.emit()

    def can_go_back(self) -> bool:
        return bool(self._history)

    def can_go_forward(self) -> bool:
        return bool(self._future)

    def go_back(self) -> None:
        if self._history:
            self._future.append(self._position())
            p, y = self._history.pop()
            self._goto_offset(p, y)
            self.historyChanged.emit()

    def go_forward(self) -> None:
        if self._future:
            self._history.append(self._position())
            p, y = self._future.pop()
            self._goto_offset(p, y)
            self.historyChanged.emit()

    def _goto_offset(self, pno: int, y_pts: float) -> None:
        pno = max(0, min(pno, self.page_count - 1))
        if self._mode == "single":
            self._spread = self._row_of[pno]
            self._relayout()
        r = self._rects[pno]
        self.verticalScrollBar().setValue(int(r.y() + y_pts * self.scale))
        self._current = pno
        self.currentPageChanged.emit(pno)
        self.viewport().update()

    def goto_page(self, pno: int, record: bool = True) -> None:
        if not self._rects:
            return
        pno = max(0, min(pno, self.page_count - 1))
        if record:
            self._push_history()
        if self._mode == "single":
            self._spread = self._row_of[pno]
            self._relayout()
            self.verticalScrollBar().setValue(0)
        else:
            r = self._rects[pno]
            self.verticalScrollBar().setValue(int(r.y() - (0 if self._presentation else self.MARGIN / 2)))
            if self.horizontalScrollBar().maximum() > 0:
                self.horizontalScrollBar().setValue(int(r.center().x() - self.viewport().width() / 2))
        if self._current != pno:
            self._current = pno
            self.currentPageChanged.emit(pno)
        self._schedule()
        self.viewport().update()

    def goto_dest(self, pno: int, point=None, record: bool = True) -> None:
        """Go to a page and (optionally) a point given in unrotated page coordinates."""
        self.goto_page(pno, record)
        if point is None or self._mode == "single":
            return
        try:
            pt = fitz.Point(point)
        except Exception:
            return
        if pt.x == 0 and pt.y == 0:
            return
        v = self.page_point_to_view(pno, pt)
        self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() + v.y() - 24))

    def next_page(self) -> None:
        if not self._rows:
            return
        ri = self._row_of[self._current]
        if ri + 1 < len(self._rows):
            self.goto_page(self._rows[ri + 1][0], record=False)

    def prev_page(self) -> None:
        if not self._rows:
            return
        ri = self._row_of[self._current]
        if self._mode != "single" and self._rects:
            # if we're scrolled into the current page, first go to its top
            r = self._rects[self._current]
            if self.verticalScrollBar().value() > r.y() + 2:
                self.goto_page(self._current, record=False)
                return
        if ri > 0:
            self.goto_page(self._rows[ri - 1][0], record=False)

    def scroll_to_view_rect(self, pno: int, page_rect, center: bool = True) -> None:
        """Make a rect (page coords) visible."""
        if self._mode == "single" and self._row_of[pno] != self._spread:
            self.goto_page(pno, record=False)
        vr = self.page_rect_to_view(pno, page_rect)
        vw, vh = self.viewport().width(), self.viewport().height()
        hb, vb = self.horizontalScrollBar(), self.verticalScrollBar()
        if center or vr.top() < 0 or vr.bottom() > vh:
            vb.setValue(int(vb.value() + vr.center().y() - vh / 2))
        if vr.left() < 0 or vr.right() > vw:
            hb.setValue(int(hb.value() + vr.center().x() - vw / 2))

    # ================================================================ text, links
    def page_text(self, pno: int) -> PageText:
        t = self._texts.get(pno)
        if t is None:
            t = PageText(self.doc.load_page(pno))
            self._texts[pno] = t
            while len(self._texts) > 48:
                self._texts.popitem(last=False)
        else:
            self._texts.move_to_end(pno)
        return t

    def links(self, pno: int) -> list:
        lk = self._links.get(pno)
        if lk is None:
            try:
                lk = self.doc.load_page(pno).get_links()
            except Exception:
                lk = []
            self._links[pno] = lk
            while len(self._links) > 48:
                self._links.popitem(last=False)
        return lk

    def link_at(self, hit: Hit | None):
        if hit is None or not hit.inside:
            return None
        for lk in self.links(hit.pno):
            r = lk.get("from")
            if r is not None and fitz.Rect(r).contains(hit.pt):
                return lk
        return None

    def annots_on_page(self, pno: int) -> list:
        """[(xref, type, rect)] of comment-type annotations (no links/widgets/popups)."""
        lst = self._annots.get(pno)
        if lst is None:
            lst = []
            try:
                for a in self.doc.load_page(pno).annots():
                    if a.type[0] not in (fitz.PDF_ANNOT_LINK, fitz.PDF_ANNOT_WIDGET, fitz.PDF_ANNOT_POPUP):
                        lst.append((a.xref, a.type[0], fitz.Rect(a.rect)))
            except Exception:
                pass
            self._annots[pno] = lst
        return lst

    def widgets_on_page(self, pno: int) -> list:
        """[(xref, field_type, rect, name)] form fields."""
        lst = self._widgets.get(pno)
        if lst is None:
            try:
                from folio.core.forms import page_widgets
                lst = page_widgets(self.doc.load_page(pno)) if self.doc.is_pdf else []
            except Exception:
                lst = []
            self._widgets[pno] = lst
        return lst

    def widget_at(self, hit: Hit | None):
        if hit is None or not hit.inside:
            return None
        for w in self.widgets_on_page(hit.pno):
            if w[2].contains(hit.pt):
                return w
        return None

    def set_selected_annot(self, sel: tuple[int, int] | None) -> None:
        self.selected_annot = sel
        self.viewport().update()
        self.selectionChanged.emit(self.has_selection())

    @staticmethod
    def describe_link(lk: dict) -> str:
        kind = lk.get("kind")
        if kind == fitz.LINK_GOTO:
            return f"Go to page {lk.get('page', 0) + 1}"
        if kind == fitz.LINK_URI:
            return lk.get("uri", "")
        if kind == fitz.LINK_NAMED:
            return lk.get("name") or lk.get("nameddest") or "Named destination"
        if kind in (fitz.LINK_GOTOR, fitz.LINK_LAUNCH):
            return lk.get("file", "") or "External file"
        return "Link"

    def follow_link(self, lk: dict) -> None:
        kind = lk.get("kind")
        if kind == fitz.LINK_GOTO and lk.get("page", -1) >= 0:
            self.goto_dest(lk["page"], lk.get("to"))
        elif kind == fitz.LINK_NAMED:
            name = (lk.get("name") or lk.get("nameddest") or "").strip()
            actions = {"NextPage": self.next_page, "PrevPage": self.prev_page,
                       "FirstPage": lambda: self.goto_page(0),
                       "LastPage": lambda: self.goto_page(self.page_count - 1),
                       "GoBack": self.go_back, "GoForward": self.go_forward}
            if name in actions:
                actions[name]()
                return
            try:
                if self._named_dests is None:
                    self._named_dests = self.doc.resolve_names()
                dest = self._named_dests.get(name)
                if dest and dest.get("page", -1) >= 0:
                    self.goto_dest(dest["page"], dest.get("to"))
                    return
            except Exception:
                pass
            if lk.get("page", -1) >= 0:
                self.goto_dest(lk["page"], lk.get("to"))
        else:
            self.externalLinkRequested.emit(lk)

    # ================================================================ selection
    def set_text_selection(self, ranges: dict[int, tuple[int, int]]) -> None:
        self._sel = {p: (min(a, b), max(a, b)) for p, (a, b) in ranges.items() if a != b}
        self._sel_rects = {p: self.page_text(p).rects_for_range(a, b) for p, (a, b) in self._sel.items()}
        self._sel_column = None
        self.viewport().update()
        self.selectionChanged.emit(self.has_selection())

    def set_column_selection(self, pno: int, rect: fitz.Rect) -> None:
        rects, text = self.page_text(pno).rect_selection(rect)
        self._sel, self._sel_rects = {}, {}
        self._sel_column = (pno, rects, text) if rects else None
        self.viewport().update()
        self.selectionChanged.emit(self.has_selection())

    def clear_selection(self) -> None:
        if self._sel or self._sel_column:
            self._sel, self._sel_rects, self._sel_column = {}, {}, None
            self.viewport().update()
            self.selectionChanged.emit(False)

    def has_selection(self) -> bool:
        return bool(self._sel) or bool(self._sel_column)

    def selection_ranges(self) -> dict[int, tuple[int, int]]:
        return dict(self._sel)

    def selection_rects(self) -> dict[int, list]:
        if self._sel_column:
            return {self._sel_column[0]: list(self._sel_column[1])}
        return {p: list(r) for p, r in self._sel_rects.items()}

    def selected_text(self) -> str:
        if self._sel_column:
            return self._sel_column[2]
        parts = [self.page_text(p).text_for_range(a, b) for p, (a, b) in sorted(self._sel.items())]
        return "\n".join(t for t in parts if t)

    def copy_selection(self) -> bool:
        text = self.selected_text()
        if text:
            QGuiApplication.clipboard().setText(text)
            self.message.emit(f"Copied {len(text)} characters")
            return True
        return False

    def select_all(self) -> None:
        pages = range(self.page_count) if self.page_count <= 300 else self.visible_pages() or [self._current]
        ranges = {}
        for p in pages:
            a, b = self.page_text(p).all_range()
            if b > a:
                ranges[p] = (a, b)
        self.set_text_selection(ranges)

    def _invalidate_overlays(self) -> None:
        if self._sel:
            self._sel_rects = {p: self.page_text(p).rects_for_range(a, b) for p, (a, b) in self._sel.items()}

    # ================================================================ search hits
    def set_search_hits(self, hits_by_page: dict[int, list]) -> None:
        self._search_hits = hits_by_page
        self.viewport().update()

    def add_search_hits(self, pno: int, rects: list) -> None:
        self._search_hits.setdefault(pno, []).extend(rects)
        if pno in self.visible_pages(margin=10):
            self.viewport().update()

    def set_current_hit(self, pno: int | None, rects: list | None) -> None:
        self._current_hit = (pno, rects) if pno is not None else None
        if pno is not None and rects:
            r = fitz.Rect(rects[0])
            for x in rects[1:]:
                r |= x
            self.scroll_to_view_rect(pno, r, center=False)
            vr = self.page_rect_to_view(pno, r)
            if not self.viewport().rect().contains(vr.toRect()):
                self.scroll_to_view_rect(pno, r, center=True)
            if self._current != pno:
                self._current = pno
                self.currentPageChanged.emit(pno)
        self.viewport().update()

    def clear_search(self) -> None:
        self._search_hits = {}
        self._current_hit = None
        self.viewport().update()

    # ================================================================ tools
    def set_tool(self, tool) -> None:
        if self._tool is not None:
            self._tool.deactivate()
        self._tool = tool
        tool.activate()
        self.viewport().unsetCursor()
        self.toolChanged.emit(tool.name)
        self.viewport().update()

    def pan_by(self, dx: float, dy: float) -> None:
        self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() - dx))
        self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() - dy))

    def render_region(self, pno: int, page_rect: fitz.Rect, dpi: float = 200) -> "QImage":
        page = self.doc.load_page(pno)
        pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), clip=page_rect, alpha=False)
        from folio.ui.render import pixmap_to_qimage
        return pixmap_to_qimage(pix)

    # ================================================================ rendering
    def _skey(self) -> int:
        return round(self.scale * self._dpr() * 1000)

    def _render_matrix(self, pno: int) -> fitz.Matrix:
        s = self.scale * self._dpr()
        w, h = self._base_sizes[pno]
        return rot_matrix(self._view_rot, w, h) * fitz.Matrix(s, s)

    def _tiled(self, pno: int) -> bool:
        r = self._rects[pno]
        d = self._dpr()
        return r.width() * d * r.height() * d > FULL_PAGE_LIMIT

    def _tile_keys(self, pno: int, vr: QRectF, sk: int) -> list[tuple]:
        r = self._rects[pno]
        inter = r.intersected(vr)
        if inter.isEmpty():
            return []
        d = self._dpr()
        x0 = int((inter.left() - r.left()) * d) // TILE
        x1 = int((inter.right() - r.left()) * d) // TILE
        y0 = int((inter.top() - r.top()) * d) // TILE
        y1 = int((inter.bottom() - r.top()) * d) // TILE
        return [(pno, sk, (tx, ty)) for ty in range(y0, y1 + 1) for tx in range(x0, x1 + 1)]

    def _collect_jobs(self) -> list[tuple]:
        vis = self.visible_pages()
        if not vis:
            return []
        vr = self._visible_content_rect()
        cy = vr.center().y()
        vis.sort(key=lambda p: abs(self._rects[p].center().y() - cy))
        sk = self._skey()
        jobs = []
        for p in vis:
            if self._tiled(p):
                jobs.extend(k for k in self._tile_keys(p, vr, sk) if k not in self.cache and k not in self._failed)
            else:
                k = (p, sk, None)
                if k not in self.cache and k not in self._failed:
                    jobs.append(k)
        return jobs

    def _prefetch_jobs(self) -> list[tuple]:
        vis = self.visible_pages()
        if not vis or self._mode == "single":
            return []
        sk = self._skey()
        out = []
        n = self.page_count
        for p in (vis[-1] + 1, vis[-1] + 2, vis[0] - 1):
            if 0 <= p < n and not self._tiled(p):
                k = (p, sk, None)
                if k not in self.cache and k not in self._failed:
                    out.append(k)
        return out

    def _schedule(self) -> None:
        if not self._render_timer.isActive() and not self._zooming:
            self._render_timer.start()

    def _render_key(self, key) -> QPixmap:
        pno, _sk, tile = key
        M = self._render_matrix(pno)
        if tile is None:
            img = self.renderer.render(pno, M, None, self._color_mode)
        else:
            tx, ty = tile
            r = self._rects[pno]
            d = self._dpr()
            wdev, hdev = round(r.width() * d), round(r.height() * d)
            tr = fitz.Rect(tx * TILE, ty * TILE, min((tx + 1) * TILE, wdev), min((ty + 1) * TILE, hdev))
            img = self.renderer.render(pno, M, tr * ~M, self._color_mode)
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(self._dpr())
        return pm

    def _render_next(self) -> None:
        if self._zooming or not self.isVisible():
            return
        jobs = self._collect_jobs()
        prefetch = False
        if not jobs:
            jobs = self._prefetch_jobs()
            prefetch = True
        if not jobs:
            self.idle = True
            return
        self.idle = False
        key = jobs[0]
        try:
            pm = self._render_key(key)
        except Exception as e:  # damaged page: don't retry forever
            self._failed.add(key)
            self.message.emit(f"Could not render page {key[0] + 1}: {e}")
        else:
            self.cache.put(key, pm)
            if not prefetch:
                self.viewport().update()
        self._render_timer.start()

    # ================================================================ painting
    def paintEvent(self, ev) -> None:
        p = QPainter(self.viewport())
        c = theme.colors()
        canvas = QColor("#000000") if self._presentation else QColor(c["canvas"])
        p.fillRect(ev.rect(), canvas)
        hs, vs = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
        d = self._dpr()
        sk = self._skey()
        vr = self._visible_content_rect()
        page_bg = {"normal": QColor("#ffffff"), "dark": QColor("#1e1f22"), "sepia": QColor("#f5ecd9")}[self._color_mode]
        shadow = QColor(c["page_shadow"])
        need_render = False
        for pno in self.visible_pages():
            r = self._rects[pno]
            x = round((r.x() - hs) * d) / d
            y = round((r.y() - vs) * d) / d
            pr = QRectF(x, y, r.width(), r.height())
            if not self._presentation:
                p.fillRect(pr.adjusted(-1, -1, 1, 1), shadow)
                p.fillRect(pr.adjusted(1, 2, 2, 3), shadow)
            p.fillRect(pr, page_bg)
            full = self.cache.get((pno, sk, None))
            if full is not None:
                p.drawPixmap(QPointF(x, y), full)
            else:
                need_render = True
                fb = self.cache.best_for_page(pno)
                if fb is not None:
                    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
                    p.drawPixmap(pr, fb, QRectF(fb.rect()))
                    p.setRenderHint(QPainter.SmoothPixmapTransform, False)
                if self._tiled(pno):
                    for key in self._tile_keys(pno, vr, sk):
                        tpm = self.cache.get(key)
                        if tpm is not None:
                            tx, ty = key[2]
                            p.drawPixmap(QPointF(x + tx * TILE / d, y + ty * TILE / d), tpm)
            self._paint_overlays(p, pno)
        self._tool.paint(p)
        p.end()
        if need_render:
            self._schedule()

    def _paint_overlays(self, p: QPainter, pno: int) -> None:
        if self.highlight_fields and self.doc.is_pdf and self.doc.is_form_pdf:
            ws = self.widgets_on_page(pno)
            if ws:
                p.save()
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(110, 140, 255, 45))
                for _x, _t, rect, _n in ws:
                    p.drawRect(self.page_rect_to_view(pno, rect))
                p.restore()
        normal = self._color_mode == "normal"
        hits = self._search_hits.get(pno)
        sel = self._sel_rects.get(pno)
        col = self._sel_column[1] if self._sel_column and self._sel_column[0] == pno else None
        cur = self._current_hit[1] if self._current_hit and self._current_hit[0] == pno else None
        if not (hits or sel or col or cur):
            return
        c = theme.colors()
        p.save()
        if normal:
            p.setCompositionMode(QPainter.CompositionMode_Multiply)
        p.setPen(Qt.NoPen)
        if hits:
            p.setBrush(QColor(c["search"]) if normal else QColor(255, 216, 77, 110))
            for r in hits:
                p.drawRect(self.page_rect_to_view(pno, r))
        if cur:
            p.setBrush(QColor(c["search_current"]) if normal else QColor(255, 154, 31, 140))
            for r in cur:
                p.drawRect(self.page_rect_to_view(pno, r).adjusted(-1, -1, 1, 1))
        selection_color = QColor("#a9c7ff") if normal else QColor(77, 125, 255, 110)
        for rects in (sel, col):
            if rects:
                p.setBrush(selection_color)
                for r in rects:
                    p.drawRect(self.page_rect_to_view(pno, r))
        p.restore()

    # ================================================================ events
    def _viewport_resized(self, old_w: int, new_w: int) -> None:
        """Relayout after the *viewport* changed size (its geometry is final at this point)."""
        loc = self._locate(QPointF(max(old_w, 1) / 2, 0)) if self._rects and old_w > 0 else None
        if self._fit:
            new_zoom = self._fit_zoom(self._fit)
            if abs(new_zoom - self._zoom) > 1e-4:
                self._zoom = new_zoom
                self.zoomChanged.emit(new_zoom)
        self._relayout()
        if loc is not None:
            self._restore(loc, QPointF(new_w / 2, 0))
        self._schedule()

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self._schedule()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        self.viewport().update()

    def wheelEvent(self, ev) -> None:
        mods = ev.modifiers()
        dy = ev.angleDelta().y()
        if mods & Qt.ControlModifier:
            if dy:
                self.set_zoom(self._zoom * (2 ** (dy / 120 / 4)), ev.position(), smooth=True)
            ev.accept()
            return
        if self._mode == "single" and dy:
            vb = self.verticalScrollBar()
            now = time.monotonic()
            if now - self._last_flip > 0.25:
                if dy < 0 and vb.value() >= vb.maximum():
                    self._last_flip = now
                    self.next_page()
                    ev.accept()
                    return
                if dy > 0 and vb.value() <= vb.minimum():
                    self._last_flip = now
                    self.prev_page()
                    self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
                    ev.accept()
                    return
        super().wheelEvent(ev)

    def viewportEvent(self, ev) -> bool:
        if ev.type() == QEvent.Resize:
            res = super().viewportEvent(ev)
            self._viewport_resized(ev.oldSize().width(), ev.size().width())
            return res
        if ev.type() == QEvent.NativeGesture:
            try:
                if ev.gestureType() == Qt.ZoomNativeGesture:
                    self.set_zoom(self._zoom * (1.0 + ev.value()), ev.position(), smooth=True)
                    return True
            except Exception:
                pass
        return super().viewportEvent(ev)

    def mousePressEvent(self, ev) -> None:
        self.setFocus()
        btn = ev.button()
        if btn == Qt.BackButton:
            self.go_back()
            return
        if btn == Qt.ForwardButton:
            self.go_forward()
            return
        if btn == Qt.MiddleButton or (btn == Qt.LeftButton and self._space_down):
            self._hcenter = False
            self._pan = (ev.position(), self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self._space_panned = True
            self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        if btn == Qt.LeftButton:
            hit = self.hit_at(ev.position(), clamp=True)
            if self.formClickHook is not None and self._tool.name in ("select", "hand"):
                w = self.widget_at(hit)
                if w is not None and self.formClickHook(self, hit, w):
                    return
            if self._tool.press(ev, hit):
                return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        if self._pan:
            start, h0, v0 = self._pan
            delta = ev.position() - start
            self.horizontalScrollBar().setValue(int(h0 - delta.x()))
            self.verticalScrollBar().setValue(int(v0 - delta.y()))
            return
        if ev.buttons() & Qt.LeftButton:
            hit = self.hit_at(ev.position(), clamp=True)
            self._tool.move(ev, hit)
            self._update_autoscroll(ev.position())
            return
        hit = self.hit_at(ev.position())
        if self._space_down:
            self.viewport().setCursor(Qt.OpenHandCursor)
            return
        if self.formClickHook is not None and self._tool.name in ("select", "hand"):
            w = self.widget_at(hit)
            if w is not None:
                self.viewport().setCursor(Qt.IBeamCursor if w[1] == fitz.PDF_WIDGET_TYPE_TEXT
                                          else Qt.PointingHandCursor)
                return
        cursor = self._tool.cursor(hit)
        if cursor is None:
            self.viewport().unsetCursor()
        else:
            self.viewport().setCursor(cursor)

    def mouseReleaseEvent(self, ev) -> None:
        self._autoscroll_timer.stop()
        self._autoscroll_pos = None
        if self._pan:
            self._pan = None
            self.viewport().setCursor(Qt.OpenHandCursor if self._space_down else Qt.ArrowCursor)
            return
        if ev.button() == Qt.LeftButton:
            hit = self.hit_at(ev.position(), clamp=True)
            self._tool.release(ev, hit)

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() == Qt.LeftButton:
            hit = self.hit_at(ev.position(), clamp=False)
            if self._tool.double_click(ev, hit):
                return
        super().mouseDoubleClickEvent(ev)

    def _update_autoscroll(self, pos: QPointF) -> None:
        h = self.viewport().height()
        w = self.viewport().width()
        if pos.y() < 8 or pos.y() > h - 8 or pos.x() < 4 or pos.x() > w - 4:
            self._autoscroll_pos = pos
            if not self._autoscroll_timer.isActive():
                self._autoscroll_timer.start()
        else:
            self._autoscroll_pos = None
            self._autoscroll_timer.stop()

    def _autoscroll_tick(self) -> None:
        pos = self._autoscroll_pos
        if pos is None:
            self._autoscroll_timer.stop()
            return
        h, w = self.viewport().height(), self.viewport().width()
        dy = (pos.y() - (h - 8)) if pos.y() > h - 8 else (pos.y() - 8 if pos.y() < 8 else 0)
        dx = (pos.x() - (w - 4)) if pos.x() > w - 4 else (pos.x() - 4 if pos.x() < 4 else 0)
        self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() + dy * 0.6))
        self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() + dx * 0.6))
        hit = self.hit_at(pos, clamp=True)
        self._tool.move(None, hit)

    def keyPressEvent(self, ev) -> None:
        if self._tool.key_press(ev):
            return
        key, mods = ev.key(), ev.modifiers()
        vb, hb = self.verticalScrollBar(), self.horizontalScrollBar()
        if key == Qt.Key_Space and not ev.isAutoRepeat() and not mods & Qt.ControlModifier:
            self._space_down = True
            self._space_panned = False
            self.viewport().setCursor(Qt.OpenHandCursor)
            return
        if key == Qt.Key_Space:
            return
        if ev.matches(QKeySequence.StandardKey.Copy):
            self.copy_selection()
            return
        if key == Qt.Key_Escape:
            self.clear_selection()
            return
        if key in (Qt.Key_Down, Qt.Key_J):
            vb.setValue(vb.value() + vb.singleStep())
        elif key in (Qt.Key_Up, Qt.Key_K):
            vb.setValue(vb.value() - vb.singleStep())
        elif key == Qt.Key_Right:
            if hb.maximum() > 0 and hb.value() < hb.maximum() and self._mode != "single":
                hb.setValue(hb.value() + hb.singleStep())
            else:
                self.next_page()
        elif key == Qt.Key_Left:
            if hb.maximum() > 0 and hb.value() > 0 and self._mode != "single":
                hb.setValue(hb.value() - hb.singleStep())
            else:
                self.prev_page()
        elif key == Qt.Key_PageDown:
            if self._mode == "single" and vb.value() >= vb.maximum():
                self.next_page()
            else:
                vb.setValue(vb.value() + vb.pageStep() - 40)
        elif key == Qt.Key_PageUp:
            if self._mode == "single" and vb.value() <= 0:
                self.prev_page()
            else:
                vb.setValue(vb.value() - vb.pageStep() + 40)
        elif key == Qt.Key_Home:
            self.goto_page(0)
        elif key == Qt.Key_End:
            self.goto_page(self.page_count - 1)
        elif key in (Qt.Key_Plus, Qt.Key_Equal) and not mods & Qt.ControlModifier:
            self.zoom_in()
        elif key == Qt.Key_Minus and not mods & Qt.ControlModifier:
            self.zoom_out()
        else:
            super().keyPressEvent(ev)

    def keyReleaseEvent(self, ev) -> None:
        if ev.key() == Qt.Key_Space and not ev.isAutoRepeat():
            self._space_down = False
            self.viewport().unsetCursor()
            if not self._space_panned:
                vb = self.verticalScrollBar()
                step = vb.pageStep() - 40
                if ev.modifiers() & Qt.ShiftModifier:
                    vb.setValue(vb.value() - step)
                elif self._mode == "single" and vb.value() >= vb.maximum():
                    self.next_page()
                else:
                    vb.setValue(vb.value() + step)
            return
        super().keyReleaseEvent(ev)

    def focusOutEvent(self, ev) -> None:
        self._space_down = False
        super().focusOutEvent(ev)

    def contextMenuEvent(self, ev) -> None:
        hit = self.hit_at(QPointF(ev.pos()))
        menu = QMenu(self)
        from folio.ui import icons
        if self.has_selection():
            menu.addAction(icons.icon("content-copy"), "Copy", self.copy_selection)
        lk = self.link_at(hit)
        if lk and lk.get("kind") == fitz.LINK_URI:
            menu.addAction(icons.icon("link-variant"), "Copy link address",
                           lambda: QGuiApplication.clipboard().setText(lk.get("uri", "")))
        if self.contextMenuHook:
            self.contextMenuHook(menu, hit)
        if not menu.isEmpty():
            menu.addSeparator()
        menu.addAction(icons.icon("select-all"), "Select all text", self.select_all)
        menu.addSeparator()
        menu.addAction(icons.icon("magnify-plus-outline"), "Zoom in", lambda: self.zoom_in(QPointF(ev.pos())))
        menu.addAction(icons.icon("magnify-minus-outline"), "Zoom out", lambda: self.zoom_out(QPointF(ev.pos())))
        menu.addAction(icons.icon("arrow-expand-horizontal"), "Fit width", lambda: self.set_fit("width"))
        menu.addAction(icons.icon("fit-to-page-outline"), "Fit page", lambda: self.set_fit("page"))
        menu.addSeparator()
        menu.addAction(icons.icon("rotate-right"), "Rotate view clockwise", lambda: self.rotate_view(90))
        if self.can_go_back():
            menu.addAction(icons.icon("chevron-left"), "Previous view", self.go_back)
        menu.exec(ev.globalPos())

    # ================================================================ document changes
    def _on_doc_changed(self, kind: str, pages) -> None:
        if kind == "content":
            targets = list(range(self.page_count)) if pages is None else [p for p in pages if p < self.page_count]
            self.renderer.invalidate(None if pages is None else targets)
            for pno in targets:
                self.cache.mark_stale(pno)
                self._texts.pop(pno, None)
                self._links.pop(pno, None)
                self._annots.pop(pno, None)
                self._widgets.pop(pno, None)
                self._sel.pop(pno, None)
                self._sel_rects.pop(pno, None)
            self._failed.clear()
            self._schedule()
            self.viewport().update()
        elif kind in ("structure", "reload"):
            loc_page = self._current
            loc = self._position()
            old_count = len(self._base_sizes)
            self.renderer.invalidate()
            if kind == "reload" and self.page_count == old_count:
                self.cache.mark_all_stale(self.page_count)
            else:
                self.cache.clear()
            self._texts.clear()
            self._links.clear()
            self._annots.clear()
            self._widgets.clear()
            self.selected_annot = None
            self._named_dests = None
            self._failed.clear()
            self._sel, self._sel_rects, self._sel_column = {}, {}, None
            self._search_hits, self._current_hit = {}, None
            self._reload_sizes()
            if self._fit:
                self._zoom = self._fit_zoom(self._fit)
            self._relayout()
            if self.page_count:
                self._goto_offset(min(loc_page, self.page_count - 1), loc[1] if loc_page < self.page_count else 0)
            self.selectionChanged.emit(False)
            self.documentReloaded.emit()
            self._schedule()
            self.viewport().update()

    def detach(self) -> None:
        self.pdfdoc.remove_listener(self._on_doc_changed)
        self._render_timer.stop()
        self.cache.clear()
        self.renderer.invalidate()
