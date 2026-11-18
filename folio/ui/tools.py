"""Interaction tools for the page view (select text, hand, marquee zoom, snapshot).

Annotation/edit tools in later modules subclass ``Tool`` too.
"""
from __future__ import annotations

import time

import pymupdf as fitz
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPen
from PySide6.QtWidgets import QApplication

from folio.ui import theme


class Tool:
    name = "tool"
    label = "Tool"

    def __init__(self, view):
        self.view = view

    def activate(self) -> None:
        pass

    def deactivate(self) -> None:
        pass

    def cursor(self, hit):
        return None

    def press(self, ev, hit) -> bool:
        return False

    def move(self, ev, hit) -> None:
        pass

    def release(self, ev, hit) -> None:
        pass

    def double_click(self, ev, hit) -> bool:
        return False

    def key_press(self, ev) -> bool:
        return False

    def paint(self, painter) -> None:
        pass


class SelectTool(Tool):
    """Text selection (drag, double-click word, triple-click line, Shift+click extend,
    Alt+drag column). Follows links on click. Drag on text-less pages pans."""
    name = "select"
    label = "Select text"

    def __init__(self, view):
        super().__init__(view)
        self._anchor: tuple[int, int] | None = None
        self._press: QPointF | None = None
        self._link = None
        self._dragging = False
        self._mode: str | None = None
        self._col_start = None
        self._pan_start = None
        self._clicks = 0
        self._last_click = (0.0, QPointF())

    def cursor(self, hit):
        if hit is None or not hit.inside:
            return None
        if self.view.link_at(hit):
            return Qt.PointingHandCursor
        try:
            if self.view.page_text(hit.pno).is_over_text(hit.pt.x, hit.pt.y):
                return Qt.IBeamCursor
        except Exception:
            pass
        return None

    def press(self, ev, hit) -> bool:
        if hit is None:
            return False
        pos = ev.position()
        now = time.monotonic()
        interval = QApplication.doubleClickInterval() / 1000.0
        if (self._clicks == 2 and now - self._last_click[0] < interval
                and (pos - self._last_click[1]).manhattanLength() < 6 and hit.inside):
            self._clicks = 0
            text = self.view.page_text(hit.pno)
            i = text.char_at(hit.pt.x, hit.pt.y)
            if i is None:
                i = text.caret_at(hit.pt.x, hit.pt.y)
            if i is not None:
                a, b = text.line_range(i)
                self.view.set_text_selection({hit.pno: (a, b)})
                self._anchor = (hit.pno, a)
            self._mode = None
            return True
        self._clicks = 1
        self._last_click = (now, pos)
        self._press = pos
        self._dragging = False
        self._link = self.view.link_at(hit)
        mods = ev.modifiers()
        if mods & Qt.AltModifier and hit.inside:
            self._mode = "column"
            self._col_start = (hit.pno, hit.pt)
            return True
        text = self.view.page_text(hit.pno)
        if text.empty:
            self._mode = "pan"
            self._pan_start = (pos, self.view.horizontalScrollBar().value(), self.view.verticalScrollBar().value())
            return True
        if mods & Qt.ShiftModifier and self._anchor is not None:
            self._mode = "text"
            self._dragging = True
            self._extend(hit)
            return True
        caret = text.caret_at(hit.pt.x, hit.pt.y)
        self._anchor = (hit.pno, caret) if caret is not None else None
        self._mode = "text"
        if not self._link:
            self.view.clear_selection()
        return True

    def move(self, ev, hit) -> None:
        if hit is None:
            return
        if ev is not None and self._press is not None and (ev.position() - self._press).manhattanLength() > 3:
            self._dragging = True
        if ev is None:
            self._dragging = True
        if not self._dragging:
            return
        if self._mode == "pan" and ev is not None and self._pan_start:
            start, h0, v0 = self._pan_start
            d = ev.position() - start
            self.view.horizontalScrollBar().setValue(int(h0 - d.x()))
            self.view.verticalScrollBar().setValue(int(v0 - d.y()))
        elif self._mode == "text" and self._anchor is not None:
            self._extend(hit)
        elif self._mode == "column" and self._col_start and hit.pno == self._col_start[0]:
            self.view.set_column_selection(hit.pno, fitz.Rect(self._col_start[1], hit.pt).normalize())

    def _extend(self, hit) -> None:
        apno, acaret = self._anchor
        pno = hit.pno
        caret = self.view.page_text(pno).caret_at(hit.pt.x, hit.pt.y)
        ranges: dict[int, tuple[int, int]] = {}
        if pno == apno:
            if caret is not None:
                ranges[pno] = (acaret, caret)
        else:
            lo, hi = (apno, pno) if pno > apno else (pno, apno)
            if hi - lo > 400:  # keep huge drags responsive
                lo = hi - 400 if pno > apno else lo
                hi = lo + 400 if pno < apno else hi
            for p in range(lo, hi + 1):
                t = self.view.page_text(p)
                if t.empty:
                    continue
                end = len(t.text)
                if p == apno:
                    ranges[p] = (acaret, end) if pno > apno else (0, acaret)
                elif p == pno:
                    c = caret if caret is not None else (0 if pno > apno else end)
                    ranges[p] = (0, c) if pno > apno else (c, end)
                else:
                    ranges[p] = (0, end)
        self.view.set_text_selection(ranges)

    def release(self, ev, hit) -> None:
        if self._link is not None and not self._dragging:
            link = self._link
            self._link = None
            self._mode = None
            self.view.follow_link(link)
            return
        self._link = None
        self._mode = None
        self._press = None
        self._pan_start = None

    def double_click(self, ev, hit) -> bool:
        if hit is None or not hit.inside:
            return False
        text = self.view.page_text(hit.pno)
        i = text.char_at(hit.pt.x, hit.pt.y)
        if i is None:
            return False
        a, b = text.word_range(i)
        self.view.set_text_selection({hit.pno: (a, b)})
        self._anchor = (hit.pno, a)
        self._clicks = 2
        self._last_click = (time.monotonic(), ev.position())
        return True


