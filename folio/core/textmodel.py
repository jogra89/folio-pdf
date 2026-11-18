"""Character-level text model of one page: hit testing, selection rectangles and copy.

All coordinates are PyMuPDF page coordinates (unrotated, crop-box relative, y down).
"""
from __future__ import annotations

import bisect
import unicodedata

import pymupdf as fitz

_FLAGS = (fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_MEDIABOX_CLIP)

# Many PDFs map the space glyph to NO-BREAK SPACE or other exotic spaces; normalise them
# (1:1 so character indices stay aligned with their boxes).
SPACE_TABLE = {cp: " " for cp in (0x09, 0xA0, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006,
                                  0x2007, 0x2008, 0x2009, 0x200A, 0x202F, 0x205F, 0x3000)}


class Line:
    __slots__ = ("x0", "y0", "x1", "y1", "start", "end", "block", "dx", "dy")

    def __init__(self, bbox, start, end, block, direction):
        self.x0, self.y0, self.x1, self.y1 = bbox
        self.start, self.end, self.block = start, end, block
        self.dx, self.dy = direction

    @property
    def horizontal(self) -> bool:
        return abs(self.dy) < 1e-3

    def distance(self, x: float, y: float) -> float:
        ddx = max(self.x0 - x, 0.0, x - self.x1)
        ddy = max(self.y0 - y, 0.0, y - self.y1)
        # vertical distance matters more when choosing a line
        return (ddx * ddx + 4.0 * ddy * ddy) ** 0.5


class PageText:
    """Text of a page as a flat string; '\\n' separates lines (their boxes are None)."""

    def __init__(self, page: fitz.Page):
        rd = page.get_text("rawdict", flags=_FLAGS)
        chars: list[str] = []
        boxes: list[tuple | None] = []
        lines: list[Line] = []
        for bno, block in enumerate(rd.get("blocks", ())):
            if block.get("type") != 0:
                continue
            for ln in block.get("lines", ()):
                start = len(chars)
                for span in ln.get("spans", ()):
                    for ch in span.get("chars", ()):
                        chars.append(ch["c"])
                        boxes.append(tuple(ch["bbox"]))
                if len(chars) == start:
                    continue
                # Trim trailing whitespace from the line's selectable range
                end = len(chars)
                lines.append(Line(ln["bbox"], start, end, bno, ln.get("dir", (1.0, 0.0))))
                chars.append("\n")
                boxes.append(None)
        self.text = "".join(chars).translate(SPACE_TABLE)
        self.boxes = boxes
        self.lines = lines
        self._line_starts = [ln.start for ln in lines]

    # ------------------------------------------------------------ queries
    @property
    def empty(self) -> bool:
        return not self.lines

    def line_index_at(self, x: float, y: float, tolerance: float = 2.0) -> int | None:
        best, best_area = None, None
        for i, ln in enumerate(self.lines):
            if ln.x0 - tolerance <= x <= ln.x1 + tolerance and ln.y0 - tolerance <= y <= ln.y1 + tolerance:
                area = (ln.x1 - ln.x0) * (ln.y1 - ln.y0)
                if best is None or area < best_area:
                    best, best_area = i, area
        return best

    def nearest_line_index(self, x: float, y: float) -> int | None:
        if not self.lines:
            return None
        return min(range(len(self.lines)), key=lambda i: self.lines[i].distance(x, y))

    def is_over_text(self, x: float, y: float) -> bool:
        return self.line_index_at(x, y) is not None

    def caret_at(self, x: float, y: float) -> int | None:
        """Index of the caret position (between characters) nearest to the point."""
        li = self.line_index_at(x, y)
        if li is None:
            li = self.nearest_line_index(x, y)
            if li is None:
                return None
        ln = self.lines[li]
        if ln.horizontal:
            for i in range(ln.start, ln.end):
                b = self.boxes[i]
                if x < (b[0] + b[2]) / 2:
                    return i
            return ln.end
        t = x * ln.dx + y * ln.dy
        for i in range(ln.start, ln.end):
            b = self.boxes[i]
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if t < cx * ln.dx + cy * ln.dy:
                return i
        return ln.end

    def char_at(self, x: float, y: float) -> int | None:
        li = self.line_index_at(x, y)
        if li is None:
            return None
        ln = self.lines[li]
        for i in range(ln.start, ln.end):
            b = self.boxes[i]
            if b[0] <= x <= b[2] and b[1] - 1 <= y <= b[3] + 1:
                return i
        return None

    def _lines_in_range(self, a: int, b: int):
        k = max(0, bisect.bisect_right(self._line_starts, a) - 1)
        for ln in self.lines[k:]:
            if ln.start >= b:
                break
            if ln.end > a:
                yield ln

    def rects_for_range(self, a: int, b: int) -> list[fitz.Rect]:
        if a > b:
            a, b = b, a
        rects = []
        for ln in self._lines_in_range(a, b):
            s, e = max(a, ln.start), min(b, ln.end)
            boxes = [bx for bx in self.boxes[s:e] if bx is not None]
            if not boxes:
                continue
            if ln.horizontal:
                rects.append(fitz.Rect(min(bx[0] for bx in boxes), ln.y0,
                                       max(bx[2] for bx in boxes), ln.y1))
            else:
                r = fitz.Rect(boxes[0])
                for bx in boxes[1:]:
                    r |= bx
                rects.append(r)
        return rects

    def quads_for_range(self, a: int, b: int) -> list[fitz.Quad]:
        return [r.quad for r in self.rects_for_range(a, b)]

    def text_for_range(self, a: int, b: int) -> str:
        if a > b:
            a, b = b, a
        return self.text[a:b].strip("\n")

    def word_range(self, i: int) -> tuple[int, int]:
        t = self.text
        if not (0 <= i < len(t)) or t[i] == "\n":
            return i, i
        is_word = _is_word_char(t[i])
        a = i
        while a > 0 and t[a - 1] != "\n" and _is_word_char(t[a - 1]) == is_word and not t[a - 1].isspace():
            a -= 1
        b = i + 1
        while b < len(t) and t[b] != "\n" and _is_word_char(t[b]) == is_word and not t[b].isspace():
            b += 1
        return a, b

    def line_range(self, i: int) -> tuple[int, int]:
        k = max(0, bisect.bisect_right(self._line_starts, i) - 1)
        if not self.lines:
            return i, i
        ln = self.lines[k]
        return ln.start, ln.end

    def all_range(self) -> tuple[int, int]:
        return (0, len(self.text)) if self.lines else (0, 0)

    def rect_selection(self, rect: fitz.Rect) -> tuple[list[fitz.Rect], str]:
        """Column (rectangle) selection: characters whose centre is inside rect."""
        rects, parts = [], []
        for ln in self.lines:
            if ln.y1 < rect.y0 or ln.y0 > rect.y1 or ln.x1 < rect.x0 or ln.x0 > rect.x1:
                continue
            idx = [i for i in range(ln.start, ln.end)
                   if rect.contains(fitz.Point((self.boxes[i][0] + self.boxes[i][2]) / 2,
                                               (self.boxes[i][1] + self.boxes[i][3]) / 2))]
            if idx:
                rects.extend(self.rects_for_range(idx[0], idx[-1] + 1))
                parts.append("".join(self.text[i] for i in idx))
        return rects, "\n".join(parts)


def _is_word_char(c: str) -> bool:
    return c.isalnum() or c in "_'’-" or unicodedata.category(c).startswith("M")
