"""Split Document dialog with a live preview of the files that will be created."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QGridLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
                               QPushButton, QRadioButton, QSpinBox, QVBoxLayout)

from folio.core.split import output_name, plan_split


class SplitDialog(QDialog):
    def __init__(self, pdfdoc, parent=None, every_default: int = 1):
        super().__init__(parent)
        self.pdfdoc = pdfdoc
        doc = pdfdoc.doc
        n = doc.page_count
        self.setWindowTitle(f"Split “{pdfdoc.display_name}”")
        self.resize(760, 560)
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        lay.addLayout(left, 3)
        box = QGroupBox("Split by")
        g = QGridLayout(box)
        self.group = QButtonGroup(self)
        self.rb = {}

        def add(key: str, text: str, row: int, widget=None):
            rb = QRadioButton(text)
            self.group.addButton(rb)
            self.rb[key] = rb
            g.addWidget(rb, row, 0)
            if widget is not None:
                g.addWidget(widget, row, 1)
            rb.toggled.connect(lambda _on: self._schedule())

        self.every = QSpinBox()
        self.every.setRange(1, max(1, n))
        self.every.setValue(max(1, min(every_default, n)))
        self.every.setSuffix(" pages")
        add("every", "Every", 0, self.every)
        self.ranges = QPlainTextEdit()
        self.ranges.setPlaceholderText("One output file per line, e.g.\n1-3\n4-10, 12\n13-")
        self.ranges.setFixedHeight(76)
        add("ranges", "Page ranges", 1, self.ranges)
        self.level = QSpinBox()
        self.level.setRange(1, 6)
        self.level.setPrefix("level ")
        has_toc = bool(doc.get_toc())
        add("bookmarks", "Bookmarks", 2, self.level)
        self.rb["bookmarks"].setEnabled(has_toc)
        self.level.setEnabled(has_toc)
        self.size = QDoubleSpinBox()
        self.size.setRange(0.1, 10000)
        self.size.setValue(10)
        self.size.setSuffix(" MB max")
        add("size", "File size", 3, self.size)
        add("blank", "Blank pages (scan separator sheets)", 4)
        add("oddeven", "Odd and even pages", 5)
        add("single", "Every single page", 6)
        left.addWidget(box)
        out = QGroupBox("Output")
        og = QGridLayout(out)
        og.addWidget(QLabel("Folder:"), 0, 0)
        default_dir = os.path.dirname(pdfdoc.path) if pdfdoc.path else os.path.expanduser("~")
        self.folder = QLineEdit(default_dir)
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse)
        og.addWidget(self.folder, 0, 1)
        og.addWidget(b, 0, 2)
        og.addWidget(QLabel("File names:"), 1, 0)
        self.pattern = QLineEdit("")
        self.pattern.setPlaceholderText("automatic")
        self.pattern.setToolTip("Tokens: {name} original name, {n} part number, {label} bookmark title or "
                                "range, {start} / {end} first and last page")
        og.addWidget(self.pattern, 1, 1, 1, 2)
        left.addWidget(out)
        left.addStretch(1)
        right = QVBoxLayout()
        lay.addLayout(right, 2)
        right.addWidget(QLabel("Preview"))
        self.preview = QListWidget()
        right.addWidget(self.preview, 1)
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        self.status.setWordWrap(True)
        right.addWidget(self.status)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setText("Split")
        self.ok.setProperty("accent", True)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        right.addWidget(bb)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._update_preview)
        for w in (self.every, self.level, self.size):
            w.valueChanged.connect(self._schedule)
        self.ranges.textChanged.connect(self._schedule)
        self.pattern.textChanged.connect(self._schedule)
        (self.rb["bookmarks"] if has_toc else self.rb["every"]).setChecked(True)

    def mode(self) -> str:
        for k, rb in self.rb.items():
            if rb.isChecked():
                return k
        return "every"

    def params(self) -> dict:
        return {"mode": self.mode(), "every": self.every.value(), "ranges": self.ranges.toPlainText(),
                "level": self.level.value(), "max_mb": self.size.value(),
                "pattern": self.pattern.text().strip() or None, "output_dir": self.folder.text().strip()}

    def _schedule(self, *_):
        self._timer.start()

    def _update_preview(self) -> None:
        self.preview.clear()
        mode = self.mode()
        if mode in ("size", "blank"):
            self.status.setText("The exact split is computed when you click Split.")
            self.ok.setEnabled(True)
            return
        try:
            p = self.params()
            parts = plan_split(self.pdfdoc.doc, mode, every=p["every"], ranges=p["ranges"], level=p["level"])
        except Exception as e:
            self.status.setText(str(e))
            self.ok.setEnabled(False)
            return
        stem = Path(self.pdfdoc.path or self.pdfdoc.display_name).stem
        pattern = self.pattern.text().strip() or ("{name} - {label}" if mode == "bookmarks" else "{name}_part{n}")
        for i, (label, pages) in enumerate(parts[:500]):
            try:
                name = output_name(pattern, stem, i, len(parts), label, pages)
            except (KeyError, IndexError, ValueError):
                self.status.setText("Unknown token in the file name pattern")
                self.ok.setEnabled(False)
                return
            span = f"p. {pages[0] + 1}" if len(pages) == 1 else f"{len(pages)} pages"
            self.preview.addItem(f"{name}.pdf   —   {span}")
        more = f" (showing 500)" if len(parts) > 500 else ""
        self.status.setText(f"{len(parts)} files will be created{more}.")
        self.ok.setEnabled(bool(parts))

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.folder.text())
        if d:
            self.folder.setText(d)
