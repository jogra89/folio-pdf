"""Document properties: description, document facts, fonts."""
from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPushButton, QTabWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from folio.util import human_size


def pdf_date(s: str | None) -> str:
    if not s:
        return ""
    m = re.match(r"D?:?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", s)
    if not m:
        return s
    y, mo, d, h, mi, se = (g or "" for g in m.groups())
    out = "-".join(x for x in (y, mo, d) if x)
    if h:
        out += f" {h}:{mi or '00'}" + (f":{se}" if se else "")
    return out


def _label(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    lab.setWordWrap(True)
    return lab


class PropertiesDialog(QDialog):
    def __init__(self, pdfdoc, current_page: int = 0, parent=None):
        super().__init__(parent)
        self.pdfdoc = pdfdoc
        doc = pdfdoc.doc
        self.setWindowTitle(f"Properties — {pdfdoc.display_name}")
        self.resize(560, 520)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)
        meta = doc.metadata or {}

        desc = QWidget()
        f = QFormLayout(desc)
        path = pdfdoc.path or "(not saved)"
        size = human_size(os.path.getsize(pdfdoc.path)) if pdfdoc.path and os.path.exists(pdfdoc.path) else "—"
        for k, v in (("File", pdfdoc.display_name), ("Location", os.path.dirname(path) if pdfdoc.path else path),
                     ("File size", size)):
            f.addRow(f"{k}:", _label(v or "—"))
        self.fields: dict[str, QLineEdit] = {}
        editable = doc.is_pdf
        for key, label in (("title", "Title"), ("author", "Author"), ("subject", "Subject"),
                           ("keywords", "Keywords")):
            e = QLineEdit(meta.get(key, "") or "")
            e.setReadOnly(not editable)
            e.setPlaceholderText("—")
            self.fields[key] = e
            f.addRow(f"{label}:", e)
        for k, v in (("Created", pdf_date(meta.get("creationDate"))), ("Modified", pdf_date(meta.get("modDate"))),
                     ("Application", meta.get("creator", "")), ("PDF producer", meta.get("producer", ""))):
            f.addRow(f"{k}:", _label(v or "—"))
        self._orig = {k: e.text() for k, e in self.fields.items()}
        tabs.addTab(desc, "Description")

        info = QWidget()
        g = QFormLayout(info)
        page = doc.load_page(min(current_page, doc.page_count - 1))
        w, h = page.rect.width, page.rect.height
        size_txt = f"{w:.0f} × {h:.0f} pt  ·  {w / 72 * 25.4:.0f} × {h / 72 * 25.4:.0f} mm  ·  {w / 72:.2f} × {h / 72:.2f} in"
        enc = meta.get("encryption") or "None"
        perms = []
        if doc.is_pdf and doc.permissions >= 0 and meta.get("encryption"):
            import pymupdf as fitz
            p = doc.permissions
            for flag, name in ((fitz.PDF_PERM_PRINT, "print"), (fitz.PDF_PERM_COPY, "copy"),
                               (fitz.PDF_PERM_MODIFY, "modify"), (fitz.PDF_PERM_ANNOTATE, "annotate"),
                               (fitz.PDF_PERM_FORM, "fill forms"), (fitz.PDF_PERM_ASSEMBLE, "assemble")):
                perms.append(("✔ " if p & flag else "✘ ") + name)
        rows = [
            ("Format", meta.get("format", "") or ("PDF" if doc.is_pdf else "?")),
            ("Pages", str(doc.page_count)),
            ("Page size (this page)", size_txt),
            ("Page rotation", f"{page.rotation}°"),
            ("Encryption", enc),
            ("Permissions", ", ".join(perms) if perms else "No restrictions"),
            ("Form fields", "Yes" if doc.is_pdf and doc.is_form_pdf else "No"),
            ("Fast web view", "Yes" if getattr(doc, "is_fast_webaccess", False) else "No"),
            ("Repaired on open", "Yes" if getattr(doc, "is_repaired", False) else "No"),
            ("Embedded files", str(doc.embfile_count()) if doc.is_pdf else "0"),
            ("Bookmarks", str(len(doc.get_toc()))),
        ]
        for k, v in rows:
            g.addRow(f"{k}:", _label(v))
        tabs.addTab(info, "Document")

        fonts = QWidget()
        fl = QVBoxLayout(fonts)
        self.font_tree = QTreeWidget()
        self.font_tree.setHeaderLabels(["Font", "Type", "Encoding", "Embedded"])
        self.font_tree.setRootIsDecorated(False)
        fl.addWidget(self.font_tree)
        self.font_note = QLabel("")
        self.font_note.setProperty("dim", True)
        fl.addWidget(self.font_note)
        scan_all = QPushButton("Scan all pages")
        scan_all.clicked.connect(lambda: self._scan_fonts(doc.page_count))
        fl.addWidget(scan_all, 0, Qt.AlignLeft)
        tabs.addTab(fonts, "Fonts")
        self._scan_fonts(min(doc.page_count, 50))

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)

    def changed_metadata(self) -> dict:
        return {k: e.text().strip() for k, e in self.fields.items() if e.text().strip() != self._orig[k].strip()}

    def accept(self) -> None:
        changes = self.changed_metadata()
        if changes and self.pdfdoc.is_pdf:
            with self.pdfdoc.edit("Edit document properties", kind="meta"):
                meta = dict(self.pdfdoc.doc.metadata or {})
                meta.update(changes)
                self.pdfdoc.doc.set_metadata({k: v for k, v in meta.items()
                                              if k in ("title", "author", "subject", "keywords", "creator",
                                                       "producer", "creationDate", "modDate", "trapped")})
        super().accept()

    def _scan_fonts(self, pages: int) -> None:
        doc = self.pdfdoc.doc
        self.font_tree.clear()
        seen = {}
        if doc.is_pdf:
            for i in range(pages):
                try:
                    for xref, ext, ftype, basefont, _name, enc, *_ in doc.get_page_fonts(i):
                        key = (basefont, ftype)
                        if key not in seen:
                            seen[key] = (ext, enc)
                except Exception:
                    continue
        for (basefont, ftype), (ext, enc) in sorted(seen.items()):
            name = basefont.split("+", 1)[-1] if "+" in basefont else basefont
            subset = " (subset)" if "+" in basefont else ""
            embedded = "Yes" + subset if ext not in ("n/a", "") else "No"
            self.font_tree.addTopLevelItem(QTreeWidgetItem([name or "(unnamed)", ftype, enc or "", embedded]))
        for c in range(4):
            self.font_tree.resizeColumnToContents(c)
        self.font_note.setText(f"Fonts used on the first {pages} of {doc.page_count} pages")
