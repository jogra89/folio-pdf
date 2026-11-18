"""Convert feature: export to Office/images/text formats, create PDFs, compress."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox

from folio.core.document import PdfDocument
from folio.ui import icons
from folio.ui.jobs import run_with_progress
from folio.util import human_size, reveal_in_file_manager

EXPORTS = [  # key, menu text, icon, short label
    ("docx", "Microsoft &Word (.docx)…", "file-word-outline", "Word"),
    ("xlsx", "Microsoft &Excel (.xlsx)…", "file-excel-outline", "Excel"),
    ("pptx", "Microsoft &PowerPoint (.pptx)…", "file-powerpoint-outline", "PowerPoint"),
    ("png", "&Images (PNG, JPEG, TIFF, WebP)…", "file-image-outline", "Images"),
    ("txt", "Plain &Text (.txt)…", "text-long", "Text"),
    ("html", "&HTML Web Page…", "language-html5", "HTML"),
    ("md", "&Markdown (.md)…", "language-markdown-outline", "Markdown"),
    ("json", "Structured Text (&JSON)…", "code-tags", "JSON"),
    ("pdfa", "PDF/&A (archival)…", "archive-outline", "PDF/A"),
    ("images", "E&xtract Embedded Images…", "image-multiple-outline", "Extract images"),
]


def install(win) -> None:
    A = win.add_action
    for key, text, icon, short in EXPORTS:
        A(f"export_{key}", text, lambda k=key: export(win, k), None, icon, category="Convert",
          keywords=f"export convert save as {short.lower()}")
    A("create_pdf", "Create PDF from Files…", lambda: create(win), None,
      "file-pdf-box", category="Convert", needs_doc=False,
      keywords="word excel powerpoint image jpg png html web office to pdf create")
    A("create_clipboard", "Create PDF from Clipboard Image", lambda: from_clipboard(win), None,
      "content-paste", category="Convert", needs_doc=False, keywords="paste screenshot image")
    A("compress", "Compress PDF…", lambda: compress(win), None, "zip-box-outline", category="Convert",
      keywords="reduce file size optimize shrink smaller")
    win.set_short_labels({f"export_{k}": s for k, _t, _i, s in EXPORTS} |
                         {"create_pdf": "Create PDF", "compress": "Compress", "create_clipboard": "From clipboard"})
    a = win.actions
    exp = win.menus["file_export"]
    exp.menuAction().setVisible(True)
    for key, *_ in EXPORTS:
        exp.addAction(a[f"export_{key}"])
        if key in ("pptx", "png", "json"):
            exp.addSeparator()
    create_menu = win.menus["file_create"]
    create_menu.menuAction().setVisible(True)
    create_menu.addActions([a["create_pdf"], a["create_clipboard"]])
    if "merge" in a:
        create_menu.addAction(a["merge"])
    win.menus["tools"].addSeparator()
    win.menus["tools"].addAction(a["compress"])
    more = QMenu(win)
    for key in ("txt", "html", "md", "json", "pdfa", "images"):
        more.addAction(a[f"export_{key}"])
    more_action = QAction(icons.icon("dots-horizontal"), "More formats", win)
    icons.bind(more_action, "dots-horizontal")
    more_action.setMenu(more)
    more_action.setIconText("More")
    win.ribbon.add_category("convert", "Convert")
    for item in (a["export_docx"], a["export_xlsx"], a["export_pptx"], a["export_png"], more_action, None,
                 a["create_pdf"], a["compress"]):
        win.ribbon.add_tool("convert", item)
    win.home.add_tool(a["export_docx"], "Turn a PDF into an editable Word document", "file-word-outline")
    win.home.add_tool(a["create_pdf"], "From Word, Excel, PowerPoint, images, web pages…", "file-pdf-box")
    win.home.add_tool(a["compress"], "Make PDFs smaller for e-mail and sharing", "zip-box-outline")


# ------------------------------------------------------------------ helpers
def _input_copy(pd) -> tuple[str, bool]:
    if pd.path and not pd.modified and pd.is_pdf and not pd.security and not (pd.doc.metadata or {}).get("encryption"):
        return pd.path, False
    return pd.write_temp_copy(), True


def _remove(path) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _open_result(path: str) -> None:
    if os.path.isdir(path):
        reveal_in_file_manager(path)
    else:
        try:
            os.startfile(path)  # noqa: S606 - the file the user just exported
        except OSError:
            reveal_in_file_manager(path)


def export(win, fmt: str) -> None:
    from folio.ui.dialogs.convert import ExportDialog
    tab = win.tab()
    if tab is None:
        return
    dlg = ExportDialog(fmt, tab.pdfdoc, tab.view.current_page, tab.selected_pages(), win.settings, win)
    if not dlg.exec():
        return
    out = dlg.output.text().strip()
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    src, temp = _input_copy(tab.pdfdoc)
    actual = dlg.actual_format()
    open_after = dlg.open_after.isChecked()

    def done(res: dict) -> None:
        if temp:
            _remove(src)
        files = [f for f in (res.get("files") or [res.get("output")]) if f]
        if not files:
            win.show_message("Nothing was exported")
            return
        win.show_message(f"Exported {len(files)} file(s) — {os.path.basename(files[0])}", 8000)
        if open_after:
            _open_result(files[0] if len(files) == 1 else os.path.dirname(files[0]))

    job = run_with_progress(win, win.jobs, "folio.core.convert.export:export_document", "Exporting",
                            on_success=done, input_path=src, output_path=out, fmt=actual, pages=dlg.pages(),
                            options=dlg.options())
    if temp:
        job.failed.connect(lambda _e: _remove(src))
        job.cancelled.connect(lambda: _remove(src))


def create(win, initial: list[str] | None = None) -> None:
    from folio.ui.dialogs.convert import CreatePdfDialog
    dlg = CreatePdfDialog(win.settings, initial, win)
    if not dlg.exec():
        return
    paths, out, combine = dlg.paths(), dlg.output.text().strip(), dlg.combine.isChecked()

    def done(res: dict) -> None:
        if res.get("errors"):
            QMessageBox.warning(win, "Create PDF", "Some files could not be converted:\n\n" + "\n".join(res["errors"]))
        files = res.get("files") or []
        if files:
            win.open_paths(files[:10])
            win.show_message(f"Created {len(files)} PDF file(s)")

    run_with_progress(win, win.jobs, "folio.core.convert.create:create_pdf", "Creating PDF", on_success=done,
                      paths=paths, output=out, combine=combine, options=dlg.options())


def from_clipboard(win) -> None:
    img = QGuiApplication.clipboard().image()
    if img.isNull():
        QMessageBox.information(win, "Create PDF", "There is no image on the clipboard.")
        return
    fd, png = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    img.save(png, "PNG")
    fd, pdf = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    try:
        from folio.core.convert.create import images_to_pdf
        images_to_pdf([png], pdf, paper="fit")
        pd = PdfDocument.from_bytes(Path(pdf).read_bytes(), "Clipboard image.pdf")
        pd.saved_state_id = -1  # unsaved
        win.add_document(pd)
    finally:
        _remove(png)
        _remove(pdf)


def compress(win) -> None:
    from folio.ui.dialogs.convert import CompressDialog
    tab = win.tab()
    if tab is None:
        return
    pd = tab.pdfdoc
    size = os.path.getsize(pd.path) if pd.path and os.path.exists(pd.path) and not pd.modified else None
    dlg = CompressDialog(pd, size, win)
    if not dlg.exec():
        return
    opts = dlg.options()
    if dlg.rb_new.isChecked():
        stem = Path(pd.path or pd.display_name).stem
        folder = os.path.dirname(pd.path) if pd.path else win.settings.get("last_dir", os.path.expanduser("~"))
        out, _ = QFileDialog.getSaveFileName(win, "Save compressed PDF as",
                                             os.path.join(folder, f"{stem} (compressed).pdf"), "PDF files (*.pdf)")
        if not out:
            return
        replace = False
    else:
        fd, out = tempfile.mkstemp(suffix=".pdf", prefix="folio-compress-")
        os.close(fd)
        replace = True
    src, temp = _input_copy(pd)

    def done(res: dict) -> None:
        if temp:
            _remove(src)
        before, after = res["before"], res["after"]
        if replace:
            if after < before:
                pd.replace_with(Path(out).read_bytes(), "Compress")
            _remove(out)
        else:
            win.open_paths([out])
        if after < before:
            msg = (f"Compressed from {human_size(before)} to {human_size(after)} "
                   f"({res['saved_pct']:.0f}% smaller, {res['engine']})")
            if replace:
                msg += " — save the document to keep it"
        else:
            msg = "This file is already well compressed — nothing to gain."
        win.show_message(msg, 12000)
        QMessageBox.information(win, "Compress PDF", msg)

    job = run_with_progress(win, win.jobs, "folio.core.optimize:compress", "Compressing", on_success=done,
                            input_path=src, output_path=out, **opts)
    job.failed.connect(lambda _e: (_remove(src) if temp else None, _remove(out) if replace else None))
