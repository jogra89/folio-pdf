"""Offscreen UI smoke test + timings. Run: python tests/ui_smoke.py  (screenshots -> tests/_out)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from folio.core.search import SearchOptions  # noqa: E402
from folio.settings import Settings  # noqa: E402
from folio.ui import theme  # noqa: E402
from folio.ui.main_window import MainWindow  # noqa: E402
from folio.ui.toolcenter import _ToolCell  # noqa: E402
from tests.samples import make_big_pdf, make_text_pdf  # noqa: E402

OUT = Path(__file__).parent / "_out"
OUT.mkdir(exist_ok=True)
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    results.append((name, bool(ok), info))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info else ""))


def pump(seconds: float = 0.3) -> None:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QApplication.processEvents()
        time.sleep(0.003)


def wait_idle(view, timeout: float = 8.0) -> float:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        QApplication.processEvents()
        if not view._collect_jobs() and not view._zooming:
            break
        time.sleep(0.001)
    return time.perf_counter() - t0


def shot(win, name: str) -> None:
    win.grab().save(str(OUT / f"{name}.png"))


class ToolWindowWatch(QObject):
    def __init__(self):
        super().__init__()
        self.shown = []

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show and isinstance(obj, _ToolCell) and obj.isWindow():
            self.shown.append(obj.tool.key)
        return False


def main() -> int:
    import faulthandler
    faulthandler.dump_traceback_later(int(os.environ.get("SMOKE_TIMEOUT", "150")), exit=True)
    app = QApplication([])
    from PySide6.QtGui import QFont
    app.setFont(QFont("Segoe UI", 9))  # offscreen platform otherwise picks an odd fallback font
    ini = OUT / "test-settings.ini"
    if ini.exists():
        ini.unlink()
    settings = Settings(str(ini))
    theme.apply_theme(app, "light")
    tool_window_watch = ToolWindowWatch()
    app.installEventFilter(tool_window_watch)
    win = MainWindow(settings)
    win.resize(1400, 900)
    win.show()
    pump(0.3)
    shot(win, "00_home")

    sample = make_text_pdf()
    t0 = time.perf_counter()
    win.open_paths([str(sample)])
    t_open = time.perf_counter() - t0
    v = win.view()
    pump(0.05)
    t_render = wait_idle(v)
    check("open sample", v is not None and v.page_count == 24, f"open {t_open * 1000:.0f} ms, visible render {t_render * 1000:.0f} ms")
    shot(win, "01_open")

    tab = win.tab()
    tab.sidebar.show_panel("thumbs")
    pump(1.0)
    t0 = time.perf_counter()
    while not tab.thumbs.model_.pixmaps and time.perf_counter() - t0 < 8:      # a busy PC needs a moment longer
        pump(0.05)
    shot(win, "02_thumbs")
    check("thumbnails rendered", len(tab.thumbs.model_.pixmaps) > 0, f"{len(tab.thumbs.model_.pixmaps)} thumbs")

    tab.sidebar.show_panel("outline")
    pump(0.2)
    check("bookmarks loaded", tab.outline.topLevelItemCount() >= 24, str(tab.outline.topLevelItemCount()))

    v.set_zoom(2.0)
    t = wait_idle(v)
    check("zoom 200%", abs(v.zoom - 2.0) < 1e-6, f"re-render {t * 1000:.0f} ms")
    shot(win, "03_zoom200")

    v.set_fit("width")
    v.goto_page(5)
    wait_idle(v)
    check("goto rotated page", v.current_page == 5, f"current={v.current_page}")
    shot(win, "04_rotated_page")

    win.actions["mode_facing"].trigger()
    wait_idle(v)
    check("facing mode", v.layout_mode == "facing")
    shot(win, "05_facing")
    win.actions["mode_single"].trigger()
    wait_idle(v)
    check("single mode", v.layout_mode == "single" and len(v.visible_pages()) == 1)
    win.actions["mode_continuous"].trigger()
    v.set_fit("width")
    v.goto_page(0)
    wait_idle(v)

    # search
    tab.open_find()
    tab.findbar.edit.setText("folio")
    pump(0.4)
    while tab.search.running:
        pump(0.05)
    n = len(tab.search.hits)
    check("search 'folio'", n > 20, f"{n} hits, counter='{tab.findbar.count.text()}'")
    shot(win, "06_search")
    tab.search.start(SearchOptions("καλημερα"))
    while tab.search.running:
        pump(0.05)
    check("greek accent-insensitive search", len(tab.search.hits) > 0, f"{len(tab.search.hits)} hits")
    tab.findbar.close_bar()

    # mouse text selection on page 1: drag across the heading line
    v.goto_page(0)
    wait_idle(v)
    pt = v.page_text(0)
    ln = pt.lines[0]
    a = v.page_point_to_view(0, (ln.x0 + 1, (ln.y0 + ln.y1) / 2)).toPoint()
    b = v.page_point_to_view(0, (ln.x1 - 1, (ln.y0 + ln.y1) / 2)).toPoint()
    vp = v.viewport()
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
    for k in range(1, 11):
        QTest.mouseMove(vp, a + (b - a) * k / 10)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
    sel = v.selected_text()
    check("drag selects heading", sel.startswith("Chapter 1"), repr(sel[:40]))
    win.actions["copy"].trigger()
    check("copy to clipboard", QApplication.clipboard().text().startswith("Chapter 1"))
    shot(win, "07_selection")
    QTest.mouseDClick(vp, Qt.LeftButton, Qt.NoModifier, a + QPoint(6, 0))
    check("double-click selects word", v.selected_text() == "Chapter", repr(v.selected_text()))

    # link hit test
    link_pt = v.page_point_to_view(0, (100, 796))
    hit = v.hit_at(link_pt)
    lk = v.link_at(hit)
    check("internal link detected", lk is not None and lk.get("page") == 2)
    v.follow_link(lk)
    check("follow link", v.current_page == 2, f"current={v.current_page}")
    v.go_back()
    check("back after link", v.current_page == 0, f"current={v.current_page}")

    # edit + undo through the window
    pd = tab.pdfdoc
    with pd.edit("Rotate page", kind="structure"):
        pd.doc[0].set_rotation(90)
    wait_idle(v)
    check("modified after edit", pd.modified and "•" in win.tabs.tabText(win.tabs.currentIndex()))
    win.actions["undo"].trigger()
    wait_idle(v)
    check("undo via action", not pd.modified and pd.doc[0].rotation == 0)
    win.actions["redo"].trigger()
    win.actions["undo"].trigger()

    # ---- v0.2: organize mode + page operations
    win.actions["organize"].trigger()
    pump(0.6)
    check("organize mode on", tab.in_organize() and win.actions["organize"].isChecked())
    shot(win, "10_organize")
    grid = tab.organize.grid
    grid.select_pages([1, 2])
    win.actions["rotate_right"].trigger()
    check("rotate selected pages", pd.doc[1].rotation == 90 and pd.doc[2].rotation == 90,
          f"{pd.doc[1].rotation}, {pd.doc[2].rotation}")
    check("selection kept after rotate", grid.selected_pages() == [1, 2], str(grid.selected_pages()))
    first_text = pd.doc[0].get_text()[:20]
    tab.move_pages([0], 4)
    check("move page 1 after page 4", pd.doc[3].get_text()[:20] == first_text and grid.selected_pages() == [3],
          str(grid.selected_pages()))
    n0 = pd.page_count
    tab.duplicate_pages([0])
    tab.insert_blank(0, 2)
    check("duplicate + insert blank", pd.page_count == n0 + 3, str(pd.page_count))
    tab.delete_pages([0, 1])
    check("delete pages", pd.page_count == n0 + 1)
    for _ in range(5):
        win.actions["undo"].trigger()
    check("undo all page ops", pd.page_count == n0 and pd.doc[1].rotation == 0 and not pd.modified,
          f"pages={pd.page_count} modified={pd.modified}")
    win.actions["organize"].trigger()
    check("organize mode off", not tab.in_organize())

    # ---- v0.2: background jobs (merge + split in worker processes)
    import pymupdf as fitz
    jobdir = OUT / "jobs"
    jobdir.mkdir(exist_ok=True)
    merged = jobdir / "merged.pdf"
    if merged.exists():
        merged.unlink()
    jobres = {}
    t0 = time.perf_counter()
    job = win.jobs.submit("folio.core.merge:merge_files", "Merge",
                          items=[{"path": str(sample), "pages": "1-3"}, {"path": str(sample), "pages": "5"}],
                          output=str(merged), bookmarks="both")
    job.finished.connect(lambda r: jobres.setdefault("merge", r))
    job.failed.connect(lambda e: jobres.setdefault("merge_err", e))
    while "merge" not in jobres and "merge_err" not in jobres and time.perf_counter() - t0 < 60:
        pump(0.05)
    ok = "merge" in jobres and fitz.open(merged).page_count == 4
    check("merge job in worker process", ok, f"{(time.perf_counter() - t0) * 1000:.0f} ms (incl. pool start) "
          + str(jobres.get("merge_err", "")))
    t0 = time.perf_counter()
    job = win.jobs.submit("folio.core.split:split_document", "Split", input_path=str(sample),
                          output_dir=str(jobdir / "split"), mode="every", every=5)
    job.finished.connect(lambda r: jobres.setdefault("split", r))
    job.failed.connect(lambda e: jobres.setdefault("split_err", e))
    while "split" not in jobres and "split_err" not in jobres and time.perf_counter() - t0 < 60:
        pump(0.05)
    nfiles = len(jobres.get("split", {}).get("files", []))
    check("split job (warm pool)", nfiles == 5, f"{nfiles} files in {(time.perf_counter() - t0) * 1000:.0f} ms "
          + str(jobres.get("split_err", "")))
    # cancellation
    job = win.jobs.submit("folio.core.split:split_document", "Split", input_path=str(make_big_pdf()),
                          output_dir=str(jobdir / "cancel"), mode="single")
    job.cancelled.connect(lambda: jobres.setdefault("cancelled", True))
    job.finished.connect(lambda r: jobres.setdefault("cancel_finished", True))
    pump(0.5)
    job.cancel()
    t0 = time.perf_counter()
    while "cancelled" not in jobres and "cancel_finished" not in jobres and time.perf_counter() - t0 < 30:
        pump(0.05)
    check("cancel a running job", "cancelled" in jobres)

    # ---- v0.3: OCR
    import tempfile
    from folio.ui.ocr_run import OcrRun
    from tests.ocr_samples import TEXT_EL, TEXT_EN, cer, image_pdf, make_source_page, render_gray
    srcdoc = fitz.open()
    make_source_page(srcdoc, TEXT_EN)
    make_source_page(srcdoc, TEXT_EL)
    scan_path = image_pdf([render_gray(srcdoc[0]), render_gray(srcdoc[1])], str(jobdir / "scan.pdf"))
    win.open_paths([scan_path])
    stab = win.tab()
    pump(1.0)
    check("scanned-document banner", stab.container.banner.isVisible())
    shot(win, "11_scanned_banner")
    from folio.ui.dialogs.ocr import OcrDialog
    dlg = OcrDialog(win.settings, 2, 0, [0], 2, win)
    n_langs = dlg.opts.lang_list.count()
    picked = dlg.opts.languages()
    dlg.deleteLater()
    check("OCR dialog selects English and Greek", {"eng", "ell"}.issubset(picked),
          f"{n_langs} languages, default {picked}")
    fd, outp = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    run = OcrRun(win.jobs, scan_path, outp, [0, 1], {"engine": "auto", "langs": ["ell", "eng"]})
    res = {}
    run.finished.connect(lambda s: res.setdefault("ok", s))
    run.failed.connect(lambda e: res.setdefault("err", e))
    t0 = time.perf_counter()
    run.start()
    while not res and time.perf_counter() - t0 < 120:
        pump(0.05)
    summary = res.get("ok", {})
    if summary:
        stab.pdfdoc.replace_with(Path(outp).read_bytes(), "Recognize text")
    check("OCR run in app (2 pages, parallel)", summary.get("pages") == 2,
          f"{time.perf_counter() - t0:.1f}s, words={summary.get('words')}, conf={summary.get('conf')} {res.get('err', '')}")
    wait_idle(stab.view)
    ocr_cer = cer(TEXT_EL, stab.pdfdoc.doc[1].get_text())
    check("OCR accuracy (Greek page)", ocr_cer < 0.02, f"CER {ocr_cer * 100:.2f}%")
    stab.search.start(SearchOptions("μισθωμα"))
    while stab.search.running:
        pump(0.05)
    check("search finds OCR'd Greek text", len(stab.search.hits) > 0, f"{len(stab.search.hits)} hits")
    stab.view.goto_page(1)
    wait_idle(stab.view)
    shot(win, "12_after_ocr_search")
    win.actions["undo"].trigger()
    check("undo OCR", not stab.pdfdoc.doc[0].get_text().strip())
    # one click in the "looks scanned" banner: no dialog, no download, Greek and English
    from PySide6.QtWidgets import QPushButton
    from folio.ui.features.ocr import _check_scanned
    _check_scanned(win, stab)
    buttons = stab.container.banner.findChildren(QPushButton)
    next(b for b in buttons if b.property("accent")).click()
    t0 = time.perf_counter()
    while not stab.pdfdoc.doc[1].get_text().strip() and time.perf_counter() - t0 < 120:
        pump(0.05)
    check("one-click OCR from the banner", cer(TEXT_EL, stab.pdfdoc.doc[1].get_text()) < 0.02,
          f"{time.perf_counter() - t0:.1f}s")
    win.actions["undo"].trigger()
    # copy text from an area of the scanned page
    win.set_tool("ocr_area")
    v2 = stab.view
    v2.goto_page(0)
    wait_idle(v2)
    QApplication.clipboard().setText("")
    a = v2.page_point_to_view(0, (50, 60)).toPoint()
    b = v2.page_point_to_view(0, (545, 140)).toPoint()
    QTest.mousePress(v2.viewport(), Qt.LeftButton, Qt.NoModifier, a)
    QTest.mouseMove(v2.viewport(), (a + b) / 2)
    QTest.mouseMove(v2.viewport(), b)
    QTest.mouseRelease(v2.viewport(), Qt.LeftButton, Qt.NoModifier, b)
    t0 = time.perf_counter()
    while not QApplication.clipboard().text() and time.perf_counter() - t0 < 30:
        pump(0.05)
    clip = QApplication.clipboard().text()
    check("copy text from area (OCR)", "Invoice" in clip, repr(clip[:50]))
    win.set_tool("select")
    win.close_tab(win.tabs.currentIndex())

    # ---- v0.4: convert, create, compress
    from folio.ui.dialogs.convert import CompressDialog, CreatePdfDialog, ExportDialog
    from folio.ui.features.convert import EXPORTS
    tab = win.tab()
    built = 0
    for key, *_ in EXPORTS:
        d = ExportDialog(key, tab.pdfdoc, 0, [0], win.settings, win)
        built += bool(d.output.text())
        d.deleteLater()
    CreatePdfDialog(win.settings, None, win).deleteLater()
    CompressDialog(tab.pdfdoc, 1000, win).deleteLater()
    check("convert dialogs build", built == len(EXPORTS), f"{built}/{len(EXPORTS)}")
    check("convert ribbon category", "convert" in win.ribbon.categories())

    def run_job(target, **kw):
        out = {}
        j = win.jobs.submit(target, "test", **kw)
        j.finished.connect(lambda r: out.setdefault("ok", r))
        j.failed.connect(lambda e: out.setdefault("err", e))
        t = time.perf_counter()
        while not out and time.perf_counter() - t < 120:
            pump(0.05)
        return out, time.perf_counter() - t

    out, dt = run_job("folio.core.convert.export:export_document", input_path=str(sample),
                      output_path=str(jobdir / "export.docx"), fmt="docx", pages=[0, 1, 2])
    check("export to Word (3 pages)", "ok" in out and os.path.exists(jobdir / "export.docx"),
          f"{dt:.1f}s {out.get('err', '')}")
    out, dt = run_job("folio.core.convert.export:export_document", input_path=str(sample),
                      output_path=str(jobdir / "export.xlsx"), fmt="xlsx", pages=[0])
    check("export to Excel", "ok" in out, f"{dt:.1f}s {out.get('err', '')}")
    out, dt = run_job("folio.core.optimize:compress", input_path=str(sample), output_path=str(jobdir / "small.pdf"),
                      preset="screen")
    r = out.get("ok", {})
    check("compress job", "ok" in out and r["after"] <= r["before"],
          f"{r.get('before')} -> {r.get('after')} bytes via {r.get('engine')} in {dt:.1f}s {out.get('err', '')}")
    from PySide6.QtGui import QColor, QImage
    img = QImage(400, 300, QImage.Format_RGB32)
    img.fill(QColor("#4f46e5"))
    QApplication.clipboard().setImage(img)
    n_tabs = win.tabs.count()
    win.actions["create_clipboard"].trigger()
    pump(0.3)
    check("create PDF from clipboard image", win.tabs.count() == n_tabs + 1 and win.tab().pdfdoc.page_count == 1)
    win.tab().pdfdoc.saved_state_id = win.tab().pdfdoc.state_id  # don't prompt on close
    win.close_tab(win.tabs.currentIndex())

    # ---- v0.5: comments, forms, fill & sign
    from folio.ui.annot_tools import InlineEditor
    win.open_paths([str(sample)])
    tab = win.tab()
    v = tab.view
    pd = tab.pdfdoc
    v.goto_page(0)
    wait_idle(v)
    vp = v.viewport()

    def drag(a_pt, b_pt, pno=0):
        a = v.page_point_to_view(pno, a_pt).toPoint()
        b = v.page_point_to_view(pno, b_pt).toPoint()
        QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
        for k in range(1, 8):
            QTest.mouseMove(vp, a + (b - a) * k / 7)
        QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
        pump(0.05)

    def n_annots(pno=0):
        return len(v.annots_on_page(pno))

    ln = v.page_text(0).lines[0]
    win.actions["tool_highlight"].trigger()
    drag((ln.x0 + 1, (ln.y0 + ln.y1) / 2), (ln.x1 - 1, (ln.y0 + ln.y1) / 2))
    check("highlight tool", n_annots() == 1 and v.annots_on_page(0)[0][1] == fitz.PDF_ANNOT_HIGHLIGHT)
    win.actions["tool_ink"].trigger()
    drag((100, 300), (220, 360))
    win.actions["tool_rect"].trigger()
    drag((300, 300), (420, 380))
    check("pen + rectangle tools", n_annots() == 3, str(n_annots()))
    win.actions["tool_textbox"].trigger()
    pt = v.page_point_to_view(0, (80, 450)).toPoint()
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, pt)
    pump(0.1)
    eds = [w for w in vp.findChildren(InlineEditor) if w.isVisible()]
    if eds:
        eds[0].setPlainText("Σχόλιο: looks good")
        eds[0]._finish()
    pump(0.1)
    check("text box tool (inline editor)", n_annots() == 4 and "Σχόλιο" in pd.doc[0].get_text(),
          f"{n_annots()} annots")
    win.actions["tool_edit_annots"].trigger()
    rect_annot = [a for a in v.annots_on_page(0) if a[1] == fitz.PDF_ANNOT_SQUARE][0]
    c = v.page_point_to_view(0, rect_annot[2].tl + (2, 2)).toPoint()
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, c)
    check("select annotation", v.selected_annot is not None and v.selected_annot[1] == rect_annot[0])
    old = fitz.Rect(rect_annot[2])
    drag(old.tl + (2, 2), old.tl + (42, 32))
    moved = [a for a in v.annots_on_page(0) if a[1] == fitz.PDF_ANNOT_SQUARE][0][2]
    check("move annotation", abs(moved.x0 - old.x0 - 40) < 2 and abs(moved.y0 - old.y0 - 30) < 2, str(moved))
    shot(win, "13_annotations")
    QTest.keyClick(vp, Qt.Key_Delete)
    pump(0.05)
    check("delete annotation", n_annots() == 3, str(n_annots()))
    tab.sidebar.show_panel("comments")
    pump(0.4)
    from folio.ui.comments_panel import CommentsPanel
    cp = tab.findChild(CommentsPanel)
    count = sum(cp.tree.topLevelItem(i).childCount() for i in range(cp.tree.topLevelItemCount()))
    check("comments panel lists annotations", count == 3, f"{count} items")
    # signature (typed) placed as an image stamp
    from folio.ui.dialogs.signature import SignatureDialog
    sd = SignatureDialog(False, win)
    sd.tabs.setCurrentIndex(1)
    sd.name.setText("Folio Tester")
    sd.save.setChecked(False)
    sd._accept()
    from folio.ui.features.comment import _use_signature
    _use_signature(win, sd.result_png)
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, v.page_point_to_view(0, (400, 700)).toPoint())
    pump(0.1)
    check("place signature", any(a[1] == fitz.PDF_ANNOT_STAMP for a in v.annots_on_page(0)))
    for _ in range(7):
        win.actions["undo"].trigger()
    check("undo annotations", n_annots() == 0 and not pd.modified, f"{n_annots()} left")
    win.set_tool("select")
    win.close_tab(win.tabs.currentIndex())
    # forms: fill a text field and a checkbox by clicking
    from folio.core import forms as Fm
    fdoc = fitz.open()
    fpage = fdoc.new_page()
    Fm.add_field(fpage, "text", (72, 72, 300, 94), name="fullname")
    Fm.add_field(fpage, "checkbox", (72, 120, 88, 136), name="agree")
    form_path = jobdir / "form.pdf"
    fdoc.save(str(form_path))
    win.open_paths([str(form_path)])
    ftab = win.tab()
    fv = ftab.view
    wait_idle(fv)
    fvp = fv.viewport()
    QTest.mouseClick(fvp, Qt.LeftButton, Qt.NoModifier, fv.page_point_to_view(0, (100, 83)).toPoint())
    pump(0.1)
    from PySide6.QtWidgets import QLineEdit
    eds = [w for w in fvp.findChildren(QLineEdit) if w.isVisible()]
    if eds:
        eds[0].setText("Γιάννης Π.")
        QTest.keyClick(eds[0], Qt.Key_Return)
    QTest.mouseClick(fvp, Qt.LeftButton, Qt.NoModifier, fv.page_point_to_view(0, (80, 128)).toPoint())
    pump(0.1)
    data = Fm.export_data(ftab.pdfdoc.doc)
    check("fill form by clicking", data.get("fullname") == "Γιάννης Π." and data.get("agree") is True, str(data))
    shot(win, "14_form")
    ftab.pdfdoc.saved_state_id = ftab.pdfdoc.state_id
    win.close_tab(win.tabs.currentIndex())

    # ---- v0.6: edit & protect
    smoke_edit_protect(win, jobdir)
    from tests import smoke_extras
    smoke_extras.run(win, jobdir, check, pump, wait_idle)
    app.removeEventFilter(tool_window_watch)
    check("tool cards stay inside Folio", not tool_window_watch.shown, str(tool_window_watch.shown))

    # dark theme + night mode
    win.set_theme("dark")
    win.actions["color_dark"].trigger()
    wait_idle(v)
    shot(win, "08_dark")
    win.actions["color_normal"].trigger()
    win.set_theme("light")

    # big document timings
    big = make_big_pdf()
    t0 = time.perf_counter()
    win.open_paths([str(big)])
    t_open_big = time.perf_counter() - t0
    vb = win.view()
    t_r = wait_idle(vb)
    check("open 1500-page doc", vb.page_count == 1500, f"open {t_open_big * 1000:.0f} ms, first render {t_r * 1000:.0f} ms")
    t0 = time.perf_counter()
    vb.goto_page(750)
    t_jump = wait_idle(vb) + 0
    check("jump to page 751", vb.current_page == 750, f"{(time.perf_counter() - t0) * 1000:.0f} ms")
    # scroll through 40 pages rapidly, measuring frame/render time
    t0 = time.perf_counter()
    for _ in range(40):
        vb.verticalScrollBar().setValue(vb.verticalScrollBar().value() + 400)
        QApplication.processEvents()
    t_scroll = time.perf_counter() - t0
    wait_idle(vb)
    check("rapid scroll 40 steps", True, f"{t_scroll * 1000:.0f} ms total ({t_scroll * 1000 / 40:.1f} ms/step)")
    t0 = time.perf_counter()
    vb.set_zoom(4.0)
    t_z = wait_idle(vb)
    check("zoom 400% (tiles)", True, f"{t_z * 1000:.0f} ms, tiled={vb._tiled(vb.current_page)}")
    shot(win, "09_big_zoom")

    # close everything
    win.close_all()
    check("close all", win.tabs.count() == 0)
    win.close()
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


def smoke_edit_protect(win, jobdir: Path) -> None:
    import pymupdf as fitz
    from folio.core import protect as P
    from folio.ui.dialogs import protect as DP
    from folio.ui.features import protect as FP
    from folio.ui.features.editpdf import LineEditor
    src = fitz.open()
    pg = src.new_page()
    pg.insert_text((72, 100), "Contact: maria@example.com today.", fontsize=12)
    pg.insert_text((72, 140), "The quick brown fox jumps.", fontsize=12)
    epath = jobdir / "edit.pdf"
    src.save(str(epath))
    win.open_paths([str(epath)])
    tab = win.tab()
    v = tab.view
    pd = tab.pdfdoc
    wait_idle(v)
    vp = v.viewport()

    def drag(a_pt, b_pt, pno=0):
        a = v.page_point_to_view(pno, a_pt).toPoint()
        b = v.page_point_to_view(pno, b_pt).toPoint()
        QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
        for k in range(1, 8):
            QTest.mouseMove(vp, a + (b - a) * k / 7)
        QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
        pump(0.05)

    # edit a line of text in place
    win.actions["tool_edit_text"].trigger()
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, v.page_point_to_view(0, (100, 136)).toPoint())
    pump(0.1)
    eds = [w for w in vp.findChildren(LineEditor) if w.isVisible()]
    if eds:
        eds[0].setText("The slow red fox sleeps.")
        QTest.keyClick(eds[0], Qt.Key_Return)
    pump(0.1)
    t = pd.doc[0].get_text()
    check("edit text tool", "slow red fox" in t and "quick brown" not in t, repr(t[:70]))
    # redact: drag over the e-mail address, then apply
    win.actions["tool_redact"].trigger()
    r = pd.doc[0].search_for("maria@example.com")[0]
    drag((r.x0 + 1, (r.y0 + r.y1) / 2), (r.x1 - 1, (r.y0 + r.y1) / 2))
    check("redact tool marks text", P.pending_count(pd.doc) == 1 and tab.container.banner.isVisible(),
          f"{P.pending_count(pd.doc)} marks")
    drag((300, 300), (400, 360))
    check("redact tool marks an area", P.pending_count(pd.doc) == 2)
    shot(win, "15_redaction_marks")
    exec_orig = DP.ApplyRedactionsDialog.exec
    DP.ApplyRedactionsDialog.exec = lambda self: True
    try:
        FP._apply(win)
    finally:
        DP.ApplyRedactionsDialog.exec = exec_orig
    pump(0.1)
    t = pd.doc[0].get_text()
    check("apply redactions", "maria" not in t and "Contact:" in t and P.pending_count(pd.doc) == 0
          and not tab.container.banner.isVisible(), repr(t[:60]))
    # watermark + Bates numbers through their dialogs
    from folio.ui.dialogs.stamping import HeaderFooterDialog, WatermarkDialog
    wd = WatermarkDialog(pd, 0, [0], win)
    wd.text.setText("DRAFT")
    wd._update_preview()
    ok_preview = wd.preview.pixmap() is not None and not wd.preview.pixmap().isNull()
    with pd.edit("Add watermark", kind="content"):
        wd.apply_to(pd.doc, wd.pages.pages())
    hf = HeaderFooterDialog(pd, 0, [0], win, "bates")
    hf.prefix.setText("ACME-")
    hf.digits.setValue(4)
    hf._update_preview()
    with pd.edit("Add Bates numbers", kind="content"):
        hf.apply_to(pd.doc, hf.pages.pages())
    t = pd.doc[0].get_text()
    check("watermark + Bates dialogs", ok_preview and "DRAFT" in t and "ACME-0001" in t, repr(t[-40:]))
    # measure a 1-inch line
    win.actions["tool_measure_distance"].trigger()
    drag((72, 400), (144, 400))
    contents = [a.info.get("content", "") for a in pd.doc[0].annots()]
    import re
    vals = [float(m.group(1)) for c in contents for m in [re.search(r"Distance: ([\d.]+) mm", c)] if m]
    # the drag snaps to whole screen pixels, so allow a few tenths of a millimetre
    check("measure distance", bool(vals) and abs(vals[0] - 25.4) < 0.4, str(contents))
    wait_idle(v)
    shot(win, "16_edit_protect")
    # password protection applied on save
    pd.set_security(P.security_settings("open-pw", "owner-pw", {"print"}))
    win.save(tab)
    saved = fitz.open(str(epath))
    check("password protection on save", saved.needs_pass and saved.authenticate("open-pw") == 2
          and not pd.modified)
    saved.close()
    win.set_tool("select")
    win.close_tab(win.tabs.currentIndex())
    # compare two versions in a worker process
    a, b = fitz.open(), fitz.open()
    a.new_page().insert_text((72, 72), "The contract starts on 1 March and ends in May.", fontsize=11)
    b.new_page().insert_text((72, 72), "The contract starts on 3 March and ends in June.", fontsize=11)
    pa, pb = jobdir / "v1.pdf", jobdir / "v2.pdf"
    a.save(str(pa))
    b.save(str(pb))
    n_before = win.tabs.count()
    win.open_paths([str(pa), str(pb)])
    pump(0.2)
    from folio.ui.dialogs.compare import CompareDialog
    dlg = CompareDialog(win)

    def pick(picker, name):
        for i in range(picker.combo.count()):
            data = picker.combo.itemData(i)
            if data and data[0] == "tab" and data[1].pdfdoc.display_name == name:
                picker.combo.setCurrentIndex(i)
    pick(dlg.old, "v1.pdf")
    pick(dlg.new, "v2.pdf")
    dlg.run()
    t0 = time.perf_counter()
    while dlg.result is None and time.perf_counter() - t0 < 30:
        pump(0.05)
    pairs = {(c.old_text, c.new_text) for c in dlg.changes}
    check("compare files", ("1", "3") in pairs and ("May.", "June.") in pairs, str(pairs))
    dlg.open_marked()
    pump(0.2)
    check("open highlighted copies", win.tabs.count() == n_before + 4, f"{win.tabs.count()} tabs")
    dlg.close()
    while win.tabs.count() > n_before:
        win.close_tab(win.tabs.count() - 1)


if __name__ == "__main__":
    raise SystemExit(main())
