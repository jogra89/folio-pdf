"""Compare two versions of a document: list the differences and open copies with them highlighted."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from folio.core import compare as C
from folio.util import sanitize_filename

KIND_LABEL = {"removed": "Removed", "added": "Added", "changed": "Changed"}


class _FilePicker(QHBoxLayout):
    def __init__(self, dialog, tabs, default_index: int):
        super().__init__()
        self.dialog = dialog
        self.combo = QComboBox()
        self.combo.setMinimumWidth(360)
        self.combo.addItem("Choose a file…", None)
        for t in tabs:
            self.combo.addItem(t.pdfdoc.display_name + ("  (open, unsaved changes)" if t.pdfdoc.modified else
                                                        "  (open)"), ("tab", t))
        self.combo.setCurrentIndex(default_index + 1 if 0 <= default_index < len(tabs) else 0)
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse)
        self.addWidget(self.combo, 1)
        self.addWidget(b)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self.dialog, "Choose a PDF", "", "PDF files (*.pdf);;All files (*)")
        if path:
            self.combo.addItem(os.path.basename(path), ("file", path))
            self.combo.setCurrentIndex(self.combo.count() - 1)

    def source(self):
        return self.combo.currentData()

    def name(self) -> str:
        kind, val = self.source() or ("", None)
        return val.pdfdoc.display_name if kind == "tab" else os.path.basename(val or "")


class CompareDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Compare files")
        self.resize(820, 600)
        lay = QVBoxLayout(self)
        g = QGridLayout()
        tabs = win.all_tabs()
        cur = tabs.index(win.tab()) if win.tab() in tabs else 0
        self.old = _FilePicker(self, tabs, (cur - 1) % len(tabs) if len(tabs) > 1 else -1)
        self.new = _FilePicker(self, tabs, cur if tabs else -1)
        g.addWidget(QLabel("Older version:"), 0, 0)
        g.addLayout(self.old, 0, 1)
        g.addWidget(QLabel("Newer version:"), 1, 0)
        g.addLayout(self.new, 1, 1)
        lay.addLayout(g)
        row = QHBoxLayout()
        self.go = QPushButton("Compare")
        self.go.setProperty("accent", True)
        self.go.clicked.connect(self.run)
        row.addWidget(self.go)
        self.summary = QLabel("Compares the text of both files word by word.")
        self.summary.setProperty("dim", True)
        row.addWidget(self.summary, 1)
        lay.addLayout(row)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Page", "Change", "Older", "Newer"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(3, QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(self._goto)
        lay.addWidget(self.tree, 1)
        bottom = QHBoxLayout()
        self.open_btn = QPushButton("Open highlighted copies")
        self.open_btn.clicked.connect(self.open_marked)
        self.report_btn = QPushButton("Save report…")
        self.report_btn.clicked.connect(self.save_report)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        bottom.addWidget(self.open_btn)
        bottom.addWidget(self.report_btn)
        bottom.addStretch(1)
        bottom.addWidget(close)
        lay.addLayout(bottom)
        self.result: dict | None = None
        self.changes: list[C.Change] = []
        self._temps: list[str] = []
        self._names = ("", "")
        self._sync()

    def _sync(self) -> None:
        has = bool(self.changes)
        self.open_btn.setEnabled(has and bool(self.result and self.result.get("marked")))
        self.report_btn.setEnabled(self.result is not None)

    def _path_of(self, picker: _FilePicker) -> str | None:
        src = picker.source()
        if not src:
            return None
        kind, val = src
        if kind == "file":
            return val
        tmp = val.pdfdoc.write_temp_copy()  # current state, decrypted, works for unsaved changes too
        self._temps.append(tmp)
        return tmp

    def run(self) -> None:
        from folio.ui.jobs import run_with_progress
        a, b = self._path_of(self.old), self._path_of(self.new)
        if not a or not b:
            QMessageBox.information(self, "Compare files", "Choose the two files to compare.")
            return
        self._names = (self.old.name(), self.new.name())
        outdir = tempfile.mkdtemp(prefix="folio-compare-")
        out_a = os.path.join(outdir, sanitize_filename(f"Older - {Path(self._names[0]).stem}") + ".pdf")
        out_b = os.path.join(outdir, sanitize_filename(f"Newer - {Path(self._names[1]).stem}") + ".pdf")
        self.go.setEnabled(False)
        self.summary.setText("Comparing…")
        job = run_with_progress(self, self.win.jobs, "folio.core.compare:compare_job", "Comparing documents",
                                on_success=self._show, path_a=a, path_b=b, out_a=out_a, out_b=out_b)
        job.done.connect(self._job_done)

    def _job_done(self) -> None:
        self.go.setEnabled(True)
        for t in self._temps:
            try:
                os.remove(t)
            except OSError:
                pass
        self._temps.clear()
        if self.result is None:
            self.summary.setText("")

    def _show(self, res: dict) -> None:
        self.result = res
        self.changes = C.changes_from_job(res["changes"])
        n = len(self.changes)
        self.summary.setText(f"Text similarity {res['similarity']}%  ·  {n} difference{'s' if n != 1 else ''}  ·  "
                             f"{res['pages_a']} vs {res['pages_b']} pages" if n else
                             "No differences in the text of the two files.")
        self.tree.clear()
        for i, ch in enumerate(self.changes[:5000]):
            pno = ch.new_page if ch.kind != "removed" else ch.old_page
            it = QTreeWidgetItem([str((pno or 0) + 1), KIND_LABEL[ch.kind], ch.old_text[:300], ch.new_text[:300]])
            it.setData(0, Qt.UserRole, i)
            self.tree.addTopLevelItem(it)
        for c in (0, 1):
            self.tree.resizeColumnToContents(c)
        self._sync()

    def open_marked(self) -> None:
        if self.result and self.result.get("marked"):
            self.win.open_paths(list(self.result["marked"]))

    def _goto(self, item) -> None:
        if not (self.result and self.result.get("marked")):
            return
        ch = self.changes[item.data(0, Qt.UserRole)]
        out_a, out_b = self.result["marked"]
        path, rects = (out_a, ch.old_rects) if ch.kind == "removed" else (out_b, ch.new_rects)
        tab = self.win._find_tab(path)
        if tab is None:
            self.win.open_paths([path])
            tab = self.win._find_tab(path)
        if tab is None or not rects:
            return
        self.win.tabs.setCurrentWidget(tab)
        pno, rect = rects[0]
        tab.view.goto_page(pno)
        tab.view.scroll_to_view_rect(pno, rect)

    def save_report(self) -> None:
        if self.result is None:
            return
        name = sanitize_filename(f"Comparison {Path(self._names[0]).stem} - {Path(self._names[1]).stem}") + ".txt"
        path, _ = QFileDialog.getSaveFileName(self, "Save comparison report", name, "Text files (*.txt)")
        if path:
            res = dict(self.result)
            res["changes"] = self.changes
            Path(path).write_text(C.report_text(res, *self._names, limit=100000), encoding="utf-8")
            self.win.show_message(f"Report saved: {os.path.basename(path)}")
