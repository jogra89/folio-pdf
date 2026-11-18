"""Review: compare two versions of a document, and measure distances / areas with a drawing scale."""
from __future__ import annotations

import math

import pymupdf as fitz
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QMessageBox,
                               QVBoxLayout)

from folio.core import measure as M
from folio.ui.annot_tools import Style, _edit
from folio.ui.tools import TOOLS, Tool

MEASURE_COLOR = QColor(26, 89, 217)


class _Measure:
    """Shared measurement settings (scale + whether results are kept as comments)."""
    scale = M.Scale()
    keep = True


class MeasureTool(Tool):
    """Distance: drag a line (Shift = 45° steps). Area: click the corners, double-click or Enter to
    close the shape, Esc to cancel."""

    def __init__(self, view, kind: str = "distance"):
        super().__init__(view)
        self.kind = kind
        self.name = f"measure_{kind}"
        self.label = "Measure " + kind
        self._pno: int | None = None
        self._pts: list[fitz.Point] = []
        self._cur: fitz.Point | None = None
        self._last = None  # (pno, points, text) of the last result, painted until the next one
        self._dragging = False

    def cursor(self, hit):
        # mouse moves without a button: rubber-band line from the last corner of an area
        if self.kind == "area" and self._pts and hit is not None and hit.pno == self._pno:
            self._cur = hit.pt
            self.view.message.emit(self._live_text())
            self.view.viewport().update()
        return Qt.CrossCursor

    # -------------------------------------------------------------- geometry
    def _constrain(self, a: fitz.Point, b: fitz.Point) -> fitz.Point:
        d = b - a
        ang = round(math.atan2(d.y, d.x) / (math.pi / 4)) * (math.pi / 4)
        r = math.hypot(d.x, d.y)
        return fitz.Point(a.x + r * math.cos(ang), a.y + r * math.sin(ang))

    def _point(self, ev, pno: int) -> fitz.Point:
        p = self.view.view_to_page(pno, ev.position())
        if ev.modifiers() & Qt.ShiftModifier and self._pts:
            p = self._constrain(self._pts[-1], p)
        return p

    def _live_text(self) -> str:
        pts = self._pts + ([self._cur] if self._cur is not None else [])
        s = _Measure.scale
        if self.kind == "distance":
            return M.format_length(M.distance(pts[0], pts[-1]), s) if len(pts) >= 2 else ""
        if len(pts) >= 3:
            return f"{M.format_area(M.area(pts), s)}   (perimeter {M.format_length(M.perimeter(pts), s)})"
        if len(pts) == 2:
            return M.format_length(M.distance(pts[0], pts[1]), s)
        return ""

    # ---------------------------------------------------------------- events
    def press(self, ev, hit) -> bool:
        if hit is None or not hit.inside:
            return True
        if self.kind == "distance":
            self._pno, self._pts, self._cur = hit.pno, [hit.pt], hit.pt
            self._dragging = True
            return True
        if self._pno is not None and hit.pno != self._pno:
            return True
        if self._pno is None:
            self._pno, self._pts = hit.pno, []
        self._pts.append(self._point(ev, hit.pno))
        self._cur = None
        self.view.viewport().update()
        return True

    def move(self, ev, hit) -> None:
        if self._pno is None or ev is None:
            return
        if self.kind == "distance" and not self._dragging:
            return
        self._cur = self._point(ev, self._pno)
        self.view.message.emit(self._live_text())
        self.view.viewport().update()

    def release(self, ev, hit) -> None:
        if self.kind != "distance" or not self._dragging:
            return
        self._dragging = False
        p0, p1 = self._pts[0], self._cur or self._pts[0]
        pno = self._pno
        self._pno, self._pts, self._cur = None, [], None
        self.view.viewport().update()
        if M.distance(p0, p1) * self.view.scale < 4:
            return
        self._done(pno, [p0, p1])

    def double_click(self, ev, hit) -> bool:
        if self.kind == "area":
            # the double-click's first press already added the last corner
            self._close()
            return True
        return False

    def key_press(self, ev) -> bool:
        if self.kind == "area" and ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._close()
            return True
        if ev.key() == Qt.Key_Escape and (self._pts or self._last):
            self._pno, self._pts, self._cur, self._last = None, [], None, None
            self.view.viewport().update()
            return True
        if ev.key() == Qt.Key_Backspace and self.kind == "area" and self._pts:
            self._pts.pop()
            self.view.viewport().update()
            return True
        return False

    def _close(self) -> None:
        pts = []
        for p in self._pts:  # drop duplicate clicks
            if not pts or M.distance(p, pts[-1]) > 0.5:
                pts.append(p)
        pno = self._pno
        self._pno, self._pts, self._cur = None, [], None
        self.view.viewport().update()
        if pno is None or len(pts) < 3:
            self.view.message.emit("Click at least three corners, then double-click or press Enter")
            return
        self._done(pno, pts)

    def _done(self, pno: int, pts: list) -> None:
        s = _Measure.scale
        if self.kind == "distance":
            text = M.format_length(M.distance(pts[0], pts[1]), s)
        else:
            text = M.format_area(M.area(pts), s)
        self._last = (pno, pts, text)
        QGuiApplication.clipboard().setText(text)
        self.view.message.emit(f"{'Distance' if self.kind == 'distance' else 'Area'}: {text}   (scale {s.label()}, "
                               f"copied to the clipboard)")
        if _Measure.keep:
            fn = M.add_distance if self.kind == "distance" else M.add_area
            args = (pts[0], pts[1]) if self.kind == "distance" else (pts,)
            _edit(self.view, "Measure " + self.kind, pno, lambda page: fn(page, *args, s, Style.who()))
            self._last = None
        self.view.viewport().update()

    def deactivate(self) -> None:
        self._pno, self._pts, self._cur, self._last = None, [], None, None

    # ----------------------------------------------------------------- paint
    def paint(self, p) -> None:
        if self._pno is not None and (self._pts or self._cur):
            pno, pts = self._pno, self._pts + ([self._cur] if self._cur is not None else [])
            text = self._live_text()
        elif self._last:
            pno, pts, text = self._last
        else:
            return
        if pno not in self.view.visible_pages(margin=100):
            return
        vpts = [self.view.page_point_to_view(pno, q) for q in pts]
        p.save()
        p.setRenderHint(p.RenderHint.Antialiasing, True)
        pen = QPen(MEASURE_COLOR, 1.6)
        p.setPen(pen)
        if self.kind == "area" and len(vpts) >= 3:
            fill = QColor(MEASURE_COLOR)
            fill.setAlpha(40)
            p.setBrush(fill)
            p.drawPolygon(QPolygonF(vpts))
        elif len(vpts) >= 2:
            path = QPainterPath(vpts[0])
            for v in vpts[1:]:
                path.lineTo(v)
            p.drawPath(path)
        p.setBrush(QColor("white"))
        for v in vpts:
            p.drawEllipse(v, 3, 3)
        if text:
            at = vpts[-1] + QPointF(12, -10) if self.kind == "distance" else \
                QPointF(sum(v.x() for v in vpts) / len(vpts), sum(v.y() for v in vpts) / len(vpts))
            f = QFont(p.font())
            f.setBold(True)
            p.setFont(f)
            fm = p.fontMetrics()
            r = QRectF(at.x(), at.y() - fm.height(), fm.horizontalAdvance(text) + 12, fm.height() + 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawRoundedRect(r, 4, 4)
            p.setPen(MEASURE_COLOR)
            p.drawText(r, Qt.AlignCenter, text)
        p.restore()


class ScaleDialog(QDialog):
    def __init__(self, scale: M.Scale, parent=None):
        super().__init__(parent)
        from folio.ui.dialogs.pages import _buttons
        self.setWindowTitle("Measurement scale")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("A length on the page stands for this length in reality (e.g. 1 cm = 2 m for a "
                             "1:200 plan):"))
        row = QHBoxLayout()
        self.paper = QDoubleSpinBox()
        self.real = QDoubleSpinBox()
        self.paper_unit, self.real_unit = QComboBox(), QComboBox()
        for spin, combo, val, unit in ((self.paper, self.paper_unit, scale.paper, scale.paper_unit),
                                       (self.real, self.real_unit, scale.real, scale.real_unit)):
            spin.setRange(0.0001, 1e9)
            spin.setDecimals(4)
            spin.setValue(val)
            combo.addItems(M.UNIT_NAMES)
            combo.setCurrentText(unit)
        row.addWidget(self.paper)
        row.addWidget(self.paper_unit)
        row.addWidget(QLabel(" = "))
        row.addWidget(self.real)
        row.addWidget(self.real_unit)
        lay.addLayout(row)
        lay.addWidget(_buttons(self, "Set scale"))

    def scale(self) -> M.Scale:
        return M.Scale(self.paper.value(), self.paper_unit.currentText(), self.real.value(),
                       self.real_unit.currentText())


