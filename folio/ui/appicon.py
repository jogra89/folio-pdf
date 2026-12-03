"""The Folio application icon, drawn with QPainter (no image assets needed).

A round purple badge with a white "f" made of a curling page; an open book is its crossbar.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap


def _stem() -> QPainterPath:
    """Page ribbon: upper curl to the right, long body sweeping down to the left (512 grid)."""
    p = QPainterPath(QPointF(352, 92))
    p.cubicTo(QPointF(270, 72), QPointF(206, 112), QPointF(206, 196))
    p.cubicTo(QPointF(206, 268), QPointF(250, 300), QPointF(232, 372))
    p.cubicTo(QPointF(222, 410), QPointF(196, 432), QPointF(158, 440))
    p.cubicTo(QPointF(226, 456), QPointF(286, 428), QPointF(300, 362))
    p.cubicTo(QPointF(316, 290), QPointF(270, 254), QPointF(270, 192))
    p.cubicTo(QPointF(270, 152), QPointF(296, 130), QPointF(330, 136))
    p.closeSubpath()
    return p


def _curl() -> QPainterPath:
    """The turned-over corner at the top of the page."""
    p = QPainterPath(QPointF(366, 100))
    p.cubicTo(QPointF(388, 118), QPointF(396, 146), QPointF(386, 178))
    p.lineTo(QPointF(336, 162))
    p.cubicTo(QPointF(342, 150), QPointF(344, 144), QPointF(342, 138))
    p.closeSubpath()
    return p


def _book() -> tuple[QPainterPath, QPainterPath]:
    """Left and right page of the open book that crosses the stem."""
    left = QPainterPath(QPointF(256, 246))
    left.cubicTo(QPointF(214, 214), QPointF(164, 210), QPointF(112, 224))
    left.lineTo(QPointF(112, 300))
    left.cubicTo(QPointF(164, 286), QPointF(214, 290), QPointF(256, 322))
    left.closeSubpath()
    right = QPainterPath(QPointF(256, 246))
    right.cubicTo(QPointF(298, 214), QPointF(348, 210), QPointF(400, 224))
    right.lineTo(QPointF(400, 300))
    right.cubicTo(QPointF(348, 286), QPointF(298, 290), QPointF(256, 322))
    right.closeSubpath()
    return left, right


def paint_icon(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(size / 512, size / 512)
    grad = QLinearGradient(0, 20, 0, 492)
    grad.setColorAt(0.0, QColor("#a678f5"))
    grad.setColorAt(1.0, QColor("#5a1fc4"))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawEllipse(QRectF(12, 12, 488, 488))
    white = QColor("#ffffff")
    p.setBrush(white)
    p.drawPath(_stem())
    p.drawPath(_curl())
    # purple gap around the book so that it sits in front of the stem
    gap = QPen(grad, 26 if size >= 32 else 34, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    left, right = _book()
    for part in (left, right):
        p.strokePath(part, gap)
    p.setPen(Qt.NoPen)
    for part in (left, right):
        p.setBrush(white)
        p.drawPath(part)
    p.setPen(QPen(grad, 12 if size >= 48 else 18, Qt.SolidLine, Qt.RoundCap))   # the spine
    p.drawLine(QPointF(256, 252), QPointF(256, 318))
    if size >= 48:                                                             # lines of text
        p.setPen(QPen(grad, 9, Qt.SolidLine, Qt.RoundCap))
        for y in (246, 270):
            for sx in (-1, 1):
                line = QPainterPath(QPointF(256 + sx * 34, y + 10))
                line.quadTo(QPointF(256 + sx * 78, y - 12), QPointF(256 + sx * 124, y - 6))
                p.strokePath(line, p.pen())
    p.end()
    return pm


def app_icon() -> QIcon:
    ic = QIcon()
    for sz in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        ic.addPixmap(paint_icon(sz))
    return ic