class HandTool(Tool):
    name = "hand"
    label = "Hand"

    def __init__(self, view):
        super().__init__(view)
        self._start = None
        self._link = None
        self._moved = False

    def cursor(self, hit):
        if hit is not None and self.view.link_at(hit):
            return Qt.PointingHandCursor
        return Qt.OpenHandCursor

    def press(self, ev, hit) -> bool:
        self.view._hcenter = False
        self._start = (ev.position(), self.view.horizontalScrollBar().value(), self.view.verticalScrollBar().value())
        self._link = self.view.link_at(hit)
        self._moved = False
        self.view.viewport().setCursor(Qt.ClosedHandCursor)
        return True

    def move(self, ev, hit) -> None:
        if self._start is None or ev is None:
            return
        start, h0, v0 = self._start
        d = ev.position() - start
        if d.manhattanLength() > 3:
            self._moved = True
        self.view.horizontalScrollBar().setValue(int(h0 - d.x()))
        self.view.verticalScrollBar().setValue(int(v0 - d.y()))

    def release(self, ev, hit) -> None:
        self._start = None
        self.view.viewport().setCursor(Qt.OpenHandCursor)
        if self._link is not None and not self._moved:
            self.view.follow_link(self._link)
        self._link = None


class _RubberBandTool(Tool):
    def __init__(self, view):
        super().__init__(view)
        self._start: QPointF | None = None
        self._rect: QRectF | None = None

    def cursor(self, hit):
        return Qt.CrossCursor

    def press(self, ev, hit) -> bool:
        self._start = ev.position()
        self._rect = None
        return True

    def move(self, ev, hit) -> None:
        if self._start is None or ev is None:
            return
        self._rect = QRectF(self._start, ev.position()).normalized()
        self.view.viewport().update()

    def paint(self, p) -> None:
        if self._rect is None:
            return
        c = QColor(theme.colors()["accent"])
        p.save()
        pen = QPen(c, 1.5, Qt.DashLine)
        p.setPen(pen)
        fill = QColor(c)
        fill.setAlpha(40)
        p.setBrush(fill)
        p.drawRect(self._rect)
        p.restore()

    def _finish(self):
        rect, start = self._rect, self._start
        self._rect = self._start = None
        self.view.viewport().update()
        return rect, start


class ZoomTool(_RubberBandTool):
    """Click to zoom in (Alt+click out); drag a rectangle to zoom to it."""
    name = "zoom"
    label = "Marquee zoom"

    def release(self, ev, hit) -> None:
        rect, start = self._finish()
        if rect is None or rect.width() < 6 or rect.height() < 6:
            if ev.modifiers() & Qt.AltModifier:
                self.view.zoom_out(ev.position())
            else:
                self.view.zoom_in(ev.position())
        else:
            self.view.zoom_to_view_rect(rect)


class SnapshotTool(_RubberBandTool):
    """Drag a rectangle to copy that area as an image (200 dpi)."""
    name = "snapshot"
    label = "Snapshot"

    def release(self, ev, hit) -> None:
        rect, start = self._finish()
        if rect is None or rect.width() < 6 or rect.height() < 6:
            return
        h = self.view.hit_at(rect.center(), clamp=True)
        if h is None:
            return
        page_rect = self.view.page_view_rect(h.pno).intersected(rect)
        if page_rect.isEmpty():
            return
        prect = self.view.view_rect_to_page(h.pno, page_rect)
        # render_region expects displayed (rotated) coordinates for clip; map via derotation
        page = self.view.doc.load_page(h.pno)
        clip = prect * page.rotation_matrix
        img = self.view.render_region(h.pno, clip, dpi=200)
        QGuiApplication.clipboard().setImage(img)
        self.view.message.emit(f"Snapshot copied to clipboard ({img.width()}×{img.height()} px)")


TOOLS = {"select": SelectTool, "hand": HandTool, "zoom": ZoomTool, "snapshot": SnapshotTool}
