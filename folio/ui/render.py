"""Rendering: display-list cache (re-render at new zoom without re-parsing) + LRU pixmap cache."""
from __future__ import annotations

from collections import OrderedDict

import pymupdf as fitz
from PySide6.QtGui import QImage, QPixmap


def rot_matrix(deg: int, w: float, h: float) -> fitz.Matrix:
    """Rotate a w x h rectangle clockwise by deg (multiple of 90) keeping it in the positive quadrant."""
    deg %= 360
    if deg == 90:
        return fitz.Matrix(0, 1, -1, 0, h, 0)
    if deg == 180:
        return fitz.Matrix(-1, 0, 0, -1, w, h)
    if deg == 270:
        return fitz.Matrix(0, -1, 1, 0, 0, w)
    return fitz.Matrix(1, 0, 0, 1, 0, 0)


def pixmap_to_qimage(pix: fitz.Pixmap) -> QImage:
    fmt = QImage.Format.Format_RGB888 if pix.n == 3 else (
        QImage.Format.Format_RGBA8888 if pix.n == 4 else QImage.Format.Format_Grayscale8)
    return QImage(pix.samples_mv, pix.width, pix.height, pix.stride, fmt).copy()


def apply_color_mode(pix: fitz.Pixmap, mode: str) -> None:
    if mode == "dark":
        pix.invert_irect()
        pix.tint_with(0x1E1F22, 0xE2E2E2)
    elif mode == "sepia":
        pix.tint_with(0x3B2F24, 0xF5ECD9)


class PageRenderer:
    """Renders pages of a PdfDocument through cached display lists."""

    def __init__(self, pdfdoc, max_lists: int = 24):
        self.pdfdoc = pdfdoc
        self.max_lists = max_lists
        self._lists: OrderedDict[int, fitz.DisplayList] = OrderedDict()
        self.show_annots = True

    def invalidate(self, pages=None) -> None:
        if pages is None:
            self._lists.clear()
        else:
            for p in pages:
                self._lists.pop(p, None)

    def display_list(self, pno: int) -> fitz.DisplayList:
        dl = self._lists.get(pno)
        if dl is None:
            page = self.pdfdoc.doc.load_page(pno)
            dl = page.get_displaylist(annots=self.show_annots)
            self._lists[pno] = dl
            while len(self._lists) > self.max_lists:
                self._lists.popitem(last=False)
        else:
            self._lists.move_to_end(pno)
        return dl

    def render(self, pno: int, matrix: fitz.Matrix, clip: fitz.Rect | None = None,
               color_mode: str = "normal") -> QImage:
        dl = self.display_list(pno)
        pix = dl.get_pixmap(matrix=matrix, colorspace=fitz.csRGB, alpha=False, clip=clip)
        apply_color_mode(pix, color_mode)
        return pixmap_to_qimage(pix)

    def render_thumbnail(self, pno: int, scale: float, color_mode: str = "normal") -> QImage:
        page = self.pdfdoc.doc.load_page(pno)
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False,
                              annots=self.show_annots)
        apply_color_mode(pix, color_mode)
        return pixmap_to_qimage(pix)


class PixmapCache:
    """LRU cache of rendered pixmaps keyed by (page, scale_key, tile)."""

    def __init__(self, budget_bytes: int = 512 * 1024 * 1024):
        self.budget = budget_bytes
        self._d: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._bytes = 0
        self._by_page: dict[int, set] = {}
        self._stale: dict[int, QPixmap] = {}

    @staticmethod
    def _cost(pm: QPixmap) -> int:
        return pm.width() * pm.height() * 4

    def get(self, key):
        pm = self._d.get(key)
        if pm is not None:
            self._d.move_to_end(key)
        return pm

    def __contains__(self, key) -> bool:
        return key in self._d

    def put(self, key, pm: QPixmap) -> None:
        old = self._d.pop(key, None)
        if old is not None:
            self._bytes -= self._cost(old)
        self._d[key] = pm
        self._bytes += self._cost(pm)
        self._by_page.setdefault(key[0], set()).add(key)
        if key[2] is None:
            self._stale.pop(key[0], None)
        while self._bytes > self.budget and len(self._d) > 1:
            k, v = self._d.popitem(last=False)
            self._bytes -= self._cost(v)
            s = self._by_page.get(k[0])
            if s:
                s.discard(k)

    def best_for_page(self, pno: int):
        """Largest cached full-page pixmap for pno (used as a scaled placeholder)."""
        best = None
        for k in self._by_page.get(pno, ()):
            if k[2] is None:
                pm = self._d.get(k)
                if pm is not None and (best is None or pm.width() > best.width()):
                    best = pm
        return best if best is not None else self._stale.get(pno)

    def drop_page(self, pno: int) -> None:
        for k in list(self._by_page.pop(pno, ())):
            pm = self._d.pop(k, None)
            if pm is not None:
                self._bytes -= self._cost(pm)

    def mark_stale(self, pno: int) -> None:
        """Drop a page's pixmaps but keep the largest one as a placeholder until re-rendered."""
        best = self.best_for_page(pno)
        self.drop_page(pno)
        if best is not None:
            self._stale[pno] = best

    def clear_stale(self, pno: int) -> None:
        self._stale.pop(pno, None)

    def mark_all_stale(self, page_count: int) -> None:
        stale = {p: self.best_for_page(p) for p in list(self._by_page)}
        self.clear()
        self._stale = {p: pm for p, pm in stale.items() if pm is not None and p < page_count}

    def clear(self) -> None:
        self._d.clear()
        self._by_page.clear()
        self._stale = {}
        self._bytes = 0
