"""Annotation tools: markup, note, text box, pen, shapes, stamps/signatures, and annotation editing."""
from __future__ import annotations

import getpass

import pymupdf as fitz
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainterPath, QPen, QTextCursor
from PySide6.QtWidgets import QInputDialog, QPlainTextEdit

from folio.core import annotations as A
from folio.ui import theme
from folio.ui.tools import SelectTool, Tool


class Style:
    """Current defaults for new annotations (changed from the Comment ribbon)."""
    colors = {"highlight": (1.0, 0.85, 0.2), "underline": (0.1, 0.6, 0.25), "strikeout": (0.85, 0.12, 0.12),
              "squiggly": (0.2, 0.45, 0.95), "note": (1.0, 0.8, 0.2), "textbox": (0.0, 0.0, 0.0),
              "ink": (0.85, 0.12, 0.12), "rect": (0.85, 0.12, 0.12), "ellipse": (0.85, 0.12, 0.12),
              "line": (0.85, 0.12, 0.12), "arrow": (0.85, 0.12, 0.12), "filltext": (0.0, 0.0, 0.2)}
    width = 1.5
    opacity = 1.0
    fontsize = 12.0
    author = ""

    @classmethod
    def color(cls, kind: str):
        return cls.colors.get(kind, (0.85, 0.12, 0.12))

    @classmethod
    def who(cls) -> str:
        if not cls.author:
            try:
                cls.author = getpass.getuser()
            except Exception:
                cls.author = "Folio"
        return cls.author


def qcolor(c) -> QColor:
    return QColor.fromRgbF(*(list(c)[:3] + [1.0]))


def _edit(view, label: str, pno: int, fn):
    """Run fn() inside an undoable document edit; return its result (or None on error)."""
    try:
        with view.pdfdoc.edit(label, kind="content", pages=[pno]):
            return fn(view.doc[pno])
    except Exception as e:
        view.message.emit(f"{label} failed: {e}")
        return None


# ---------------------------------------------------------------- inline editor
class InlineEditor(QPlainTextEdit):
    """Edits text right on the page. Ctrl+Enter or clicking elsewhere commits; Esc cancels."""
    committed = Signal(str)
    cancelled = Signal()

    def __init__(self, view, vrect: QRectF, text: str = "", fontsize_px: float = 14.0, color=(0, 0, 0)):
        super().__init__(view.viewport())
        self._done = False
        self.setPlainText(text)
        f = self.font()
        f.setPixelSize(max(8, int(fontsize_px)))
        self.setFont(f)
        c = qcolor(color)
        self.setStyleSheet(f"QPlainTextEdit {{ background: rgba(255,255,255,235); color: {c.name()}; "
                           f"border: 1.5px dashed {theme.colors()['accent']}; border-radius: 3px; padding: 1px; }}")
        self.setGeometry(vrect.toRect().adjusted(0, 0, 0, max(0, 24 - int(vrect.height()))))
        self.show()
        self.setFocus()
        self.moveCursor(QTextCursor.MoveOperation.End)

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key_Escape:
            self._finish(cancel=True)
            return
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter) and ev.modifiers() & Qt.ControlModifier:
            self._finish()
            return
        super().keyPressEvent(ev)

    def focusOutEvent(self, ev) -> None:
        super().focusOutEvent(ev)
        self._finish()

    def _finish(self, cancel: bool = False) -> None:
        if self._done:
            return
        self._done = True
        text = self.toPlainText().rstrip()
        self.hide()
        self.deleteLater()
        if cancel or not text.strip():
            self.cancelled.emit()
        else:
            self.committed.emit(text)


# --------------------------------------------------------------------- tools
class MarkupTool(SelectTool):
    """Select text; on release it is highlighted / underlined / struck out."""

    def __init__(self, view, kind: str):
        super().__init__(view)
        self.kind = kind
        self.name = kind
        self.label = kind.capitalize()

    def release(self, ev, hit) -> None:
        super().release(ev, hit)
        rects = self.view.selection_rects()
        if not rects:
            return
        for pno, rs in sorted(rects.items()):
            if rs:
                _edit(self.view, f"Add {self.kind}", pno,
                      lambda page, rs=rs: A.add_markup(page, self.kind, rs, Style.color(self.kind), Style.who(),
                                                       Style.opacity))
        self.view.clear_selection()