# ---------------------------------------------------------------- feature
def install(win) -> None:
    A = win.add_action
    _Measure.scale = M.Scale.from_dict(win.settings.get_json("measure/scale", None))
    _Measure.keep = win.settings.get("measure/keep", True)
    TOOLS["measure_distance"] = lambda v: MeasureTool(v, "distance")
    TOOLS["measure_area"] = lambda v: MeasureTool(v, "area")
    A("compare", "Compare Files…", lambda: _compare(win), None, "file-compare", category="Review",
      keywords="diff differences versions changes")
    for kind, label, icon in (("distance", "Measure Distance", "ruler"),
                              ("area", "Measure Area && Perimeter", "vector-square")):
        act = A(f"tool_measure_{kind}", label, lambda checked, k=kind: checked and win.set_tool(f"measure_{k}"), None,
                icon, checkable=True, category="Review", keywords="measure length size")
        win.tool_group.addAction(act)
    A("measure_scale", "Measurement Scale…", lambda: _set_scale(win), None, "scale-balance", category="Review",
      keywords="ratio units")
    keep = A("measure_keep", "Keep Measurements as Comments", lambda checked: _set_keep(win, checked), None,
             "comment-check-outline", checkable=True, category="Review", needs_doc=False)
    keep.setChecked(_Measure.keep)
    win.set_short_labels({"compare": "Compare files", "tool_measure_distance": "Distance",
                          "tool_measure_area": "Area", "measure_scale": "Scale", "measure_keep": "Keep"})
    a = win.actions
    win.ribbon.add_category("review", "Review")
    for key in ("compare", None, "tool_measure_distance", "tool_measure_area", "measure_scale", "measure_keep"):
        win.ribbon.add_tool("review", a[key] if key else None)
    m = win.menus["tools"]
    m.addSeparator()
    m.addAction(a["compare"])
    sub = m.addMenu("&Measure")
    sub.addActions([a["tool_measure_distance"], a["tool_measure_area"]])
    sub.addSeparator()
    sub.addActions([a["measure_scale"], a["measure_keep"]])
    win.home.add_tool(a["compare"], "See what changed between two versions of a document", "file-compare")


def _compare(win) -> None:
    from folio.ui.dialogs.compare import CompareDialog
    if not win.all_tabs():
        QMessageBox.information(win, "Compare files", "Open one of the two versions first.")
        return
    dlg = CompareDialog(win)
    dlg.show()
    win._compare_dialog = dlg  # keep a reference while it is open


def _set_scale(win) -> None:
    dlg = ScaleDialog(_Measure.scale, win)
    if dlg.exec():
        _Measure.scale = dlg.scale()
        win.settings.set_json("measure/scale", _Measure.scale.as_dict())
        win.show_message(f"Measurement scale: {_Measure.scale.label()}")


def _set_keep(win, on: bool) -> None:
    _Measure.keep = on
    win.settings.set("measure/keep", on)
