"""Watermark and Header & Footer / page numbers / Bates numbering dialogs, with a live preview."""
from __future__ import annotations

import os

import pymupdf as fitz
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QMenu, QPushButton, QRadioButton, QSlider, QSpinBox, QToolButton, QVBoxLayout)

from folio.core import stamping as S
from folio.ui.dialogs.pages import PageRangeEdit, _buttons

FAMILIES = [("Sans serif", "sans"), ("Sans serif bold", "sans-bold"), ("Serif", "serif"),
            ("Serif bold", "serif-bold"), ("Monospace", "mono")]
TOKENS = [("Page number", "<<page>>"), ("Total pages", "<<pages>>"), ("Page label", "<<label>>"),
          ("Date (dd/mm/yyyy)", "<<date>>"), ("Date (ISO)", "<<iso_date>>"), ("File name", "<<file>>"),
          ("Bates number", "<<bates>>")]
SLOTS = [("top-left", "Header left"), ("top-center", "Header centre"), ("top-right", "Header right"),
         ("bottom-left", "Footer left"), ("bottom-center", "Footer centre"), ("bottom-right", "Footer right")]
MM = 72 / 25.4


class ColorButton(QToolButton):
    def __init__(self, color=(0, 0, 0), parent=None):
        super().__init__(parent)
        self.color = tuple(color)
        self.clicked.connect(self._pick)
        self._paint()

    def _paint(self) -> None:
        pm = QPixmap(28, 16)
        pm.fill(QColor.fromRgbF(*self.color))
        self.setIcon(QIcon(pm))

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor.fromRgbF(*self.color), self, "Colour")
        if c.isValid():
            self.color = (c.redF(), c.greenF(), c.blueF())
            self._paint()
            self.clicked_color()

    def clicked_color(self) -> None:  # replaced by the owning dialog
        pass


def page_preview(doc: fitz.Document, pno: int, apply, max_w: int = 300, max_h: int = 400) -> QPixmap:
    """Render page pno of a throw-away copy after apply(copy_doc) changed it."""
    tmp = fitz.open()
    tmp.insert_pdf(doc, from_page=pno, to_page=pno)
    try:
        apply(tmp)
    except Exception:  # half-typed settings: show the page as it is
        pass
    page = tmp[0]
    z = min(max_w / page.rect.width, max_h / page.rect.height)
    pm = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
    img = QImage(pm.samples, pm.width, pm.height, pm.stride, QImage.Format_RGB888).copy()
    tmp.close()
    return QPixmap.fromImage(img)


class _PreviewDialog(QDialog):
    """Two columns: settings on the left, a preview of the current page on the right."""

    def __init__(self, pdfdoc, current: int, selected, title: str, ok_text: str, parent=None):
        super().__init__(parent)
        self.pdfdoc = pdfdoc
        self.current = current
        self.setWindowTitle(title)
        self.resize(820, 600)
        outer = QHBoxLayout(self)
        self.left = QVBoxLayout()
        outer.addLayout(self.left, 3)
        right = QVBoxLayout()
        outer.addLayout(right, 2)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(300, 400)
        self.preview.setStyleSheet("background: rgba(127,127,127,0.12); border-radius: 6px;")
        right.addWidget(self.preview, 1)
        self.preview_note = QLabel(f"Preview of page {pdfdoc.page_label(current)}")
        self.preview_note.setProperty("dim", True)
        self.preview_note.setAlignment(Qt.AlignCenter)
        right.addWidget(self.preview_note)
        self.scope = QGroupBox("Pages")
        sl = QVBoxLayout(self.scope)
        self.pages = PageRangeEdit(pdfdoc.page_count, current, selected)
        self.pages.edit.setText("all")
        self.pages.changed.connect(self._valid)
        sl.addWidget(self.pages)
        self.bb = _buttons(self, ok_text)
        right.addWidget(self.bb)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._update_preview)

    def schedule(self, *_):
        self._timer.start()

    def _valid(self) -> None:
        from PySide6.QtWidgets import QDialogButtonBox
        self.bb.button(QDialogButtonBox.Ok).setEnabled(self.pages.is_valid() and self.is_ready())

    def is_ready(self) -> bool:
        return True

    def apply_to(self, doc: fitz.Document, pages) -> int:
        raise NotImplementedError

    def _update_preview(self) -> None:
        if self.pdfdoc.doc.is_closed:
            return
        self._valid()
        pm = page_preview(self.pdfdoc.doc, self.current, lambda d: self.apply_to(d, [0], preview=True),
                          max(260, self.preview.width() - 16), max(340, self.preview.height() - 16))
        self.preview.setPixmap(pm)

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self.schedule()


