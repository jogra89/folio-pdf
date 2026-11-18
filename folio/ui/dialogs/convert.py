"""Export, Create PDF and Compress dialogs."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QRadioButton, QSpinBox, QVBoxLayout)

from folio.core.convert import tools
from folio.core.convert.create import creatable
from folio.core.optimize import PRESETS
from folio.ui import icons
from folio.ui.dialogs.pages import PageRangeEdit
from folio.util import human_size, unique_path

EXPORT_INFO = {
    "docx": ("Word document", "*.docx", "Editable Word file that keeps the layout (paragraphs, tables, images)."),
    "xlsx": ("Excel workbook", "*.xlsx", "Tables become worksheets; numbers become real numbers."),
    "pptx": ("PowerPoint presentation", "*.pptx", "One slide per page, with editable text boxes."),
    "png": ("Images", "*.png", "Each page becomes an image."),
    "txt": ("Plain text", "*.txt", "All text, page by page."),
    "html": ("Web page", "*.html", "A single HTML file with the text and images."),
    "md": ("Markdown", "*.md", "Headings, lists and tables as Markdown (layout analysis)."),
    "json": ("Structured text (JSON)", "*.json", "Text with fonts, sizes and positions — for developers."),
    "pdfa": ("PDF/A (archival)", "*.pdf", "Long-term archiving standard (PDF/A-2b), via Ghostscript."),
    "images": ("Embedded images", "*.png", "Saves the pictures inside the PDF at their original quality."),
}


class ExportDialog(QDialog):
    def __init__(self, fmt: str, pdfdoc, current: int, selected: list[int], settings, parent=None):
        super().__init__(parent)
        self.fmt = fmt
        self.settings = settings
        title, pattern, desc = EXPORT_INFO[fmt]
        self.setWindowTitle(f"Export to {title}")
        self.resize(560, 0)
        lay = QVBoxLayout(self)
        d = QLabel(desc)
        d.setProperty("dim", True)
        d.setWordWrap(True)
        lay.addWidget(d)
        form = QFormLayout()
        self.all_pages = QCheckBox("All pages")
        self.all_pages.setChecked(True)
        self.range = PageRangeEdit(pdfdoc.page_count, current, selected)
        self.range.setEnabled(False)
        self.all_pages.toggled.connect(lambda on: self.range.setEnabled(not on))
        form.addRow("Pages:", self.all_pages)
        form.addRow("", self.range)
        self.opts = {}
        if fmt == "png":
            self.img_fmt = QComboBox()
            for label, val in (("PNG (lossless)", "png"), ("JPEG (small)", "jpg"), ("TIFF (one multi-page file)", "tiff"),
                               ("WebP", "webp")):
                self.img_fmt.addItem(label, val)
            self.dpi = QComboBox()
            for v in (72, 96, 150, 200, 300, 600):
                self.dpi.addItem(f"{v} dpi", v)
            self.dpi.setCurrentIndex(2)
            self.quality = QSpinBox()
            self.quality.setRange(10, 100)
            self.quality.setValue(90)
            self.gray = QCheckBox("Grayscale")
            form.addRow("Format:", self.img_fmt)
            form.addRow("Resolution:", self.dpi)
            form.addRow("JPEG/WebP quality:", self.quality)
            form.addRow("", self.gray)
            self.img_fmt.currentIndexChanged.connect(self._suggest_name)
        elif fmt == "pptx":
            self.editable = QCheckBox("Editable text boxes (otherwise slides are pictures)")
            self.editable.setChecked(True)
            form.addRow("", self.editable)
        elif fmt == "xlsx":
            self.include_text = QCheckBox("Also export text outside tables")
            form.addRow("", self.include_text)
        elif fmt == "txt":
            self.layout_order = QCheckBox("Sort text in natural reading order (top-left to bottom-right)")
            form.addRow("", self.layout_order)
        elif fmt == "pdfa":
            if not tools.ghostscript():
                warn = QLabel("Ghostscript is not installed, so PDF/A conversion is unavailable.")
                warn.setStyleSheet("color: #d92d20;")
                form.addRow("", warn)
        lay.addLayout(form)
        out = QHBoxLayout()
        self.output = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        out.addWidget(QLabel("Save as:"))
        out.addWidget(self.output, 1)
        out.addWidget(browse)
        lay.addLayout(out)
        self.open_after = QCheckBox("Open the result when done")
        self.open_after.setChecked(True)
        lay.addWidget(self.open_after)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Export")
        bb.button(QDialogButtonBox.Ok).setProperty("accent", True)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._stem = Path(pdfdoc.path or pdfdoc.display_name).stem
        self._folder = os.path.dirname(pdfdoc.path) if pdfdoc.path else settings.get("last_dir", os.path.expanduser("~"))
        self._suggest_name()

    def actual_format(self) -> str:
        return self.img_fmt.currentData() if self.fmt == "png" else self.fmt

    def _ext(self) -> str:
        f = self.actual_format()
        return {"pdfa": "pdf", "images": "png", "jpg": "jpg"}.get(f, f)

    def _suggest_name(self) -> None:
        suffix = " (PDF-A)" if self.fmt == "pdfa" else ""
        name = f"{self._stem}{suffix}.{self._ext()}"
        if self.fmt == "images":
            name = os.path.join(f"{self._stem} images", f"{self._stem}.png")
        elif self.fmt == "png" and self.actual_format() != "tiff":
            name = os.path.join(f"{self._stem} pages", f"{self._stem}.{self._ext()}")
        self.output.setText(str(unique_path(os.path.join(self._folder, name))) if self.fmt not in ("png", "images")
                            else os.path.join(self._folder, name))

    def _browse(self) -> None:
        ext = self._ext()
        path, _ = QFileDialog.getSaveFileName(self, "Save as", self.output.text(), f"*.{ext}")
        if path:
            self.output.setText(path)

    def _accept(self) -> None:
        if not self.output.text().strip():
            return
        if not self.all_pages.isChecked() and not self.range.is_valid():
            return
        if self.fmt == "pdfa" and not tools.ghostscript():
            return
        self.accept()

    def pages(self) -> list[int] | None:
        return None if self.all_pages.isChecked() else self.range.pages()

    def options(self) -> dict:
        if self.fmt == "png":
            return {"dpi": self.dpi.currentData(), "quality": self.quality.value(), "gray": self.gray.isChecked()}
        if self.fmt == "pptx":
            return {"editable": self.editable.isChecked()}
        if self.fmt == "xlsx":
            return {"include_text": self.include_text.isChecked()}
        if self.fmt == "txt":
            return {"layout": self.layout_order.isChecked()}
        return {}


class CreatePdfDialog(QDialog):
    def __init__(self, settings, initial: list[str] | None = None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Create PDF")
        self.resize(640, 560)
        lay = QVBoxLayout(self)
        hint = QLabel("Word, Excel, PowerPoint, images, web pages (HTML or a URL), text, XPS, EPUB…  "
                      "Drop files here or add them below. Drag to reorder.")
        hint.setWordWrap(True)
        hint.setProperty("dim", True)
        lay.addWidget(hint)
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setDragDropMode(QAbstractItemView.InternalMove)
        lay.addWidget(self.files, 1)
        row = QHBoxLayout()
        for text, icon, slot in (("Add files…", "file-plus-outline", self._add_files),
                                 ("Add web page…", "link-variant", self._add_url),
                                 ("Remove", "trash-can-outline", self._remove)):
            b = QPushButton(icons.icon(icon), text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        opts = QGroupBox("Options")
        f = QFormLayout(opts)
        self.combine = QCheckBox("Combine everything into one PDF")
        self.combine.setChecked(True)
        f.addRow("", self.combine)
        self.paper = QComboBox()
        for label, val in (("Image size", "fit"), ("A4", "A4"), ("Letter", "Letter"), ("A3", "A3"), ("A5", "A5")):
            self.paper.addItem(label, val)
        self.margin = QSpinBox()
        self.margin.setRange(0, 50)
        self.margin.setSuffix(" mm")
        f.addRow("Page size for images:", self.paper)
        f.addRow("Image margins:", self.margin)
        engines = []
        if any(tools.ms_office(a) for a in ("Word", "Excel", "PowerPoint")):
            engines.append("Microsoft Office")
        if tools.libreoffice():
            engines.append("LibreOffice")
        f.addRow("Office documents via:", QLabel(", then ".join(engines) or "not available (install Office or LibreOffice)"))
        lay.addWidget(opts)
        out = QHBoxLayout()
        out.addWidget(QLabel("Save as:"))
        self.output = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        out.addWidget(self.output, 1)
        out.addWidget(browse)
        lay.addLayout(out)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Create")
        bb.button(QDialogButtonBox.Ok).setProperty("accent", True)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.setAcceptDrops(True)
        if initial:
            self.add_paths(initial)

    def add_paths(self, paths) -> None:
        for p in paths:
            if creatable(p):
                label = p if p.lower().startswith("http") else os.path.basename(p)
                it = QListWidgetItem(icons.icon("link-variant" if p.startswith("http") else "file-outline"), label)
                it.setData(Qt.UserRole, p)
                it.setToolTip(p)
                self.files.addItem(it)
        if not self.output.text() and self.files.count():
            first = self.files.item(0).data(Qt.UserRole)
            folder = self.settings.get("last_dir", os.path.expanduser("~")) if first.startswith("http") \
                else os.path.dirname(first)
            stem = "Web page" if first.startswith("http") else Path(first).stem
            self.output.setText(str(unique_path(os.path.join(folder, stem + ".pdf"))))

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", self.settings.get("last_dir", ""), "All files (*)")
        if paths:
            self.settings.set("last_dir", os.path.dirname(paths[0]))
            self.add_paths(paths)

    def _add_url(self) -> None:
        url, ok = QInputDialog.getText(self, "Web page", "Address (https://…):")
        if ok and url.strip():
            u = url.strip()
            self.add_paths([u if u.startswith(("http://", "https://")) else "https://" + u])

    def _remove(self) -> None:
        for it in self.files.selectedItems():
            self.files.takeItem(self.files.row(it))

    def _browse(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save PDF as", self.output.text(), "PDF files (*.pdf)")
        if path:
            self.output.setText(path if path.lower().endswith(".pdf") else path + ".pdf")

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        self.add_paths([u.toLocalFile() if u.isLocalFile() else u.toString() for u in ev.mimeData().urls()])

    def paths(self) -> list[str]:
        return [self.files.item(i).data(Qt.UserRole) for i in range(self.files.count())]

    def options(self) -> dict:
        return {"paper": self.paper.currentData(), "margin_mm": float(self.margin.value())}

    def _accept(self) -> None:
        if self.files.count() and self.output.text().strip():
            self.accept()


class CompressDialog(QDialog):
    def __init__(self, pdfdoc, size: int | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Compress PDF")
        self.resize(520, 0)
        lay = QVBoxLayout(self)
        if size:
            info = QLabel(f"Current size: {human_size(size)}")
            info.setProperty("subheading", True)
            lay.addWidget(info)
        box = QGroupBox("Quality")
        bl = QVBoxLayout(box)
        self.group = QButtonGroup(self)
        self.rb = {}
        for key, p in PRESETS.items():
            rb = QRadioButton(p["label"])
            self.group.addButton(rb)
            self.rb[key] = rb
            bl.addWidget(rb)
        self.rb["ebook"].setChecked(True)
        lay.addWidget(box)
        f = QFormLayout()
        self.engine = QComboBox()
        self.engine.addItem("Automatic (best result)", "auto")
        self.engine.addItem("Folio (keeps everything: forms, links, bookmarks)", "folio")
        if tools.ghostscript():
            self.engine.addItem("Ghostscript", "ghostscript")
        self.gray = QCheckBox("Convert to grayscale")
        self.strip = QCheckBox("Remove document information (author, title…)")
        f.addRow("Engine:", self.engine)
        f.addRow("", self.gray)
        f.addRow("", self.strip)
        lay.addLayout(f)
        out = QGroupBox("Result")
        ol = QVBoxLayout(out)
        self.rb_replace = QRadioButton("Replace this document's content (you can undo it)")
        self.rb_new = QRadioButton("Save as a new file")
        self.rb_replace.setChecked(True)
        ol.addWidget(self.rb_replace)
        ol.addWidget(self.rb_new)
        lay.addWidget(out)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Compress")
        bb.button(QDialogButtonBox.Ok).setProperty("accent", True)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def options(self) -> dict:
        preset = next(k for k, rb in self.rb.items() if rb.isChecked())
        return {"preset": preset, "engine": self.engine.currentData(), "gray": self.gray.isChecked(),
                "strip_metadata": self.strip.isChecked()}
