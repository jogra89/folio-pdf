"""Organize feature: page operations, Organize Pages view, Combine files, Split document."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox, QPushButton

from folio.core import pages as core
from folio.ui import icons
from folio.ui.jobs import run_with_progress
from folio.util import format_page_ranges, human_size, reveal_in_file_manager, unique_path


def install(win) -> None:
    A = win.add_action
    A("organize", "Organize Pages", lambda checked: _toggle_organize(win, checked), "Ctrl+Shift+O",
      "view-grid-plus-outline", checkable=True, category="Pages", keywords="reorder arrange thumbnails move")
    A("rotate_left", "Rotate Pages Left", lambda: _rotate(win, -90), "Ctrl+[", "file-rotate-left-outline",
      category="Pages")
    A("rotate_right", "Rotate Pages Right", lambda: _rotate(win, 90), "Ctrl+]", "file-rotate-right-outline",
      category="Pages")
    A("rotate_dialog", "Rotate Pages…", lambda: _rotate_dialog(win), "Ctrl+Shift+R", "rotate-3d-variant",
      category="Pages")
    A("delete_pages", "Delete Pages…", lambda: _delete(win), "Ctrl+Shift+D", "file-remove-outline",
      category="Pages", keywords="remove")
    A("insert_pages", "Insert Pages…", lambda: _insert(win), "Ctrl+Shift+I", "file-plus-outline",
      category="Pages", keywords="add from file blank")
    A("insert_blank", "Insert Blank Page", lambda: _insert_blank(win), None, "file-outline", category="Pages")
    A("extract_pages", "Extract Pages…", lambda: _extract(win), None, "file-export-outline", category="Pages",
      keywords="save pages new file")
    A("duplicate_pages", "Duplicate Pages", lambda: _duplicate(win), None, "content-duplicate", category="Pages")
    A("reverse_pages", "Reverse Page Order", lambda: _reverse(win), None, "swap-vertical", category="Pages")
    A("replace_pages", "Replace Pages…", lambda: _replace(win), None, "file-replace-outline", category="Pages")
    A("merge", "Combine Files…", lambda: open_merge(win), "Ctrl+Shift+M", "call-merge", category="Pages",
      needs_doc=False, keywords="merge join combine pdfs")
    A("split", "Split Document…", lambda: _split(win), None, "call-split", category="Pages",
      keywords="split divide burst separate")
    win.set_short_labels({"organize": "Organize", "rotate_left": "Rotate left", "rotate_right": "Rotate right",
                          "delete_pages": "Delete", "insert_pages": "Insert", "extract_pages": "Extract",
                          "duplicate_pages": "Duplicate", "reverse_pages": "Reverse", "replace_pages": "Replace",
                          "merge": "Combine files", "split": "Split"})
    a = win.actions
    menu = QMenu("&Pages", win)
    menu.addAction(a["organize"])
    menu.addSeparator()
    menu.addActions([a["rotate_left"], a["rotate_right"], a["rotate_dialog"]])
    menu.addSeparator()
    menu.addActions([a["insert_pages"], a["insert_blank"], a["duplicate_pages"], a["replace_pages"]])
    menu.addActions([a["extract_pages"], a["delete_pages"], a["reverse_pages"]])
    menu.addSeparator()
    menu.addActions([a["split"], a["merge"]])
    win.menuBar().insertMenu(win.menus["tools"].menuAction(), menu)
    win.menus["pages"] = menu
    win.ribbon.add_category("organize", "Organize")
    for key in ("organize", None, "rotate_left", "rotate_right", "delete_pages", "insert_pages", "extract_pages",
                "duplicate_pages", "reverse_pages", None, "split", "merge"):
        win.ribbon.add_tool("organize", a[key] if key else None)
    win.home.add_tool(a["merge"], "Merge PDFs, images and more into one PDF", "call-merge")
    win.home.add_tool(a["split"], "Split by pages, bookmarks, size or blank pages", "call-split")
    win.home.add_tool(a["organize"], "Reorder, rotate, insert and delete pages", "view-grid-plus-outline")

    def populate_organize_toolbar(tb) -> None:
        tb.addActions([a["rotate_left"], a["rotate_right"], a["delete_pages"]])
        tb.addSeparator()
        tb.addActions([a["insert_pages"], a["insert_blank"], a["extract_pages"], a["duplicate_pages"],
                       a["reverse_pages"], a["replace_pages"]])
        tb.addSeparator()
        tb.addActions([a["split"], a["merge"]])

    win.populate_organize_toolbar = populate_organize_toolbar
    win.tab_hooks.append(lambda tab: tab.pageMenuRequested.connect(
        lambda pages, pos, row, t=tab: _page_menu(win, t, pages, pos, row)))
    win.tab_hooks.append(lambda tab: tab.organizeModeChanged.connect(
        lambda on, t=tab: t is win.tab() and a["organize"].setChecked(on)))
    win.tab_change_hooks.append(lambda tab: a["organize"].setChecked(bool(tab and tab.in_organize())))


# ----------------------------------------------------------------- helpers
def _tab(win):
    return win.tab()


def _guard(win, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as e:
        QMessageBox.warning(win, "Pages", str(e))
        return None


def _toggle_organize(win, on: bool) -> None:
    tab = _tab(win)
    if tab:
        tab.set_organize_mode(on)


def _rotate(win, delta: int, pages=None) -> None:
    tab = _tab(win)
    if not tab:
        return
    pages = pages or tab.selected_pages()
    _guard(win, tab.rotate_pages, pages, delta)
    win.show_message(f"Rotated {len(pages)} page{'s' if len(pages) != 1 else ''}")


def _rotate_dialog(win) -> None:
    from folio.ui.dialogs.pages import RotateDialog
    tab = _tab(win)
    if not tab:
        return
    dlg = RotateDialog(tab.pdfdoc.page_count, tab.view.current_page, tab.selected_pages(), win)
    if dlg.exec() and dlg.range.is_valid():
        pages = dlg.range.pages()
        f = dlg.filter.currentIndex()
        if f:
            sizes = tab.view.page_sizes()
            pages = [p for p in pages if (sizes[p][1] >= sizes[p][0]) == (f == 1)]
        if pages:
            _rotate(win, dlg.delta(), pages)


def _delete(win, pages=None) -> None:
    from folio.ui.dialogs.pages import DeleteDialog
    tab = _tab(win)
    if not tab:
        return
    if pages is None:
        if tab.has_page_selection():
            pages = tab.selected_pages()
        else:
            dlg = DeleteDialog(tab.pdfdoc.page_count, tab.view.current_page, tab.selected_pages(), win)
            if not dlg.exec() or not dlg.range.is_valid():
                return
            pages = dlg.range.pages()
    if len(set(pages)) >= tab.pdfdoc.page_count:
        QMessageBox.information(win, "Delete pages", "A document must keep at least one page.")
        return
    _guard(win, tab.delete_pages, pages)
    win.show_message(f"Deleted {len(set(pages))} page(s) — Ctrl+Z to undo")


def _insert(win, at: int | None = None, path: str | None = None) -> None:
    from folio.ui.dialogs.pages import InsertDialog
    tab = _tab(win)
    if not tab:
        return
    cur = tab.selected_pages()[-1] if tab.selected_pages() else tab.view.current_page
    dlg = InsertDialog(tab.pdfdoc.page_count, cur, win.settings.get("last_dir", ""), path, win)
    if at is not None:
        n = tab.pdfdoc.page_count
        dlg.first_last.setCurrentIndex(0)
        if at >= n:
            dlg.where.setCurrentIndex(0)  # after the last page
            dlg.page.setValue(n)
        else:
            dlg.where.setCurrentIndex(1)  # before page at+1
            dlg.page.setValue(at + 1)
    if not dlg.exec():
        return
    pos = dlg.position()
    if dlg.rb_blank.isChecked():
        _guard(win, tab.insert_blank, pos, dlg.count.value(), dlg.size.currentData())
    else:
        src = dlg.path.text().strip()
        if not src or not os.path.isfile(src):
            QMessageBox.warning(win, "Insert pages", "Choose a file to insert.")
            return
        win.settings.set("last_dir", os.path.dirname(src))
        _guard(win, tab.insert_files, [src], pos, dlg.src_pages.text().strip() or None)


def _insert_blank(win, at: int | None = None) -> None:
    tab = _tab(win)
    if tab:
        if at is None:
            sel = tab.selected_pages()
            at = (sel[-1] if sel else tab.view.current_page) + 1
        _guard(win, tab.insert_blank, at, 1, None)


def _duplicate(win) -> None:
    tab = _tab(win)
    if tab:
        _guard(win, tab.duplicate_pages, tab.selected_pages())


def _reverse(win) -> None:
    tab = _tab(win)
    if not tab:
        return
    pages = tab.selected_pages() if tab.has_page_selection() and len(tab.selected_pages()) > 1 else None
    _guard(win, tab.reverse_pages, pages)
    win.show_message("Reversed the order of " + (f"{len(pages)} pages" if pages else "all pages"))


def _replace(win) -> None:
    from PySide6.QtWidgets import QInputDialog
    from folio.ui.main_window import OPEN_FILTER
    tab = _tab(win)
    if not tab:
        return
    path, _ = QFileDialog.getOpenFileName(win, "Replace pages with pages from…",
                                          win.settings.get("last_dir", ""), OPEN_FILTER)
    if not path:
        return
    spec, ok = QInputDialog.getText(win, "Replace pages", "Pages of the new file to use (e.g. 1-3):", text="all")
    if not ok:
        return
    first = min(tab.selected_pages() or [tab.view.current_page])
    _guard(win, tab.replace_pages, first, path, spec.strip() or None)


def _extract(win) -> None:
    from folio.ui.dialogs.pages import ExtractDialog
    tab = _tab(win)
    if not tab:
        return
    dlg = ExtractDialog(tab.pdfdoc.page_count, tab.view.current_page, tab.selected_pages(), win)
    if not dlg.exec() or not dlg.range.is_valid():
        return
    pages = dlg.range.pages()
    stem = Path(tab.pdfdoc.path or tab.pdfdoc.display_name).stem
    folder = os.path.dirname(tab.pdfdoc.path) if tab.pdfdoc.path else win.settings.get("last_dir", os.path.expanduser("~"))
    suggested = str(unique_path(os.path.join(folder, f"{stem} (pages {format_page_ranges(pages)}).pdf")))
    path, _ = QFileDialog.getSaveFileName(win, "Save extracted pages as", suggested, "PDF files (*.pdf)")
    if not path:
        return
    written = _guard(win, core.extract_pages, tab.pdfdoc.doc, pages, path, dlg.separate.isChecked())
    if not written:
        return
    if dlg.delete_after.isChecked() and len(set(pages)) < tab.pdfdoc.page_count:
        _guard(win, tab.delete_pages, pages)
    win.show_message(f"Extracted {len(pages)} page(s) to {len(written)} file(s)")
    if dlg.open_after.isChecked() and not dlg.separate.isChecked():
        win.open_paths(written)


def _split_input(win, tab) -> tuple[str, bool]:
    """Path of a file holding the document's current state (temp copy if unsaved)."""
    pd = tab.pdfdoc
    if pd.path and not pd.modified and pd.is_pdf and not pd.security and \
            not (pd.doc.metadata or {}).get("encryption"):
        return pd.path, False
    return pd.write_temp_copy(), True