class NoteTool(Tool):
    name = "note"
    label = "Sticky note"

    def cursor(self, hit):
        return Qt.CrossCursor

    def press(self, ev, hit) -> bool:
        if hit is None or not hit.inside:
            return True
        text, ok = QInputDialog.getMultiLineText(self.view, "Sticky note", "Note text:")
        if ok:
            _edit(self.view, "Add note", hit.pno,
                  lambda page: A.add_note(page, hit.pt, text, Style.who(), Style.color("note")))
        return True


class _DragTool(Tool):
    """Base for tools that drag out a rectangle/line on one page."""

    def __init__(self, view):
        super().__init__(view)
        self._start = None  # (pno, page pt, vpos)
        self._cur: QPointF | None = None

    def cursor(self, hit):
        return Qt.CrossCursor

    def press(self, ev, hit) -> bool:
        if hit is None or not hit.inside:
            return True
        self._start = (hit.pno, hit.pt, ev.position())
        self._cur = ev.position()
        return True

    def move(self, ev, hit) -> None:
        if self._start is not None and ev is not None:
            self._cur = ev.position()
            if ev.modifiers() & Qt.ShiftModifier:
                self._cur = self._constrain(self._start[2], self._cur)
            self.view.viewport().update()

    def _constrain(self, a: QPointF, b: QPointF) -> QPointF:
        return b

    def release(self, ev, hit) -> None:
        if self._start is None:
            return
        pno, p0, v0 = self._start
        v1 = self._cur or v0
        self._start, self._cur = None, None
        self.view.viewport().update()
        p1 = self.view.view_to_page(pno, v1)
        self.finish(pno, p0, p1, (v1 - v0).manhattanLength() < 5)

    def finish(self, pno, p0, p1, is_click: bool) -> None:
        pass


class TextBoxTool(_DragTool):
    """Drag (or click) to add a text box, then type. borderless=True gives Fill & Sign text."""

    def __init__(self, view, borderless: bool = False):
        super().__init__(view)
        self.borderless = borderless
        self.name = "filltext" if borderless else "textbox"
        self.label = "Add text" if borderless else "Text box"

    def paint(self, p) -> None:
        if self._start and self._cur:
            p.save()
            p.setPen(QPen(QColor(theme.colors()["accent"]), 1.2, Qt.DashLine))
            p.drawRect(QRectF(self._start[2], self._cur).normalized())
            p.restore()

    def finish(self, pno, p0, p1, is_click) -> None:
        if is_click:
            p1 = fitz.Point(p0.x + 200, p0.y + Style.fontsize * 2.2)
        rect = fitz.Rect(p0, p1).normalize()
        if rect.width < 30:
            rect.x1 = rect.x0 + 30
        if rect.height < Style.fontsize * 1.6:
            rect.y1 = rect.y0 + Style.fontsize * 1.6
        vr = self.view.page_rect_to_view(pno, rect)
        color = Style.color("filltext" if self.borderless else "textbox")
        ed = InlineEditor(self.view, vr, "", Style.fontsize * self.view.scale, color)

        def commit(text: str) -> None:
            border = None if self.borderless else color
            _edit(self.view, "Add text", pno,
                  lambda page: A.add_textbox(page, rect, text, Style.who(), Style.fontsize, color, None, border,
                                             0 if self.borderless else Style.width, Style.opacity))
        ed.committed.connect(commit)


