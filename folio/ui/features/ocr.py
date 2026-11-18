"""OCR feature: Recognize Text, batch OCR, copy text from an area, scanned-document banner."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from folio.ui.jobs import run_with_progress
from folio.ui.ocr_run import OcrRun
from folio.ui.tools import TOOLS, _RubberBandTool
from folio.util import reveal_in_file_manager, unique_path


class OcrAreaTool(_RubberBandTool):
    """Drag a rectangle: its text is recognised and copied to the clipboard."""
    name = "ocr_area"
    label = "Copy text from area"

    def release(self, ev, hit) -> None:
        rect, _start = self._finish()
        if rect is None or rect.width() < 8 or rect.height() < 8:
            return
        view = self.view
        h = view.hit_at(rect.center(), clamp=True)
        if h is None:
            return
        area = view.page_view_rect(h.pno).intersected(rect)
        if area.isEmpty():
            return
        page = view.doc.load_page(h.pno)
        clip = view.view_rect_to_page(h.pno, area) * page.rotation_matrix
        pix = page.get_pixmap(matrix=fitz.Matrix(300 / 72, 300 / 72), clip=clip, colorspace=fitz.csGRAY, alpha=False)
        win = view.window()
        opts = _saved_options(win)
        view.message.emit("Recognizing text in the selected area…")
        job = win.jobs.submit("folio.core.ocr.pipeline:ocr_image", "OCR area", png=pix.tobytes("png"),
                              options={**opts, "dpi_value": 300})

        def done(text: str) -> None:
            if text.strip():
                QGuiApplication.clipboard().setText(text)
                view.message.emit(f"Copied {len(text)} recognised characters to the clipboard")
            else:
                view.message.emit("No text found in that area")
        job.finished.connect(done)
        job.failed.connect(lambda err: view.message.emit(f"OCR failed: {err}"))


TOOLS["ocr_area"] = OcrAreaTool


def install(win) -> None:
    A = win.add_action
    A("ocr", "Recognize Text (OCR)…", lambda: open_ocr(win), "Ctrl+Alt+O", "text-recognition", category="OCR",
      keywords="scan scanned searchable recognize text image ocr")
    A("ocr_batch", "Recognize Text in Multiple Files…", lambda: open_batch(win), None, "file-multiple-outline",
      category="OCR", needs_doc=False, keywords="batch folder ocr many files")
    a = A("tool_ocr_area", "Copy Text from Area (OCR)", lambda checked: checked and win.set_tool("ocr_area"),
          "Alt+T", "text-box-search-outline", checkable=True, category="OCR",
          keywords="screenshot image to text extract text from picture")
    win.tool_group.addAction(a)
    A("ocr_remove", "Remove Recognized Text…", lambda: remove_ocr(win), None, "layers-remove", category="OCR")
    win.set_short_labels({"ocr": "Recognize text", "ocr_batch": "Batch OCR", "tool_ocr_area": "Text from area",
                          "ocr_remove": "Remove OCR"})
    m = win.menus["tools"]
    m.addActions([win.actions["ocr"], win.actions["tool_ocr_area"], win.actions["ocr_batch"],
                  win.actions["ocr_remove"]])
    win.ribbon.add_category("ocr", "OCR")
    for key in ("ocr", "tool_ocr_area", "ocr_batch", None, "ocr_remove"):
        win.ribbon.add_tool("ocr", win.actions[key] if key else None)
    win.home.add_tool(win.actions["ocr"], "Make scanned PDFs searchable and selectable", "text-recognition")
    win.tab_hooks.append(lambda tab: QTimer.singleShot(400, lambda t=tab: _check_scanned(win, t)))


# ------------------------------------------------------------------ helpers
def _saved_options(win) -> dict:
    s = win.settings
    langs = s.get_json("ocr/langs", None)
    if not langs:
        from folio.core.ocr.engines import make_engine
        from folio.core.ocr.languages import default_languages
        try:
            langs = default_languages(make_engine("auto").languages())
        except Exception:
            langs = ["eng"]
    return {"engine": s.get("ocr/engine", "auto"), "model": s.get("ocr/model", "auto"), "langs": langs,
            "clean": s.get("ocr/clean", True)}


def _input_copy(pd) -> tuple[str, bool]:
    if pd.path and not pd.modified and pd.is_pdf and not pd.security and not (pd.doc.metadata or {}).get("encryption"):
        return pd.path, False
    return pd.write_temp_copy(), True


def _remove(path: str | None) -> None:
    if path:
        try:
            os.remove(path)
        except OSError:
            pass


def _check_scanned(win, tab) -> None:
    from folio.core.ocr.pipeline import classify
    try:
        doc = tab.pdfdoc.doc
        n = min(3, doc.page_count)
        kinds = [classify(doc[i])[0] for i in range(n)]
    except Exception:
        return
    if n and all(k == "image" for k in kinds):
        tab.show_banner("This document looks scanned — its text can't be searched or selected yet.",
                        [("Recognize text", lambda: open_ocr(win, tab)), ("Not now", tab.hide_banner)])


def _progress_dialog(win, title: str, run) -> QProgressDialog:
    dlg = QProgressDialog(title, "Cancel", 0, 0, win)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModal)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setMinimumWidth(460)

    def on_progress(cur, total, msg):
        dlg.setMaximum(max(total, 1))
        dlg.setValue(min(cur, total))
        dlg.setLabelText(msg)
    run.progress.connect(on_progress)
    dlg.canceled.connect(run.cancel)
    return dlg


def open_ocr(win, tab=None) -> None:
    from folio.core.ocr.pipeline import classify
    from folio.ui.dialogs.ocr import OcrDialog
    tab = tab or win.tab()
    if tab is None:
        return
    pd = tab.pdfdoc
    scanned = None
    if pd.page_count <= 400:
        scanned = sum(1 for i in range(pd.page_count) if classify(pd.doc[i])[0] == "image")
    dlg = OcrDialog(win.settings, pd.page_count, tab.view.current_page, tab.selected_pages(), scanned, win)
    dlg.opts.downloadRequested.connect(lambda langs: download_models(win, langs, dlg.opts))
    if not dlg.exec():
        return
    opts = dlg.opts.options()
    pages = dlg.pages() or list(range(pd.page_count))
    new_file = dlg.rb_newfile.isChecked()
    if new_file:
        stem = Path(pd.path or pd.display_name).stem
        folder = os.path.dirname(pd.path) if pd.path else win.settings.get("last_dir", os.path.expanduser("~"))
        out, _ = QFileDialog.getSaveFileName(win, "Save searchable PDF as",
                                             str(unique_path(os.path.join(folder, f"{stem} (OCR).pdf"))),
                                             "PDF files (*.pdf)")
        if not out:
            return
    else:
        fd, out = tempfile.mkstemp(prefix="folio-ocr-", suffix=".pdf")
        os.close(fd)
    src, temp_in = _input_copy(pd)
    run = OcrRun(win.jobs, src, out, pages, opts, parent=win)
    dlg_p = _progress_dialog(win, "Recognizing text", run)

    def cleanup() -> None:
        dlg_p.reset()
        dlg_p.close()
        if temp_in:
            _remove(src)

    def finished(summary: dict) -> None:
        cleanup()
        if not new_file:
            if summary["pages"]:
                tab.pdfdoc.replace_with(Path(out).read_bytes(), "Recognize text")
                tab.hide_banner()
            _remove(out)
        else:
            win.open_paths([out])
        _report(win, summary)

    def failed(err: str) -> None:
        cleanup()
        if not new_file:
            _remove(out)
        QMessageBox.critical(win, "OCR failed", err)

    def cancelled() -> None:
        cleanup()
        _remove(out) if not new_file else None
        win.show_message("OCR cancelled")

    run.finished.connect(finished)
    run.failed.connect(failed)
    run.cancelled.connect(cancelled)
    run.start()


def _report(win, s: dict) -> None:
    if not s.get("pages"):
        msg = "No pages needed OCR — they already contain text." if s.get("skipped") else "Nothing was recognised."
        QMessageBox.information(win, "Recognize text", msg)
        return
    parts = [f"Recognized text on {s['pages']} page{'s' if s['pages'] != 1 else ''}",
             f"{s['words']:,} words".replace(",", ".")]
    if s.get("conf") is not None:
        parts.append(f"{s['conf']:.0f}% confidence")
    if s.get("rotated"):
        parts.append(f"{s['rotated']} page(s) straightened")
    if s.get("skipped"):
        parts.append(f"{s['skipped']} page(s) already had text")
    parts.append(f"{s.get('seconds', 0):.1f} s")
    win.show_message(" · ".join(parts), 12000)
    if s.get("errors"):
        QMessageBox.warning(win, "Some pages failed", "\n".join(s["errors"][:12]))


def download_models(win, langs: list[str], opts_widget=None) -> None:
    if not langs:
        return

    def done(res: dict) -> None:
        if opts_widget is not None:
            opts_widget.refresh_languages()
        win.show_message(f"Downloaded {len(res.get('downloaded', []))} OCR model(s)")
    run_with_progress(win, win.jobs, "folio.core.ocr.tessdata:download", "Downloading OCR models",
                      on_success=done, codes=langs, kind="best")


def remove_ocr(win) -> None:
    from folio.core.ocr import textlayer as tl
    tab = win.tab()
    if tab is None:
        return
    r = QMessageBox.question(win, "Remove recognized text",
                             "Remove the invisible OCR text layer from all pages?\n"
                             "(Pages with real text are not affected. You can undo this.)")
    if r != QMessageBox.Yes:
        return
    count = 0
    with tab.pdfdoc.edit("Remove recognized text", kind="content"):
        doc = tab.pdfdoc.doc
        for i in range(doc.page_count):
            page = doc[i]
            if tl.remove_ocr_layer(doc, page) or tl.strip_invisible_text(page):
                count += 1
    win.show_message(f"Removed recognized text from {count} page(s)")


def open_batch(win, initial: list[str] | None = None) -> None:
    from folio.ui.dialogs.ocr import BatchOcrDialog
    dlg = BatchOcrDialog(win.settings, win)
    if initial:
        dlg.add_paths(initial)
    dlg.opts.downloadRequested.connect(lambda langs: download_models(win, langs, dlg.opts))
    if not dlg.exec():
        return
    BatchRunner(win, dlg.jobs(), dlg.opts.options()).start()


class BatchRunner:
    def __init__(self, win, items: list[tuple[str, str]], options: dict):
        self.win, self.items, self.options = win, items, options
        self.index = -1
        self.ok, self.failed_files = [], []
        self.run = None
        self.cancelled = False
        self.dlg = QProgressDialog("Recognizing text…", "Cancel", 0, 100 * len(items), win)
        self.dlg.setWindowTitle("Batch OCR")
        self.dlg.setWindowModality(Qt.WindowModal)
        self.dlg.setMinimumDuration(0)
        self.dlg.setAutoClose(False)
        self.dlg.setAutoReset(False)
        self.dlg.setMinimumWidth(480)
        self.dlg.canceled.connect(self.cancel)

    def start(self) -> None:
        self._next()

    def cancel(self) -> None:
        self.cancelled = True
        if self.run is not None:
            self.run.cancel()

    def _next(self) -> None:
        self.index += 1
        if self.cancelled or self.index >= len(self.items):
            self._finish()
            return
        src, dst = self.items[self.index]
        try:
            n = fitz.open(src).page_count
        except Exception as e:
            self.failed_files.append(f"{os.path.basename(src)}: {e}")
            self._next()
            return
        fd, tmp = tempfile.mkstemp(prefix="folio-ocr-", suffix=".pdf")
        os.close(fd)
        self.run = OcrRun(self.win.jobs, src, tmp, list(range(n)), self.options)
        name = os.path.basename(src)
        k = self.index

        def on_progress(cur, total, msg):
            self.dlg.setValue(k * 100 + int(100 * cur / max(1, total)))
            self.dlg.setLabelText(f"File {k + 1} of {len(self.items)}: {name}\n{msg}")

        def finished(summary):
            try:
                if os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(src)):
                    os.replace(tmp, dst)
                else:
                    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
                    os.replace(tmp, dst)
                self.ok.append((dst, summary))
                tab = self.win._find_tab(dst)
                if tab is not None and not tab.pdfdoc.modified:
                    self.win.reload_tab(tab)
            except OSError as e:
                self.failed_files.append(f"{name}: {e}")
                _remove(tmp)
            self._next()

        def failed(err):
            _remove(tmp)
            self.failed_files.append(f"{name}: {err}")
            self._next()

        def cancelled():
            _remove(tmp)
            self._finish()

        self.run.progress.connect(on_progress)
        self.run.finished.connect(finished)
        self.run.failed.connect(failed)
        self.run.cancelled.connect(cancelled)
        self.run.start()

    def _finish(self) -> None:
        self.dlg.reset()
        self.dlg.close()
        pages = sum(s["pages"] for _d, s in self.ok)
        box = QMessageBox(self.win)
        box.setWindowTitle("Batch OCR")
        text = f"Made {len(self.ok)} of {len(self.items)} file(s) searchable ({pages} pages recognized)."
        if self.cancelled:
            text += "\nStopped by you."
        if self.failed_files:
            text += "\n\nProblems:\n" + "\n".join(self.failed_files[:10])
        box.setText(text)
        open_btn = box.addButton("Open folder", QMessageBox.AcceptRole) if self.ok else None
        box.addButton(QMessageBox.Close)
        box.exec()
        if open_btn is not None and box.clickedButton() is open_btn:
            reveal_in_file_manager(self.ok[0][0])
