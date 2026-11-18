"""Create a signature or initials: draw, type (handwriting fonts) or import an image."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSlider, QTabWidget, QVBoxLayout, QWidget)

from folio.util import app_data_dir

HANDWRITING = ["Segoe Script", "Lucida Handwriting", "Ink Free", "Brush Script MT", "Freestyle Script",
               "Kristen ITC", "Mistral", "Segoe Print", "Gabriola", "Comic Sans MS"]
INK = {"Black": "#111111", "Blue": "#1a3fbf", "Dark blue": "#0b2a6f"}


def signatures_dir() -> Path:
    d = app_data_dir() / "signatures"
    d.mkdir(parents=True, exist_ok=True)
    return d


def saved_signatures() -> list[Path]:
    return sorted(signatures_dir().glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)


def to_png(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def _rgba(img: QImage):
    import numpy as np
    img = img.convertToFormat(QImage.Format_RGBA8888)
    w, h = img.width(), img.height()
    arr = np.frombuffer(img.constBits(), np.uint8, count=img.sizeInBytes()).reshape(h, img.bytesPerLine())
    return arr[:, : w * 4].reshape(h, w, 4).copy()


def _from_rgba(arr) -> QImage:
    import numpy as np
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    return QImage(arr.data, w, h, w * 4, QImage.Format_RGBA8888).copy()


def crop_alpha(img: QImage, pad: int = 6) -> QImage:
    """Crop to the non-transparent area."""
    import numpy as np
    alpha = _rgba(img)[:, :, 3]
    ys, xs = np.nonzero(alpha > 20)
    if len(xs) == 0:
        return img
    x0, x1 = max(0, xs.min() - pad), min(img.width(), xs.max() + pad)
    y0, y1 = max(0, ys.min() - pad), min(img.height(), ys.max() + pad)
    return img.copy(int(x0), int(y0), int(x1 - x0), int(y1 - y0))


def remove_background(img: QImage, threshold: int = 200) -> QImage:
    """Make light paper transparent (smooth ramp keeps anti-aliased pen edges)."""
    import numpy as np
    arr = _rgba(img).astype(np.float32)
    lum = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    alpha = np.clip((threshold - lum) * 255.0 / max(1.0, threshold - 60.0), 0, 255)
    arr[:, :, 3] = np.minimum(arr[:, :, 3], alpha)
    return _from_rgba(arr.astype(np.uint8))


class SignaturePad(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(520, 200)
        self.strokes: list[list[QPointF]] = []
        self.color = QColor(INK["Black"])
        self.width_px = 3.0
        self.setCursor(Qt.CrossCursor)

    def clear(self) -> None:
        self.strokes = []
        self.update()

    def mousePressEvent(self, ev) -> None:
        self.strokes.append([ev.position()])
        self.update()

    def mouseMoveEvent(self, ev) -> None:
        if self.strokes and ev.buttons() & Qt.LeftButton:
            self.strokes[-1].append(ev.position())
            self.update()

    def _draw(self, p: QPainter, scale: float = 1.0) -> None:
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(self.color, self.width_px * scale, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for s in self.strokes:
            if len(s) == 1:
                p.drawPoint(s[0] * scale)
                continue
            path = QPainterPath(s[0] * scale)
            for i in range(1, len(s) - 1):  # smooth with quadratic midpoints
                mid = (s[i] + s[i + 1]) / 2
                path.quadTo(s[i] * scale, mid * scale)
            path.lineTo(s[-1] * scale)
            p.drawPath(path)

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        p.setPen(QPen(QColor("#c8cad0"), 1, Qt.DashLine))
        y = int(self.height() * 0.72)
        p.drawLine(20, y, self.width() - 20, y)
        self._draw(p)
        p.end()

    def image(self) -> QImage | None:
        if not self.strokes:
            return None
        img = QImage(self.width() * 3, self.height() * 3, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        self._draw(p, 3.0)
        p.end()
        return crop_alpha(img)


class SignatureDialog(QDialog):
    def __init__(self, initials: bool = False, parent=None):
        super().__init__(parent)
        self.kind = "initials" if initials else "signature"
        self.setWindowTitle("Create initials" if initials else "Create signature")
        self.resize(600, 420)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        # draw
        draw = QWidget()
        dl = QVBoxLayout(draw)
        self.pad = SignaturePad()
        dl.addWidget(self.pad, 1)
        row = QHBoxLayout()
        self.ink = QComboBox()
        self.ink.addItems(list(INK))
        self.ink.currentTextChanged.connect(self._ink_changed)
        clear = QPushButton("Clear")
        clear.clicked.connect(self.pad.clear)
        row.addWidget(QLabel("Ink:"))
        row.addWidget(self.ink)
        row.addStretch(1)
        row.addWidget(clear)
        dl.addLayout(row)
        self.tabs.addTab(draw, "Draw")
        # type
        typ = QWidget()
        tl = QVBoxLayout(typ)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Type your name")
        self.font_box = QComboBox()
        fams = set(QFontDatabase.families())
        self.font_box.addItems([f for f in HANDWRITING if f in fams] or ["Segoe UI"])
        self.preview = QLabel()
        self.preview.setMinimumHeight(120)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("background: white; border: 1px solid #ddd; border-radius: 6px;")
        for w in (self.name, self.font_box, self.preview):
            tl.addWidget(w)
        self.name.textChanged.connect(self._update_preview)
        self.font_box.currentTextChanged.connect(self._update_preview)
        self.tabs.addTab(typ, "Type")
        # image
        imgw = QWidget()
        il = QVBoxLayout(imgw)
        b = QPushButton("Choose image…")
        b.clicked.connect(self._choose)
        self.thresh = QSlider(Qt.Horizontal)
        self.thresh.setRange(120, 250)
        self.thresh.setValue(200)
        self.thresh.valueChanged.connect(self._update_image)
        self.img_preview = QLabel("Scan or photo of your signature on white paper")
        self.img_preview.setAlignment(Qt.AlignCenter)
        self.img_preview.setMinimumHeight(140)
        self.img_preview.setStyleSheet("background: white; border: 1px solid #ddd; border-radius: 6px;")
        il.addWidget(b)
        il.addWidget(QLabel("Remove background:"))
        il.addWidget(self.thresh)
        il.addWidget(self.img_preview, 1)
        self.tabs.addTab(imgw, "Image")
        self._src_img: QImage | None = None
        self._img_result: QImage | None = None
        self.save = QCheckBox("Save for next time")
        self.save.setChecked(True)
        lay.addWidget(self.save)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Use")
        bb.button(QDialogButtonBox.Ok).setProperty("accent", True)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.result_png: bytes | None = None

    def _ink_changed(self, name: str) -> None:
        self.pad.color = QColor(INK[name])
        self.pad.update()
        self._update_preview()

    def _typed_image(self) -> QImage | None:
        text = self.name.text().strip()
        if not text:
            return None
        f = QFont(self.font_box.currentText())
        f.setPixelSize(140)
        from PySide6.QtGui import QFontMetrics
        fm = QFontMetrics(f)
        w, h = fm.horizontalAdvance(text) + 60, fm.height() + 40
        img = QImage(w, h, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setFont(f)
        p.setPen(QColor(INK[self.ink.currentText()]))
        p.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, text)
        p.end()
        return crop_alpha(img)

    def _update_preview(self) -> None:
        img = self._typed_image()
        if img is None:
            self.preview.clear()
            return
        from PySide6.QtGui import QPixmap
        self.preview.setPixmap(QPixmap.fromImage(img).scaledToHeight(100, Qt.SmoothTransformation))

    def _choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Signature image", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)")
        if path:
            self._src_img = QImage(path).convertToFormat(QImage.Format_ARGB32)
            self._update_image()

    def _update_image(self) -> None:
        if self._src_img is None:
            return
        img = self._src_img
        if img.width() > 2400:
            img = img.scaledToWidth(2400, Qt.SmoothTransformation)
        self._img_result = crop_alpha(remove_background(img, self.thresh.value()))
        from PySide6.QtGui import QPixmap
        self.img_preview.setPixmap(QPixmap.fromImage(self._img_result).scaledToHeight(120, Qt.SmoothTransformation))

    def _accept(self) -> None:
        idx = self.tabs.currentIndex()
        img = self.pad.image() if idx == 0 else self._typed_image() if idx == 1 else self._img_result
        if img is None:
            return
        self.result_png = to_png(img)
        if self.save.isChecked():
            (signatures_dir() / f"{self.kind}_{int(time.time())}.png").write_bytes(self.result_png)
        self.accept()