class ShapeTool(_DragTool):
    def __init__(self, view, kind: str):
        super().__init__(view)
        self.kind = kind
        self.name = kind
        self.label = kind.capitalize()

    def _constrain(self, a: QPointF, b: QPointF) -> QPointF:
        d = b - a
        if self.kind in ("line", "arrow"):
            import math
            ang = round(math.atan2(d.y(), d.x()) / (math.pi / 4)) * (math.pi / 4)
            r = math.hypot(d.x(), d.y())
            return a + QPointF(r * math.cos(ang), r * math.sin(ang))
        s = max(abs(d.x()), abs(d.y()))
        return a + QPointF(s if d.x() >= 0 else -s, s if d.y() >= 0 else -s)

    def paint(self, p) -> None:
        if not (self._start and self._cur):
            return
        p.save()
        p.setRenderHint(p.RenderHint.Antialiasing, True)
        p.setPen(QPen(qcolor(Style.color(self.kind)), max(1.0, Style.width * self.view.scale)))
        a, b = self._start[2], self._cur
        if self.kind in ("line", "arrow"):
            p.drawLine(a, b)
        elif self.kind == "ellipse":
            p.drawEllipse(QRectF(a, b).normalized())
        else:
            p.drawRect(QRectF(a, b).normalized())
        p.restore()

    def finish(self, pno, p0, p1, is_click) -> None:
        if is_click:
            return
        _edit(self.view, f"Add {self.kind}", pno,
              lambda page: A.add_shape(page, self.kind, p0, p1, Style.color(self.kind), Style.width, Style.who(),
                                       opacity=Style.opacity))