class WatermarkDialog(_PreviewDialog):
    def __init__(self, pdfdoc, current: int = 0, selected=None, parent=None, settings=None):
        super().__init__(pdfdoc, current, selected, "Add watermark", "Add watermark", parent)
        st = settings or {}
        src = QGroupBox("Watermark")
        g = QGridLayout(src)
        self.is_text = QRadioButton("Text")
        self.is_image = QRadioButton("Image")
        grp = QButtonGroup(self)
        grp.addButton(self.is_text)
        grp.addButton(self.is_image)
        self.text = QLineEdit(st.get("text", "CONFIDENTIAL"))
        self.image = QLineEdit(st.get("image", ""))
        self.image.setPlaceholderText("PNG or JPEG file")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        g.addWidget(self.is_text, 0, 0)
        g.addWidget(self.text, 0, 1, 1, 2)
        g.addWidget(self.is_image, 1, 0)
        g.addWidget(self.image, 1, 1)
        g.addWidget(browse, 1, 2)
        self.is_text.setChecked(True)
        self.left.addWidget(src)
        look = QGroupBox("Appearance")
        f = QFormLayout(look)
        row = QHBoxLayout()
        self.family = QComboBox()
        for label, key in FAMILIES:
            self.family.addItem(label, key)
        self.family.setCurrentIndex(max(0, self.family.findData(st.get("family", "sans-bold"))))
        self.size = QSpinBox()
        self.size.setRange(6, 400)
        self.size.setSuffix(" pt")
        self.size.setValue(int(st.get("size", 60)))
        self.color = ColorButton(st.get("color", (0.75, 0.1, 0.1)))
        self.color.clicked_color = self.schedule
        row.addWidget(self.family, 1)
        row.addWidget(self.size)
        row.addWidget(self.color)
        f.addRow("Font:", row)
        self.scale = QSpinBox()
        self.scale.setRange(5, 100)
        self.scale.setSuffix(" % of page width")
        self.scale.setValue(int(st.get("scale", 50)))
        f.addRow("Image size:", self.scale)
        self.angle = QSpinBox()
        self.angle.setRange(-180, 180)
        self.angle.setSuffix("°")
        self.angle.setValue(int(st.get("angle", 45)))
        f.addRow("Rotation:", self.angle)
        orow = QHBoxLayout()
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(5, 100)
        self.opacity.setValue(int(st.get("opacity", 30)))
        self.op_label = QLabel()
        self.opacity.valueChanged.connect(lambda v: self.op_label.setText(f"{v}%"))
        self.op_label.setText(f"{self.opacity.value()}%")
        orow.addWidget(self.opacity, 1)
        orow.addWidget(self.op_label)
        f.addRow("Opacity:", orow)
        self.position = QComboBox()
        for label, key in (("Centre", "center"), ("Top", "top"), ("Bottom", "bottom"), ("Tiled", "tile")):
            self.position.addItem(label, key)
        self.position.setCurrentIndex(max(0, self.position.findData(st.get("position", "center"))))
        f.addRow("Position:", self.position)
        self.behind = QCheckBox("Behind the page content")
        self.behind.setChecked(bool(st.get("behind", False)))
        f.addRow("", self.behind)
        self.left.addWidget(look)
        self.left.addWidget(self.scope)
        self.left.addStretch(1)
        for w in (self.text, self.image):
            w.textChanged.connect(self.schedule)
        for w in (self.size, self.scale, self.angle, self.opacity):
            w.valueChanged.connect(self.schedule)
        for w in (self.family, self.position):
            w.currentIndexChanged.connect(self.schedule)
        for w in (self.is_text, self.is_image, self.behind):
            w.toggled.connect(self.schedule)
        if st.get("mode") == "image" and self.image.text():
            self.is_image.setChecked(True)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Watermark image", os.path.dirname(self.image.text()),
                                              "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)")
        if path:
            self.image.setText(path)
            self.is_image.setChecked(True)

    def is_ready(self) -> bool:
        if self.is_image.isChecked():
            return os.path.isfile(self.image.text())
        return bool(self.text.text().strip())

    def params(self) -> dict:
        image = self.image.text() if self.is_image.isChecked() and os.path.isfile(self.image.text()) else None
        return {"text": self.text.text(), "image": image, "size": self.size.value(), "color": self.color.color,
                "opacity": self.opacity.value() / 100, "angle": self.angle.value(),
                "family": self.family.currentData(), "behind": self.behind.isChecked(),
                "position": self.position.currentData(), "scale": self.scale.value() / 100}

    def settings(self) -> dict:
        p = self.params()
        return {"text": p["text"], "image": self.image.text(), "mode": "image" if p["image"] else "text",
                "size": p["size"], "color": list(p["color"]), "opacity": self.opacity.value(), "angle": p["angle"],
                "family": p["family"], "behind": p["behind"], "position": p["position"],
                "scale": self.scale.value()}

    def apply_to(self, doc: fitz.Document, pages, preview: bool = False) -> int:
        if not self.is_ready():
            return 0
        return S.add_watermark(doc, pages=pages, **self.params())


