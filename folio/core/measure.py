"""Measuring distances, perimeters and areas on pages, with a drawing scale (e.g. 1 cm = 2 m)."""
from __future__ import annotations

import math
from dataclasses import dataclass

import pymupdf as fitz

UNITS = {"pt": 1.0, "in": 72.0, "mm": 72.0 / 25.4, "cm": 72.0 / 2.54, "m": 72.0 / 0.0254, "ft": 72.0 * 12,
         "km": 72.0 / 0.0000254}  # points per unit (on paper)
UNIT_NAMES = ["mm", "cm", "m", "km", "in", "ft", "pt"]


@dataclass
class Scale:
    """`paper` `paper_unit` on the page stands for `real` `real_unit` in the real world."""
    paper: float = 1.0
    paper_unit: str = "mm"
    real: float = 1.0
    real_unit: str = "mm"

    def to_real(self, length_pt: float) -> float:
        """Length in points on the page -> real-world length in real_unit."""
        paper_len = length_pt / UNITS[self.paper_unit]
        return paper_len * self.real / max(self.paper, 1e-12)

    def label(self) -> str:
        return f"{self.paper:g} {self.paper_unit} = {self.real:g} {self.real_unit}"

    def as_dict(self) -> dict:
        return {"paper": self.paper, "paper_unit": self.paper_unit, "real": self.real, "real_unit": self.real_unit}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Scale":
        try:
            s = cls(float(d["paper"]), str(d["paper_unit"]), float(d["real"]), str(d["real_unit"]))
            if s.paper_unit in UNITS and s.real_unit in UNITS and s.paper > 0 and s.real > 0:
                return s
        except (KeyError, TypeError, ValueError):
            pass
        return cls()


def _fmt(v: float) -> str:
    if v == 0:
        return "0"
    digits = max(0, 3 - int(math.floor(math.log10(abs(v)))) - 1)
    return f"{v:,.{min(digits, 4)}f}"


def distance(p0, p1) -> float:
    return math.dist((p0[0], p0[1]), (p1[0], p1[1]))


def perimeter(points, closed: bool = True) -> float:
    pts = list(points)
    total = sum(distance(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
    if closed and len(pts) > 2:
        total += distance(pts[-1], pts[0])
    return total


def area(points) -> float:
    """Polygon area in square points (shoelace formula)."""
    pts = list(points)
    s = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i][0], pts[i][1]
        x1, y1 = pts[(i + 1) % len(pts)][0], pts[(i + 1) % len(pts)][1]
        s += x0 * y1 - x1 * y0
    return abs(s) / 2.0


def format_length(length_pt: float, scale: Scale) -> str:
    return f"{_fmt(scale.to_real(length_pt))} {scale.real_unit}"


def format_area(area_pt2: float, scale: Scale) -> str:
    side = scale.to_real(1.0)  # real units per point
    return f"{_fmt(area_pt2 * side * side)} {scale.real_unit}²"


COLOR = (0.1, 0.35, 0.85)


def _label(page: fitz.Page, at: fitz.Point, text: str, author: str) -> None:
    """Small text label above `at`, upright as the page is displayed."""
    w = max(30.0, 5.2 * len(text) + 8)
    c = fitz.Point(at) * page.rotation_matrix
    r = fitz.Rect(c.x - w / 2, c.y - 16, c.x + w / 2, c.y - 2) * page.derotation_matrix
    a = page.add_freetext_annot(r, text, fontsize=8, text_color=COLOR, fill_color=(1, 1, 1), border_width=0,
                                align=fitz.TEXT_ALIGN_CENTER, rotate=page.rotation)
    a.set_info(title=author, subject="Measurement", content=text)
    a.update()


def add_distance(page: fitz.Page, p0, p1, scale: Scale, author: str = "") -> str:
    """Dimension line with both ends marked and the measured length as label."""
    p0, p1 = fitz.Point(p0), fitz.Point(p1)
    text = format_length(distance(p0, p1), scale)
    a = page.add_line_annot(p0, p1)
    a.set_line_ends(fitz.PDF_ANNOT_LE_OPEN_ARROW, fitz.PDF_ANNOT_LE_OPEN_ARROW)
    a.set_colors(stroke=COLOR)
    a.set_border(width=1)
    a.set_info(title=author, subject="Distance", content=f"Distance: {text} (scale {scale.label()})")
    a.update()
    _label(page, (p0 + p1) / 2, text, author)
    return text


def add_area(page: fitz.Page, points, scale: Scale, author: str = "") -> str:
    pts = [fitz.Point(p) for p in points]
    text = format_area(area(pts), scale)
    per = format_length(perimeter(pts), scale)
    a = page.add_polygon_annot(pts)
    a.set_colors(stroke=COLOR, fill=(0.75, 0.85, 1.0))
    a.set_opacity(0.6)
    a.set_border(width=1)
    a.set_info(title=author, subject="Area", content=f"Area: {text}, perimeter: {per} (scale {scale.label()})")
    a.update()
    cx = sum(p.x for p in pts) / len(pts)
    cy = sum(p.y for p in pts) / len(pts)
    _label(page, fitz.Point(cx, cy + 8), text, author)
    return text
