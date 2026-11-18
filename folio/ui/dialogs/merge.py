"""Combine Files dialog: ordered file list with per-file page ranges and options."""
from __future__ import annotations

import os

import pymupdf as fitz
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from folio.ui import icons
from folio.util import PageRangeError, human_size, parse_page_ranges, unique_path

COL_FILE, COL_PAGES, COL_COUNT, COL_SIZE = range(4)


class _FileTree(QTreeWidget):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        self.setHeaderLabels(["File", "Pages to include", "Pages", "Size"])
        self.setRootIsDecorated(False)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setAcceptDrops(True)
        self.setAlternatingRowColors(True)
        self.header().setSectionResizeMode(COL_FILE, QHeaderView.Stretch)
        self.header().setSectionResizeMode(COL_PAGES, QHeaderView.Interactive)
        self.setColumnWidth(COL_PAGES, 140)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                             | QAbstractItemView.SelectedClicked)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()
        else:
            super().dragEnterEvent(ev)

    def dragMoveEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()
        else:
            super().dragMoveEvent(ev)

    def dropEvent(self, ev):
        if ev.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
            self.dialog.add_paths([p for p in paths if os.path.isfile(p)])
            ev.acceptProposedAction()
        else:
            super().dropEvent(ev)


class MergeDialog(QDialog):
    def __init__(self, settings, open_docs: list | None = None, initial: list[str] | None = None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.open_docs = open_docs or []  # [(display name, PdfDocument)]
        self.temp_files: list[str] = []
        self.setWindowTitle("Combine files")
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        hint = QLabel("Add or drop files, drag rows to change the order, double-click “Pages to include” "
                      "to pick ranges (e.g. 1-3, 7).")
        hint.setProperty("dim", True)
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.tree = _FileTree(self)
        self.tree.itemChanged.connect(self._validate_item)
        lay.addWidget(self.tree, 1)
        btns = QHBoxLayout()
        for text, icon, slot in (("Add files…", "file-plus-outline", self.add_dialog),
                                 ("Add open documents", "file-multiple-outline", self.add_open_docs),
                                 ("Remove", "trash-can-outline", self.remove_selected),
                                 ("Up", "arrow-up", lambda: self.move(-1)),
                                 ("Down", "arrow-down", lambda: self.move(1)),
                                 ("Sort by name", "sort-alphabetical-ascending", self.sort_by_name)):
            b = QPushButton(icons.icon(icon), text)
            b.clicked.connect(slot)
            btns.addWidget(b)
        btns.addStretch(1)
        lay.addLayout(btns)

        opts = QGridLayout()
        self.bookmarks = QComboBox()
        self.bookmarks.addItem("A bookmark per file + the files' own bookmarks", "both")
        self.bookmarks.addItem("A bookmark per file", "files")
        self.bookmarks.addItem("Keep the files' own bookmarks", "keep")
        self.bookmarks.addItem("No bookmarks", "none")
        self.blank = QCheckBox("Insert a blank page between files")
        self.odd = QCheckBox("Start every file on an odd page (double-sided printing)")
        self.open_result = QCheckBox("Open the combined file when done")
        self.open_result.setChecked(True)
        opts.addWidget(QLabel("Bookmarks:"), 0, 0)
        opts.addWidget(self.bookmarks, 0, 1)
        opts.addWidget(self.blank, 1, 0, 1, 2)
        opts.addWidget(self.odd, 2, 0, 1, 2)
        opts.addWidget(self.open_result, 3, 0, 1, 2)
        lay.addLayout(opts)

        out = QHBoxLayout()
        out.addWidget(QLabel("Save as:"))
        self.output = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        out.addWidget(self.output, 1)
        out.addWidget(browse)
        lay.addLayout(out)
        self.summary = QLabel("")
        self.summary.setProperty("dim", True)
        lay.addWidget(self.summary)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setText("Combine")
        self.ok.setProperty("accent", True)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        if initial:
            self.add_paths(initial)
        self._update_summary()

    # ------------------------------------------------------------- list ops
    def add_dialog(self) -> None:
        from folio.ui.main_window import OPEN_FILTER
        start = self.settings.get("last_dir", os.path.expanduser("~"))
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", start, OPEN_FILTER)
        if paths:
            self.settings.set("last_dir", os.path.dirname(paths[0]))
            self.add_paths(paths)

    def _page_count(self, path: str, password: str | None) -> tuple[int | None, str | None]:
        try:
            d = fitz.open(path)
        except Exception as e:
            QMessageBox.warning(self, "Cannot add file", f"{os.path.basename(path)}:\n{e}")
            return None, None
        try:
            if d.needs_pass:
                while True:
                    pw, ok = QInputDialog.getText(self, "Password required",
                                                  f"“{os.path.basename(path)}” is protected. Password:",
                                                  QLineEdit.Password)
                    if not ok:
                        return None, None
                    if d.authenticate(pw):
                        password = pw
                        break
            return d.page_count, password
        finally:
            d.close()

    def add_paths(self, paths: list[str], label: str | None = None) -> None:
        for path in paths:
            count, password = self._page_count(path, None)
            if count is None:
                continue
            it = QTreeWidgetItem([label or os.path.basename(path), "all", str(count),
                                  human_size(os.path.getsize(path))])
            it.setData(COL_FILE, Qt.UserRole, {"path": path, "password": password, "count": count})
            it.setToolTip(COL_FILE, path)
            it.setIcon(COL_FILE, icons.icon("file-pdf-box"))
            it.setFlags(it.flags() | Qt.ItemIsEditable)
            self.tree.addTopLevelItem(it)
        if not self.output.text() and self.tree.topLevelItemCount():
            first = self.tree.topLevelItem(0).data(COL_FILE, Qt.UserRole)["path"]
            self.output.setText(str(unique_path(os.path.join(os.path.dirname(first), "Combined.pdf"))))
        self._update_summary()

    def add_open_docs(self) -> None:
        for name, pdfdoc in self.open_docs:
            if pdfdoc.path and not pdfdoc.modified and pdfdoc.is_pdf:
                self.add_paths([pdfdoc.path])
            else:  # use the current (unsaved) state
                tmp = pdfdoc.write_temp_copy()
                self.temp_files.append(tmp)
                self.add_paths([tmp], label=f"{name} (current version)")

    def remove_selected(self) -> None:
        for it in self.tree.selectedItems():
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(it))
        self._update_summary()

    def move(self, delta: int) -> None:
        items = sorted(self.tree.selectedItems(), key=self.tree.indexOfTopLevelItem, reverse=delta > 0)
        for it in items:
            i = self.tree.indexOfTopLevelItem(it)
            j = i + delta
            if 0 <= j < self.tree.topLevelItemCount():
                self.tree.takeTopLevelItem(i)
                self.tree.insertTopLevelItem(j, it)
                it.setSelected(True)

    def sort_by_name(self) -> None:
        self.tree.sortItems(COL_FILE, Qt.AscendingOrder)
        self.tree.setSortingEnabled(False)

    def _validate_item(self, it: QTreeWidgetItem, col: int) -> None:
        if col != COL_PAGES:
            return
        data = it.data(COL_FILE, Qt.UserRole) or {}
        try:
            parse_page_ranges(it.text(COL_PAGES), data.get("count", 0))
            it.setForeground(COL_PAGES, self.tree.palette().text())
            it.setToolTip(COL_PAGES, "")
        except PageRangeError as e:
            from PySide6.QtGui import QColor
            it.setForeground(COL_PAGES, QColor("#d92d20"))
            it.setToolTip(COL_PAGES, str(e))
        self._update_summary()

    def _update_summary(self) -> None:
        n = self.tree.topLevelItemCount()
        total = 0
        for i in range(n):
            it = self.tree.topLevelItem(i)
            data = it.data(COL_FILE, Qt.UserRole) or {}
            try:
                total += len(parse_page_ranges(it.text(COL_PAGES), data.get("count", 0)))
            except PageRangeError:
                pass
        self.summary.setText(f"{n} file{'s' if n != 1 else ''} · {total} pages")
        self.ok.setEnabled(n >= 1)

    def _browse_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save combined file as", self.output.text(), "PDF files (*.pdf)")
        if path:
            self.output.setText(path if path.lower().endswith(".pdf") else path + ".pdf")

    # --------------------------------------------------------------- result
    def items(self) -> list[dict]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            data = it.data(COL_FILE, Qt.UserRole)
            pages = it.text(COL_PAGES).strip()
            out.append({"path": data["path"], "pages": None if pages.lower() in ("", "all") else pages,
                        "password": data.get("password")})
        return out

    def _accept(self) -> None:
        if not self.tree.topLevelItemCount():
            return
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            data = it.data(COL_FILE, Qt.UserRole)
            try:
                parse_page_ranges(it.text(COL_PAGES), data["count"])
            except PageRangeError as e:
                QMessageBox.warning(self, "Check page ranges", f"{it.text(COL_FILE)}: {e}")
                return
        out = self.output.text().strip()
        if not out:
            self._browse_output()
            out = self.output.text().strip()
            if not out:
                return
        if not out.lower().endswith(".pdf"):
            self.output.setText(out + ".pdf")
        inputs = {os.path.normcase(os.path.abspath(x["path"])) for x in self.items()}
        if os.path.normcase(os.path.abspath(self.output.text())) in inputs:
            QMessageBox.warning(self, "Choose another name", "The output file can't be one of the input files.")
            return
        if os.path.exists(self.output.text()):
            r = QMessageBox.question(self, "Replace file?", f"{self.output.text()} already exists. Replace it?")
            if r != QMessageBox.Yes:
                return
        self.accept()

    def options(self) -> dict:
        return {"bookmarks": self.bookmarks.currentData(), "blank_between": self.blank.isChecked(),
                "start_odd": self.odd.isChecked()}