def _split(win, ranges: str | None = None) -> None:
    from folio.ui.dialogs.split import SplitDialog
    tab = _tab(win)
    if not tab:
        return
    dlg = SplitDialog(tab.pdfdoc, win)
    if ranges:
        dlg.rb["ranges"].setChecked(True)
        dlg.ranges.setPlainText(ranges)
    if not dlg.exec():
        return
    p = dlg.params()
    if not p["output_dir"]:
        return
    src, is_temp = _split_input(win, tab)
    stem_source = tab.pdfdoc.path or tab.pdfdoc.display_name
    pattern = p["pattern"]
    if pattern is None and is_temp:  # keep the user's file name, not the temp name
        stem = Path(stem_source).stem.replace("{", "(").replace("}", ")")
        pattern = (stem + " - {label}") if p["mode"] == "bookmarks" else (stem + "_part{n}")

    def done(result: dict) -> None:
        if is_temp:
            _remove(src)
        files = result.get("files", [])
        box = QMessageBox(win)
        box.setWindowTitle("Split complete")
        box.setText(f"Created {len(files)} file{'s' if len(files) != 1 else ''} in\n{result.get('output_dir')}")
        open_btn = box.addButton("Open folder", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            reveal_in_file_manager(result.get("output_dir"))

    job = run_with_progress(win, win.jobs, "folio.core.split:split_document", "Splitting", on_success=done,
                            input_path=src, output_dir=p["output_dir"], mode=p["mode"], every=p["every"],
                            ranges=p["ranges"], level=p["level"], max_mb=p["max_mb"], pattern=pattern)
    if is_temp:
        job.failed.connect(lambda _e: _remove(src))
        job.cancelled.connect(lambda: _remove(src))


def open_merge(win, initial: list[str] | None = None) -> None:
    from folio.ui.dialogs.merge import MergeDialog
    docs = [(t.title, t.pdfdoc) for t in win.all_tabs()]
    dlg = MergeDialog(win.settings, docs, initial, win)
    if not dlg.exec():
        for f in dlg.temp_files:
            _remove(f)
        return
    items = dlg.items()
    output = dlg.output.text().strip()
    open_after = dlg.open_result.isChecked()
    temps = list(dlg.temp_files)

    def done(result: dict) -> None:
        for f in temps:
            _remove(f)
        win.show_message(f"Combined {len(items)} files into {os.path.basename(result['output'])} "
                         f"({result['pages']} pages, {human_size(result['size'])})", 8000)
        if open_after:
            win.open_paths([result["output"]])

    job = run_with_progress(win, win.jobs, "folio.core.merge:merge_files", "Combining files", on_success=done,
                            items=items, output=output, **dlg.options())
    job.failed.connect(lambda _e: [_remove(f) for f in temps])


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _page_menu(win, tab, pages: list[int], pos, row: int) -> None:
    a = win.actions
    menu = QMenu(win)
    n = tab.pdfdoc.page_count
    if pages:
        label = f"page {pages[0] + 1}" if len(pages) == 1 else f"{len(pages)} pages"
        menu.addAction(icons.icon("file-rotate-left-outline"), f"Rotate {label} left", lambda: _rotate(win, -90, pages))
        menu.addAction(icons.icon("file-rotate-right-outline"), f"Rotate {label} right", lambda: _rotate(win, 90, pages))
        menu.addAction(icons.icon("content-duplicate"), f"Duplicate {label}", lambda: _guard(win, tab.duplicate_pages, pages))
        menu.addAction(icons.icon("file-export-outline"), f"Extract {label}…", lambda: _extract(win))
        if len(pages) < n:
            menu.addAction(icons.icon("file-remove-outline"), f"Delete {label}", lambda: _delete(win, pages))
        menu.addSeparator()
    at = row if row >= 0 else n
    menu.addAction(icons.icon("file-outline"), "Insert blank page before", lambda: _insert_blank(win, at))
    menu.addAction(icons.icon("file-outline"), "Insert blank page after", lambda: _insert_blank(win, at + 1 if row >= 0 else n))
    menu.addAction(icons.icon("file-plus-outline"), "Insert pages from file…", lambda: _insert(win, at))
    if len(pages) == 1 and pages[0] < n - 1:
        k = pages[0] + 1
        menu.addSeparator()
        menu.addAction(icons.icon("call-split"), f"Split document after page {k}…",
                       lambda: _split(win, f"1-{k}\n{k + 1}-"))
    if not tab.in_organize():
        menu.addSeparator()
        menu.addAction(a["organize"])
    menu.exec(pos)