class InkTool(Tool):
    name = "ink"
    label = "Pen"

    def __init__(self, view):
        super().__init__(view)
        self._pno = None
        self._pts: list[fitz.Point] = []
        self._vpts: list[QPointF] = []

    def cursor(self, hit):
        return Qt.CrossCursor

    def press(self, ev, hit) -> bool:
        if hit is None or not hit.inside:
            return True
        self._pno = hit.pno
        self._pts = [hit.pt]
        self._vpts = [ev.position()]
        return True

    def move(self, ev, hit) -> None:
        if self._pno is None or ev is None:
            return
        pos = ev.position()
        if self._vpts and (pos - self._vpts[-1]).manhattanLength() < 1.5:
            return
        self._vpts.append(pos)
        self._pts.append(self.view.view_to_page(self._pno, pos))
        self.view.viewport().update()

    def release(self, ev, hit) -> None:
        pno, pts = self._pno, self._pts
        self._pno, self._pts, self._vpts = None, [], []
        self.view.viewport().update()
        if pno is None or len(pts) < 2:
            return
        stroke = _simplify([(p.x, p.y) for p in pts], 0.6)
        _edit(self.view, "Draw", pno,
              lambda page: A.add_ink(page, [stroke], Style.color("ink"), Style.width, Style.who(), Style.opacity))

    def paint(self, p) -> None:
        if len(self._vpts) < 2:
            return
        p.save()
        p.setRenderHint(p.RenderHint.Antialiasing, True)
        p.setPen(QPen(qcolor(Style.color("ink")), max(1.0, Style.width * self.view.scale), Qt.SolidLine,
                      Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath(self._vpts[0])
        for v in self._vpts[1:]:
            path.lineTo(v)
        p.drawPath(path)
        p.restore()


def _simplify(points: list[tuple], eps: float) -> list[tuple]:
    """Ramer-Douglas-Peucker: fewer points, same shape."""
    if len(points) < 3:
        return points
    (x1, y1), (x2, y2) = points[0], points[-1]
    dx, dy = x2 - x1, y2 - y1
    norm = (dx * dx + dy * dy) ** 0.5 or 1e-9
    idx, dmax = 0, 0.0
    for i in range(1, len(points) - 1):
        x0, y0 = points[i]
        d = abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1) / norm
        if d > dmax:
            idx, dmax = i, d
    if dmax > eps:
        return _simplify(points[: idx + 1], eps)[:-1] + _simplify(points[idx:], eps)
    return [points[0], points[-1]]


class StampTool(_DragTool):
    """Places a standard stamp (int id) or an image (PNG bytes, e.g. a signature)."""
    name = "stamp"
    label = "Stamp"

    def __init__(self, view, stamp, aspect: float = 3.0, default_width: float = 180.0, label: str = "Stamp"):
        super().__init__(view)
        self.stamp = stamp
        self.aspect = aspect
        self.default_width = default_width
        self.label = label

    def paint(self, p) -> None:
        if self._start and self._cur:
            p.save()
            p.setPen(QPen(QColor(theme.colors()["accent"]), 1.2, Qt.DashLine))
            p.drawRect(QRectF(self._start[2], self._cur).normalized())
            p.restore()

    def finish(self, pno, p0, p1, is_click) -> None:
        if is_click:
            w = self.default_width
            h = w / self.aspect
            rect = fitz.Rect(p0.x - w / 2, p0.y - h / 2, p0.x + w / 2, p0.y + h / 2)
        else:
            rect = fitz.Rect(p0, p1).normalize()
            if rect.width < 10:
                return
            rect.y1 = rect.y0 + rect.width / self.aspect
        stamp = self.stamp
        if isinstance(stamp, (bytes, bytearray)):
            stamp = fitz.Pixmap(bytes(stamp))
        _edit(self.view, f"Add {self.label.lower()}", pno,
              lambda page: A.add_stamp(page, rect, stamp, Style.who()))
        if not getattr(self, "stay", False):  # signatures/stamps: switch to selection to adjust them
            self.view.set_tool(AnnotSelectTool(self.view))


class AnnotSelectTool(Tool):
    """Click an annotation to select it; drag to move, drag a corner to resize, Delete to remove,
    double-click to edit its text."""
    name = "edit_annots"
    label = "Select annotations"
    HANDLE = 5.0

    def __init__(self, view):
        super().__init__(view)
        self._drag = None  # (mode, pno, xref, start vpos, orig rect)
        self._preview: QRectF | None = None

    @property
    def selected(self):
        return self.view.selected_annot

    def _hit_annot(self, hit):
        if hit is None or not hit.inside:
            return None
        for xref, atype, rect in reversed(self.view.annots_on_page(hit.pno)):
            if (fitz.Rect(rect) + (-3, -3, 3, 3)).contains(hit.pt):
                return hit.pno, xref, atype, fitz.Rect(rect)
        return None

    def _handle_at(self, vpos: QPointF):
        sel = self.selected
        if not sel:
            return None
        pno, xref = sel
        r = self._rect_of(pno, xref)
        if r is None:
            return None
        vr = self.view.page_rect_to_view(pno, r)
        for name, pt in (("tl", vr.topLeft()), ("tr", vr.topRight()), ("bl", vr.bottomLeft()),
                         ("br", vr.bottomRight())):
            if (pt - vpos).manhattanLength() <= self.HANDLE * 2:
                return name
        return None

    def _rect_of(self, pno, xref):
        for x, _t, rect in self.view.annots_on_page(pno):
            if x == xref:
                return fitz.Rect(rect)
        return None

    def cursor(self, hit):
        if hit is not None and self._handle_at(hit.vpos):
            return Qt.SizeFDiagCursor
        return Qt.SizeAllCursor if self._hit_annot(hit) else None

    def press(self, ev, hit) -> bool:
        handle = self._handle_at(ev.position()) if hit else None
        if handle and self.selected:
            pno, xref = self.selected
            self._drag = ("resize:" + handle, pno, xref, ev.position(), self._rect_of(pno, xref))
            return True
        found = self._hit_annot(hit)
        if found is None:
            self.view.set_selected_annot(None)
            return True
        pno, xref, _t, rect = found
        self.view.set_selected_annot((pno, xref))
        self._drag = ("move", pno, xref, ev.position(), rect)
        return True

    def move(self, ev, hit) -> None:
        if not self._drag or ev is None:
            return
        mode, pno, xref, v0, rect = self._drag
        vr = self.view.page_rect_to_view(pno, rect)
        d = ev.position() - v0
        if mode == "move":
            self._preview = vr.translated(d)
        else:
            corner = mode.split(":")[1]
            r = QRectF(vr)
            if "l" in corner:
                r.setLeft(r.left() + d.x())
            if "r" in corner:
                r.setRight(r.right() + d.x())
            if "t" in corner:
                r.setTop(r.top() + d.y())
            if "b" in corner:
                r.setBottom(r.bottom() + d.y())
            self._preview = r.normalized()
        self.view.viewport().update()

    def release(self, ev, hit) -> None:
        drag, preview = self._drag, self._preview
        self._drag, self._preview = None, None
        self.view.viewport().update()
        if not drag or preview is None:
            return
        mode, pno, xref, v0, rect = drag
        if (ev.position() - v0).manhattanLength() < 3:
            return
        new_rect = self.view.view_rect_to_page(pno, preview)

        def apply(page):
            annot = A.find(page, xref)
            if annot is None:
                return None
            if mode == "move":
                return A.move(page, annot, new_rect.x0 - rect.x0, new_rect.y0 - rect.y0)
            return A.resize(page, annot, new_rect)
        res = _edit(self.view, "Move annotation" if mode == "move" else "Resize annotation", pno, apply)
        if res is not None:
            self.view.set_selected_annot((pno, res.xref))

    def double_click(self, ev, hit) -> bool:
        found = self._hit_annot(hit)
        if not found:
            return False
        pno, xref, atype, rect = found
        page = self.view.doc[pno]
        annot = A.find(page, xref)
        if annot is None:
            return False
        current = annot.info.get("content", "")
        if atype == fitz.PDF_ANNOT_FREE_TEXT:
            fs, color = A.textbox_style(annot)
            ed = InlineEditor(self.view, self.view.page_rect_to_view(pno, rect), current, fs * self.view.scale, color)

            def commit(text):
                res = _edit(self.view, "Edit text", pno, lambda pg: A.set_content(A.find(pg, xref), text))
                if res is not None:
                    self.view.set_selected_annot((pno, res.xref))
            ed.committed.connect(commit)
            return True
        text, ok = QInputDialog.getMultiLineText(self.view, "Comment", "Text:", current)
        if ok:
            _edit(self.view, "Edit comment", pno, lambda pg: A.set_content(A.find(pg, xref), text))
        return True

    def key_press(self, ev) -> bool:
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected:
            delete_selected(self.view)
            return True
        if ev.key() == Qt.Key_Escape and self.selected:
            self.view.set_selected_annot(None)
            return True
        return False

    def deactivate(self) -> None:
        self.view.set_selected_annot(None)

    def paint(self, p) -> None:
        sel = self.selected
        if not sel:
            return
        pno, xref = sel
        r = self._rect_of(pno, xref)
        if r is None or pno not in self.view.visible_pages(margin=50):
            return
        vr = self._preview or self.view.page_rect_to_view(pno, r)
        acc = QColor(theme.colors()["accent"])
        p.save()
        p.setPen(QPen(acc, 1.2, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(vr.adjusted(-2, -2, 2, 2))
        p.setPen(QPen(acc, 1.2))
        p.setBrush(QColor("white"))
        for pt in (vr.topLeft(), vr.topRight(), vr.bottomLeft(), vr.bottomRight()):
            p.drawRect(QRectF(pt.x() - self.HANDLE, pt.y() - self.HANDLE, self.HANDLE * 2, self.HANDLE * 2))
        p.restore()


def delete_selected(view) -> None:
    sel = view.selected_annot
    if not sel:
        return
    pno, xref = sel
    view.set_selected_annot(None)
    _edit(view, "Delete annotation", pno, lambda page: page.delete_annot(A.find(page, xref)))


def restyle_selected(view, **kw) -> bool:
    sel = view.selected_annot
    if not sel:
        return False
    pno, xref = sel
    res = _edit(view, "Change annotation style", pno, lambda page: A.restyle(A.find(page, xref), **kw))
    if res is not None:
        view.set_selected_annot((pno, res.xref))
    return True
