"""The Folio application icon, drawn with QPainter (no image assets needed)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap


def paint_icon(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    s = float(size)
    bg = QRectF(s * 0.04, s * 0.04, s * 0.92, s * 0.92)
    grad = QLinearGradient(bg.topLeft(), bg.bottomRight())
    grad.setColorAt(0.0, QColor("#6d63ff"))
    grad.setColorAt(1.0, QColor("#3a2bd1"))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(bg, s * 0.22, s * 0.22)
    # page with folded corner
    x0, y0, x1, y1 = s * 0.27, s * 0.18, s * 0.73, s * 0.82
    fold = s * 0.14
    page = QPainterPath()
    page.moveTo(x0, y0)
    page.lineTo(x1 - fold, y0)
    page.lineTo(x1, y0 + fold)
    page.lineTo(x1, y1)
    page.lineTo(x0, y1)
    page.closeSubpath()
    p.setBrush(QColor("#ffffff"))
    p.drawPath(page)
    corner = QPainterPath()
    corner.moveTo(x1 - fold, y0)
    corner.lineTo(x1 - fold, y0 + fold)
    corner.lineTo(x1, y0 + fold)
    corner.closeSubpath()
    p.setBrush(QColor("#c9c4ff"))
    p.drawPath(corner)
    # "F" monogram
    f = QFont("Segoe UI")
    f.setFamilies(["Segoe UI", "Arial", "Helvetica", "DejaVu Sans"])
    f.setPixelSize(max(6, int(s * 0.40)))
    f.setWeight(QFont.Black)
    p.setFont(f)
    p.setPen(QColor("#3a2bd1"))
    p.drawText(QRectF(x0, y0 + s * 0.06, x1 - x0, y1 - y0), Qt.AlignCenter, "F")
    p.end()
    return pm


def app_icon() -> QIcon:
    ic = QIcon()
    for sz in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        ic.addPixmap(paint_icon(sz))
    return ic
