"""OCR dialogs: shared options panel, single document, and batch (multiple files)."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from folio.core.ocr import tessdata
from folio.core.ocr.engines import make_engine
from folio.core.ocr.languages import default_languages, display_name
from folio.ui import icons
from folio.ui.dialogs.pages import PageRangeEdit

COMMON = ["eng", "ell", "deu", "fra", "spa", "ita", "por", "nld", "rus", "tur", "pol", "ara", "chi_sim", "jpn"]
ENGINE_LABELS = {
    "auto": "Automatic (most accurate available)",
    "folio": "Folio AI — most accurate",
    "tesseract": "Tesseract",
    "mupdf": "Built-in Tesseract — no installation needed",
    "windows": "Windows OCR — fastest",
}


class OcrOptions(QWidget):
    """Languages, engine, models, page handling, clean-up and resolution."""
    downloadRequested = Signal(list)

    def __init__(self, settings, show_mode: bool = True, parent=None):
        super().__init__(parent)
        self.settings = settings
        self._engines = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        eng_box = QGroupBox("Engine")
        eg = QGridLayout(eng_box)
        self.engine = QComboBox()
        for eid in ("auto", "folio", "tesseract", "mupdf", "windows"):
            try:
                ok = eid == "auto" or make_engine(eid).available()
            except Exception:
                ok = False
            if ok:
                self.engine.addItem(ENGINE_LABELS[eid], eid)
        eg.addWidget(QLabel("Engine:"), 0, 0)
        eg.addWidget(self.engine, 0, 1, 1, 2)
        self.model = QComboBox()
        self.model.addItem("Best available (uses downloaded best models when present)", "auto")
        self.model.addItem("Installed models", "system")
        self.model.addItem("Best accuracy models (download once)", "best")
        eg.addWidget(QLabel("Models:"), 1, 0)
        eg.addWidget(self.model, 1, 1)
        self.download = QPushButton(icons.icon("download-outline"), "Download best models")
        self.download.clicked.connect(lambda: self.downloadRequested.emit(self.languages()))
        eg.addWidget(self.download, 1, 2)
        self.model_status = QLabel("")
        self.model_status.setProperty("dim", True)
        self.model_status.setWordWrap(True)
        eg.addWidget(self.model_status, 2, 1, 1, 2)
        lay.addWidget(eng_box)

        lang_box = QGroupBox("Document languages")
        ll = QVBoxLayout(lang_box)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter languages…")
        self.filter.textChanged.connect(self._filter)
        ll.addWidget(self.filter)
        self.lang_list = QListWidget()
        self.lang_list.setMinimumHeight(150)
        self.lang_list.itemChanged.connect(lambda _it: self._update_status())
        ll.addWidget(self.lang_list)
        self.lang_summary = QLabel("")
        self.lang_summary.setProperty("dim", True)
        ll.addWidget(self.lang_summary)
        lay.addWidget(lang_box)

        opt_box = QGroupBox("Options")
        og = QGridLayout(opt_box)
        row = 0
        self.mode_group = QButtonGroup(self)
        self.mode = {}
        if show_mode:
            og.addWidget(QLabel("Pages with text:"), row, 0)
            for i, (key, text) in enumerate((("skip", "Skip (OCR scanned pages only)"),
                                             ("redo", "Redo OCR on previously recognised pages"),
                                             ("force", "OCR every page"))):
                rb = QRadioButton(text)
                self.mode_group.addButton(rb)
                self.mode[key] = rb
                og.addWidget(rb, row + i, 1, 1, 2)
            row += 3
        self.autorotate = QCheckBox("Fix page orientation (sideways / upside-down scans)")
        self.deskew = QCheckBox("Straighten tilted scans (deskew)")
        self.clean = QCheckBox("Clean background, shadows and noise before recognition")
        for cb in (self.autorotate, self.deskew, self.clean):
            og.addWidget(cb, row, 0, 1, 3)
            row += 1
        og.addWidget(QLabel("Resolution:"), row, 0)
        self.dpi = QComboBox()
        for label, val in (("Automatic (scan's own resolution)", "auto"), ("200 dpi (faster)", 200),
                           ("300 dpi", 300), ("400 dpi (small text)", 400), ("600 dpi (tiny text)", 600)):
            self.dpi.addItem(label, val)
        og.addWidget(self.dpi, row, 1, 1, 2)
        lay.addWidget(opt_box)

        self._load_settings()
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self.model.currentIndexChanged.connect(lambda _i: self._update_status())
        self._engine_changed()

    # ------------------------------------------------------------- settings
    def _load_settings(self) -> None:
        s = self.settings
        i = self.engine.findData(s.get("ocr/engine", "auto"))
        self.engine.setCurrentIndex(max(0, i))
        self.model.setCurrentIndex(max(0, self.model.findData(s.get("ocr/model", "auto"))))
        if self.mode:
            self.mode.get(s.get("ocr/mode", "skip"), self.mode["skip"]).setChecked(True)
        self.autorotate.setChecked(s.get("ocr/autorotate", True))
        self.deskew.setChecked(s.get("ocr/deskew", True))
        self.clean.setChecked(s.get("ocr/clean", True))
        di = self.dpi.findData(s.get("ocr/dpi", "auto"))
        if di < 0:
            try:
                di = self.dpi.findData(int(s.get("ocr/dpi", 0)))
            except (TypeError, ValueError):
                di = 0
        self.dpi.setCurrentIndex(max(0, di))
        self._saved_langs = s.get_json("ocr/langs", None)

    def save_settings(self) -> None:
        s = self.settings
        o = self.options()
        s.set("ocr/engine", o["engine"])
        s.set("ocr/model", o["model"])
        s.set("ocr/mode", o["mode"])
        s.set("ocr/autorotate", o["autorotate"])
        s.set("ocr/deskew", o["deskew"])
        s.set("ocr/clean", o["clean"])
        s.set("ocr/dpi", o["dpi"])
        s.set_json("ocr/langs", o["langs"])

    # -------------------------------------------------------------- engines
    def engine_id(self) -> str:
        return self.engine.currentData() or "auto"

    def _engine(self):
        eid = self.engine_id()
        if eid not in self._engines:
            try:
                self._engines[eid] = make_engine(eid)
            except Exception:
                self._engines[eid] = None
        return self._engines[eid]

    def _engine_changed(self) -> None:
        eng = self._engine()
        uses_models = eng is not None and eng.id in ("tesseract", "mupdf")
        self.model.setEnabled(uses_models)
        self.download.setEnabled(uses_models)
        self.refresh_languages()

    def refresh_languages(self) -> None:
        eng = self._engine()
        checked = set(self.languages()) or set(self._saved_langs or [])
        langs = eng.languages() if eng else []
        if eng is not None and eng.id in ("tesseract", "mupdf"):
            for kind in ("best", "fast"):
                langs = sorted(set(langs) | {c for c in tessdata.installed_codes(tessdata.model_dir(kind))
                                             if c not in ("osd", "equ") and not c.startswith("script/")})
        if not checked:
            checked = set(default_languages(langs))
        self.lang_list.blockSignals(True)
        self.lang_list.clear()
        order = sorted(langs, key=lambda c: (c not in checked, c not in COMMON,
                                             COMMON.index(c) if c in COMMON else 0, display_name(c)))
        for code in order:
            it = QListWidgetItem(f"{display_name(code)}  ({code})")
            it.setData(Qt.UserRole, code)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if code in checked else Qt.Unchecked)
            self.lang_list.addItem(it)
        self.lang_list.blockSignals(False)
        self._filter(self.filter.text())
        self._update_status()

    def _filter(self, text: str) -> None:
        t = text.lower().strip()
        for i in range(self.lang_list.count()):
            it = self.lang_list.item(i)
            it.setHidden(bool(t) and t not in it.text().lower())

    def languages(self) -> list[str]:
        out = []
        for i in range(self.lang_list.count()):
            it = self.lang_list.item(i)
            if it.checkState() == Qt.Checked:
                out.append(it.data(Qt.UserRole))
        return out

    def _update_status(self) -> None:
        langs = self.languages()
        names = " + ".join(display_name(c) for c in langs) or "none"
        eng = self._engine()
        note = ""
        if eng is not None and eng.id == "windows" and len(langs) > 1:
            note = "  ·  Windows OCR reads one language per page (it picks the best match)"
        self.lang_summary.setText(f"Selected: {names}{note}")
        best = tessdata.model_dir("best")
        missing = [c for c in langs if not (best / f"{c}.traineddata").exists()]
        if eng is None or eng.id in ("windows", "folio"):
            self.model_status.setText("")
        elif not missing:
            self.model_status.setText("Best-accuracy models are installed for the selected languages.")
        else:
            self.model_status.setText("Best-accuracy models not downloaded for: "
                                      + ", ".join(display_name(c) for c in missing)
                                      + " (installed models are used meanwhile).")
        self.download.setEnabled(bool(missing) and eng is not None and eng.id in ("tesseract", "mupdf"))

    def options(self) -> dict:
        mode = next((k for k, rb in self.mode.items() if rb.isChecked()), "skip") if self.mode else "skip"
        return {"engine": self.engine_id(), "model": self.model.currentData() or "auto", "langs": self.languages(),
                "mode": mode, "autorotate": self.autorotate.isChecked(), "deskew": self.deskew.isChecked(),
                "clean": self.clean.isChecked(), "dpi": self.dpi.currentData()}


class OcrDialog(QDialog):
    def __init__(self, settings, page_count: int, current: int, selected: list[int], scanned_pages: int | None = None,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("Recognize text (OCR)")
        self.resize(620, 760)
        lay = QVBoxLayout(self)
        intro = QLabel("Adds an invisible, searchable text layer behind scanned pages. "
                       "The pages look exactly the same; you can then select, search and copy their text.")
        intro.setWordWrap(True)
        intro.setProperty("dim", True)
        lay.addWidget(intro)
        pages_box = QGroupBox("Pages")
        pl = QVBoxLayout(pages_box)
        self.rb_all = QRadioButton(f"All {page_count} pages" + (f"  ({scanned_pages} look scanned)"
                                                                 if scanned_pages is not None else ""))
        self.rb_range = QRadioButton("Pages:")
        self.range = PageRangeEdit(page_count, current, selected)
        self.range.edit.textEdited.connect(lambda _t: self.rb_range.setChecked(True))
        self.rb_all.setChecked(True)
        pl.addWidget(self.rb_all)
        row = QHBoxLayout()
        row.addWidget(self.rb_range)
        row.addWidget(self.range, 1)
        pl.addLayout(row)
        lay.addWidget(pages_box)
        self.opts = OcrOptions(settings)
        lay.addWidget(self.opts, 1)
        out_box = QGroupBox("Result")
        ol = QVBoxLayout(out_box)
        self.rb_inplace = QRadioButton("Make this document searchable (you can undo it)")
        self.rb_newfile = QRadioButton("Save the result as a new PDF")
        self.rb_inplace.setChecked(True)
        ol.addWidget(self.rb_inplace)
        ol.addWidget(self.rb_newfile)
        lay.addWidget(out_box)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok = bb.button(QDialogButtonBox.Ok)
        ok.setText("Recognize text")
        ok.setProperty("accent", True)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def pages(self) -> list[int] | None:
        return None if self.rb_all.isChecked() else self.range.pages()

    def _accept(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        if not self.opts.languages():
            QMessageBox.information(self, "OCR", "Select at least one language.")
            return
        if self.rb_range.isChecked() and not self.range.is_valid():
            return
        self.opts.save_settings()
        self.accept()


class BatchOcrDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Recognize text in multiple files")
        self.resize(680, 820)
        lay = QVBoxLayout(self)
        files_box = QGroupBox("Files")
        fl = QVBoxLayout(files_box)
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setMinimumHeight(140)
        fl.addWidget(self.files)
        row = QHBoxLayout()
        for text, icon, slot in (("Add files…", "file-plus-outline", self._add_files),
                                 ("Add folder…", "folder-multiple-outline", self._add_folder),
                                 ("Remove", "trash-can-outline", self._remove)):
            b = QPushButton(icons.icon(icon), text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        fl.addLayout(row)
        lay.addWidget(files_box)
        self.opts = OcrOptions(settings)
        lay.addWidget(self.opts, 1)
        out_box = QGroupBox("Save results")
        og = QGridLayout(out_box)
        self.rb_suffix = QRadioButton("Next to the originals, as “name (OCR).pdf”")
        self.rb_overwrite = QRadioButton("Overwrite the original files")
        self.rb_folder = QRadioButton("In this folder:")
        self.rb_suffix.setChecked(True)
        self.folder = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        og.addWidget(self.rb_suffix, 0, 0, 1, 3)
        og.addWidget(self.rb_overwrite, 1, 0, 1, 3)
        og.addWidget(self.rb_folder, 2, 0)
        og.addWidget(self.folder, 2, 1)
        og.addWidget(browse, 2, 2)
        lay.addWidget(out_box)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Recognize text")
        bb.button(QDialogButtonBox.Ok).setProperty("accent", True)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.setAcceptDrops(True)

    def add_paths(self, paths) -> None:
        existing = {self.files.item(i).data(Qt.UserRole) for i in range(self.files.count())}
        for p in paths:
            if p.lower().endswith(".pdf") and p not in existing:
                it = QListWidgetItem(icons.icon("file-pdf-box"), os.path.basename(p))
                it.setData(Qt.UserRole, p)
                it.setToolTip(p)
                self.files.addItem(it)

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add PDF files", self.settings.get("last_dir", ""),
                                                "PDF files (*.pdf)")
        self.add_paths(paths)

    def _add_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Add all PDFs in folder", self.settings.get("last_dir", ""))
        if d:
            found = []
            for root, _dirs, names in os.walk(d):
                found += [os.path.join(root, n) for n in names if n.lower().endswith(".pdf")]
            self.add_paths(sorted(found))

    def _remove(self) -> None:
        for it in self.files.selectedItems():
            self.files.takeItem(self.files.row(it))

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.folder.text())
        if d:
            self.folder.setText(d)
            self.rb_folder.setChecked(True)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        paths = []
        for u in ev.mimeData().urls():
            p = u.toLocalFile()
            if os.path.isdir(p):
                for root, _d, names in os.walk(p):
                    paths += [os.path.join(root, n) for n in names if n.lower().endswith(".pdf")]
            elif p:
                paths.append(p)
        self.add_paths(paths)

    def jobs(self) -> list[tuple[str, str]]:
        out = []
        for i in range(self.files.count()):
            src = self.files.item(i).data(Qt.UserRole)
            if self.rb_overwrite.isChecked():
                dst = src
            elif self.rb_folder.isChecked() and self.folder.text().strip():
                dst = os.path.join(self.folder.text().strip(), os.path.basename(src))
            else:
                base, ext = os.path.splitext(src)
                dst = f"{base} (OCR){ext}"
            out.append((src, dst))
        return out

    def _accept(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        if not self.files.count():
            QMessageBox.information(self, "OCR", "Add at least one PDF file.")
            return
        if not self.opts.languages():
            QMessageBox.information(self, "OCR", "Select at least one language.")
            return
        if self.rb_overwrite.isChecked():
            r = QMessageBox.question(self, "Overwrite originals?",
                                     "The original files will be replaced by the searchable versions. Continue?")
            if r != QMessageBox.Yes:
                return
        self.opts.save_settings()
        self.accept()
