"""Small page dialogs: page-range input, rotate, delete, insert, extract."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QRadioButton, QSpinBox, QVBoxLayout, QWidget)

from folio.core.pages import PAPER_SIZES
from folio.util import PageRangeError, format_page_ranges, parse_page_ranges


class PageRangeEdit(QWidget):
    """Line edit for page ranges with quick presets and live validation."""
    changed = Signal()

    def __init__(self, page_count: int, current: int = 0, selected: list[int] | None = None, parent=None):
        super().__init__(parent)
        self.page_count = page_count
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(f"e.g. 1-3, 5, 8-   (1–{page_count})")
        lay.addWidget(self.edit)
        row = QHBoxLayout()
        row.setSpacing(4)
        presets = [("All", "all"), ("Current", str(current + 1)), ("Odd", "odd"), ("Even", "even")]
        if selected and len(selected) > 1:
            presets.insert(1, ("Selected", format_page_ranges(selected)))
        for text, value in presets:
            b = QPushButton(text)
            b.setFlat(True)
            b.setStyleSheet("padding: 2px 8px;")
            b.clicked.connect(lambda _c=False, v=value: self.edit.setText(v))
            row.addWidget(b)
        row.addStretch(1)
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        row.addWidget(self.status)
        lay.addLayout(row)
        self.edit.textChanged.connect(self._validate)
        default = format_page_ranges(selected) if selected else str(current + 1)
        self.edit.setText(default)

    def _validate(self) -> None:
        try:
            pages = parse_page_ranges(self.edit.text(), self.page_count)
            self.status.setText(f"{len(pages)} page{'s' if len(pages) != 1 else ''}")
            self.status.setStyleSheet("")
        except PageRangeError as e:
            self.status.setText(str(e))
            self.status.setStyleSheet("color: #d92d20;")
        self.changed.emit()

    def pages(self) -> list[int]:
        return parse_page_ranges(self.edit.text(), self.page_count)

    def is_valid(self) -> bool:
        try:
            self.pages()
            return True
        except PageRangeError:
            return False


def _buttons(dialog: QDialog, ok_text: str) -> QDialogButtonBox:
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.button(QDialogButtonBox.Ok).setText(ok_text)
    bb.button(QDialogButtonBox.Ok).setProperty("accent", True)
    bb.accepted.connect(dialog.accept)
    bb.rejected.connect(dialog.reject)
    return bb


class RotateDialog(QDialog):
    def __init__(self, page_count: int, current: int, selected: list[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Rotate pages")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.direction = QComboBox()
        self.direction.addItems(["90° clockwise", "90° counterclockwise", "180°"])
        form.addRow("Direction:", self.direction)
        self.range = PageRangeEdit(page_count, current, selected)
        form.addRow("Pages:", self.range)
        self.filter = QComboBox()
        self.filter.addItems(["All pages in range", "Portrait pages only", "Landscape pages only"])
        form.addRow("Apply to:", self.filter)
        lay.addLayout(form)
        lay.addWidget(_buttons(self, "Rotate"))

    def delta(self) -> int:
        return (90, -90, 180)[self.direction.currentIndex()]


class DeleteDialog(QDialog):
    def __init__(self, page_count: int, current: int, selected: list[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Delete pages")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.range = PageRangeEdit(page_count, current, selected)
        form.addRow("Pages to delete:", self.range)
        lay.addLayout(form)
        note = QLabel("You can undo this with Ctrl+Z.")
        note.setProperty("dim", True)
        lay.addWidget(note)
        lay.addWidget(_buttons(self, "Delete"))


class InsertDialog(QDialog):
    """Insert blank pages or pages from a file, before/after a position."""

    def __init__(self, page_count: int, current: int, start_dir: str = "", path: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Insert pages")
        self.page_count = page_count
        self.start_dir = start_dir
        lay = QVBoxLayout(self)
        src = QGroupBox("Insert")
        sl = QVBoxLayout(src)
        self.rb_file = QRadioButton("Pages from a file")
        self.rb_blank = QRadioButton("Blank pages")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_file)
        grp.addButton(self.rb_blank)
        sl.addWidget(self.rb_file)
        frow = QHBoxLayout()
        self.path = QLineEdit(path or "")
        self.path.setPlaceholderText("PDF, image, XPS, EPUB…")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        frow.addWidget(self.path, 1)
        frow.addWidget(browse)
        sl.addLayout(frow)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Pages of that file:"))
        self.src_pages = QLineEdit("all")
        prow.addWidget(self.src_pages, 1)
        sl.addLayout(prow)
        sl.addWidget(self.rb_blank)
        brow = QHBoxLayout()
        self.count = QSpinBox()
        self.count.setRange(1, 999)
        self.count.setValue(1)
        self.size = QComboBox()
        self.size.addItem("Same as current page", None)
        for name, (w, h) in PAPER_SIZES.items():
            self.size.addItem(f"{name} portrait", (w, h))
            self.size.addItem(f"{name} landscape", (h, w))
        brow.addWidget(QLabel("Count:"))
        brow.addWidget(self.count)
        brow.addWidget(QLabel("Size:"))
        brow.addWidget(self.size, 1)
        sl.addLayout(brow)
        lay.addWidget(src)
        pos = QGroupBox("Position")
        pl = QHBoxLayout(pos)
        self.where = QComboBox()
        self.where.addItems(["After", "Before"])
        self.page = QSpinBox()
        self.page.setRange(1, max(1, page_count))
        self.page.setValue(current + 1)
        self.first_last = QComboBox()
        self.first_last.addItems(["page", "first page", "last page"])
        pl.addWidget(self.where)
        pl.addWidget(self.first_last)
        pl.addWidget(self.page)
        pl.addStretch(1)
        self.first_last.currentIndexChanged.connect(lambda i: self.page.setVisible(i == 0))
        lay.addWidget(pos)
        lay.addWidget(_buttons(self, "Insert"))
        (self.rb_file if path else self.rb_blank).setChecked(True)

    def _browse(self) -> None:
        from folio.ui.main_window import OPEN_FILTER
        path, _ = QFileDialog.getOpenFileName(self, "Insert pages from", self.start_dir, OPEN_FILTER)
        if path:
            self.path.setText(path)
            self.rb_file.setChecked(True)

    def position(self) -> int:
        mode = self.first_last.currentIndex()
        if mode == 1:
            ref = 0
        elif mode == 2:
            ref = self.page_count - 1
        else:
            ref = self.page.value() - 1
        return ref + (1 if self.where.currentIndex() == 0 else 0)


class ExtractDialog(QDialog):
    def __init__(self, page_count: int, current: int, selected: list[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Extract pages")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.range = PageRangeEdit(page_count, current, selected)
        form.addRow("Pages:", self.range)
        lay.addLayout(form)
        self.separate = QCheckBox("Extract each page as a separate file")
        self.delete_after = QCheckBox("Delete the pages from this document after extracting")
        self.open_after = QCheckBox("Open the extracted file")
        self.open_after.setChecked(True)
        for cb in (self.separate, self.delete_after, self.open_after):
            lay.addWidget(cb)
        self.separate.toggled.connect(lambda on: self.open_after.setEnabled(not on))
        lay.addWidget(_buttons(self, "Extract"))