class _SlotEdit(QLineEdit):
    def __init__(self, dialog, parent=None):
        super().__init__(parent)
        self._dialog = dialog

    def focusInEvent(self, ev) -> None:
        super().focusInEvent(ev)
        self._dialog._last_edit = self


class HeaderFooterDialog(_PreviewDialog):
    """Headers & footers with tokens; presets for page numbers and Bates numbering."""

    def __init__(self, pdfdoc, current: int = 0, selected=None, parent=None, preset: str = "header",
                 settings=None):
        titles = {"header": ("Add header & footer", "Add"), "numbers": ("Add page numbers", "Add numbers"),
                  "bates": ("Add Bates numbering", "Add Bates numbers")}
        super().__init__(pdfdoc, current, selected, *titles.get(preset, titles["header"]), parent=parent)
        st = dict(settings or {})
        box = QGroupBox("Text  (tokens like <<page>> are replaced on each page)")
        g = QGridLayout(box)
        self.slots: dict[str, QLineEdit] = {}
        self._last_edit: QLineEdit | None = None
        for i, (key, label) in enumerate(SLOTS):
            e = _SlotEdit(self)
            e.setPlaceholderText(label)
            e.textChanged.connect(self.schedule)
            self.slots[key] = e
            g.addWidget(e, i // 3, i % 3)
        tok = QToolButton()
        tok.setText("Insert  ▾")
        tok.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(tok)
        for label, token in TOKENS:
            menu.addAction(f"{label}   {token}", lambda t=token: self._insert(t))
        tok.setMenu(menu)
        g.addWidget(tok, 2, 0, 1, 1, Qt.AlignLeft)
        self.left.addWidget(box)
        look = QGroupBox("Appearance")
        f = QFormLayout(look)
        row = QHBoxLayout()
        self.family = QComboBox()
        for label, key in FAMILIES:
            self.family.addItem(label, key)
        self.family.setCurrentIndex(max(0, self.family.findData(st.get("family", "sans"))))
        self.size = QDoubleSpinBox()
        self.size.setRange(4, 72)
        self.size.setDecimals(1)
        self.size.setSuffix(" pt")
        self.size.setValue(float(st.get("size", 10)))
        self.color = ColorButton(st.get("color", (0, 0, 0)))
        self.color.clicked_color = self.schedule
        row.addWidget(self.family, 1)
        row.addWidget(self.size)
        row.addWidget(self.color)
        f.addRow("Font:", row)
        self.margin = QDoubleSpinBox()
        self.margin.setRange(0, 100)
        self.margin.setSuffix(" mm")
        self.margin.setValue(float(st.get("margin_mm", 10)))
        f.addRow("Distance from edge:", self.margin)
        self.left.addWidget(look)
        bates = QGroupBox("Bates numbering")
        bg = QGridLayout(bates)
        self.prefix = QLineEdit(st.get("bates_prefix", ""))
        self.prefix.setPlaceholderText("Prefix, e.g. ACME-")
        self.start = QSpinBox()
        self.start.setRange(0, 999_999_999)
        self.start.setValue(int(st.get("bates_start", 1)))
        self.digits = QSpinBox()
        self.digits.setRange(1, 12)
        self.digits.setValue(int(st.get("bates_digits", 6)))
        self.digits.setSuffix(" digits")
        self.suffix = QLineEdit(st.get("bates_suffix", ""))
        self.suffix.setPlaceholderText("Suffix")
        bg.addWidget(QLabel("Prefix"), 0, 0)
        bg.addWidget(self.prefix, 0, 1)
        bg.addWidget(QLabel("Start at"), 0, 2)
        bg.addWidget(self.start, 0, 3)
        bg.addWidget(QLabel("Suffix"), 1, 0)
        bg.addWidget(self.suffix, 1, 1)
        bg.addWidget(self.digits, 1, 3)
        self.left.addWidget(bates)
        self.left.addWidget(self.scope)
        self.skip_first = QCheckBox("Skip the first page (cover)")
        self.left.addWidget(self.skip_first)
        self.left.addStretch(1)
        for w in (self.prefix, self.suffix):
            w.textChanged.connect(self.schedule)
        for w in (self.size, self.margin, self.start, self.digits):
            w.valueChanged.connect(self.schedule)
        self.family.currentIndexChanged.connect(self.schedule)
        self.skip_first.toggled.connect(self.schedule)
        presets = {"numbers": {"bottom-center": "Page <<page>> of <<pages>>"},
                   "bates": {"bottom-right": "<<bates>>"}}
        initial = presets.get(preset) or st.get("slots") or {"bottom-center": "Page <<page>> of <<pages>>"}
        for key, text in initial.items():
            if key in self.slots:
                self.slots[key].setText(text)
        bates.setVisible(preset == "bates" or any("<<bates>>" in t for t in initial.values()))
        self._bates_box = bates

    def _insert(self, token: str) -> None:
        e = self._last_edit or self.slots["bottom-center"]
        e.insert(token)
        e.setFocus()
        if token == "<<bates>>":
            self._bates_box.setVisible(True)

    def is_ready(self) -> bool:
        return any(e.text().strip() for e in self.slots.values())

    def params(self) -> dict:
        return {"slots": {k: e.text() for k, e in self.slots.items() if e.text().strip()},
                "size": self.size.value(), "color": self.color.color, "family": self.family.currentData(),
                "margin": self.margin.value() * MM, "bates_prefix": self.prefix.text(),
                "bates_start": self.start.value(), "bates_digits": self.digits.value(),
                "bates_suffix": self.suffix.text(), "skip_first": self.skip_first.isChecked()}

    def settings(self) -> dict:
        p = self.params()
        p["color"] = list(p["color"])
        p["margin_mm"] = self.margin.value()
        p.pop("margin")
        return p

    def apply_to(self, doc: fitz.Document, pages, preview: bool = False) -> int:
        if not self.is_ready():
            return 0
        p = self.params()
        name = os.path.basename(self.pdfdoc.path or self.pdfdoc.display_name)
        if preview:
            # the preview copy has only the current page: show its real number, total and Bates number
            sel = self.pages.pages() if self.pages.is_valid() else [self.current]
            idx = sel.index(self.current) if self.current in sel else 0
            if self.current not in sel or (p["skip_first"] and idx == 0):
                return 0
            p["skip_first"] = False
            p["bates_start"] = p["bates_start"] + idx - (1 if self.skip_first.isChecked() else 0)
            slots = {k: v.replace("<<page>>", str(self.current + 1))
                      .replace("<<pages>>", str(self.pdfdoc.page_count))
                      .replace("<<label>>", self.pdfdoc.page_label(self.current))
                     for k, v in p.pop("slots").items()}
            return S.add_header_footer(doc, slots, pages=[0], filename=name, **p)
        return S.add_header_footer(doc, p.pop("slots"), pages=pages, filename=name, **p)
