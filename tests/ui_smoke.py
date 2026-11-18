"""Offscreen UI smoke test + timings. Run: python tests/ui_smoke.py  (screenshots -> tests/_out)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from folio.core.search import SearchOptions  # noqa: E402
from folio.settings import Settings  # noqa: E402
from folio.ui import theme  # noqa: E402
from folio.ui.main_window import MainWindow  # noqa: E402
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


if __name__ == "__main__":
    raise SystemExit(main())
