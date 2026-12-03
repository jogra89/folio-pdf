"""Part of ui_smoke.py: Home/Tools layout and the v1.2 features."""
from __future__ import annotations

import os
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


def run(win, jobdir: Path, check, pump, wait_idle) -> None:
    from folio.core import certsign
    from folio.ui import speech, toolcenter as T
    from folio.ui.dialogs import extras as X
    from folio.ui.features import extras as F
    src = fitz.open()
    pg = src.new_page()
    for i, t in enumerate(("The quick brown fox jumps over", "the lazy dog and runs away.")):
        pg.insert_text((72, 100 + i * 15), t, fontsize=12)
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 30, 30), False)
    pm.set_rect(pm.irect, (10, 120, 10))
    pg.insert_image((100, 200, 160, 260), pixmap=pm)
    path = jobdir / "extras.pdf"
    src.save(str(path))
    win.open_paths([str(path)])
    v, pd = win.view(), win.tab().pdfdoc
    wait_idle(v)
    vp = v.viewport()
    # Tools page, search, tool bars
    win.show_tools()
    win.tools_view.search.setText("merge")
    shown = [c.tool.key for c in win.tools_view._cells if not c.isHidden()]
    check("tools page search", shown == ["combine"] and not win.main_toolbar.isVisible(), str(shown))
    win.tools_view.search.clear()
    missing = [t.key for t in T.TOOLS if t not in T.available(win)]
    check("every tool is available", not missing, str(missing))
    T.run(win, next(t for t in T.TOOLS if t.key == "protect"))
    check("tool opens its tool bar", win.ribbon.isVisible() and win.ribbon.current == "protect"
          and win.stack.currentWidget() is win.tabs and win.main_toolbar.isVisible())
    win.ribbon.close_tool()
    check("tool bar closes", not win.ribbon.isVisible())
    # paragraph
    ex = X.ParagraphDialog.exec

    def fill(self):
        self.edit.setPlainText("A new paragraph that is a little longer than before, so it needs another line.")
        return True
    X.ParagraphDialog.exec = fill
    win.actions["tool_edit_para"].trigger()
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, v.page_point_to_view(0, (120, 97)).toPoint())
    X.ParagraphDialog.exec = ex
    pump(0.1)
    t = " ".join(pd.doc[0].get_text().split())
    check("edit paragraph", "needs another line" in t and "quick" not in t, t[:60])
    # move an image
    win.actions["tool_edit_image"].trigger()
    a, b = v.page_point_to_view(0, (130, 230)).toPoint(), v.page_point_to_view(0, (330, 330)).toPoint()
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
    for k in range(1, 6):
        QTest.mouseMove(vp, a + (b - a) * k / 5)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
    pump(0.1)
    boxes = [i["bbox"] for i in pd.doc[0].get_image_info(xrefs=True) if i["width"] > 5]
    check("move image", any(abs(x[0] - 300) < 3 and abs(x[1] - 300) < 3 for x in boxes), str(boxes))
    # sign with a certificate, then check the signature
    pfx = str(jobdir / "id.pfx")
    certsign.create_id(pfx, "smoke-pass", "Δοκιμαστής Folio")
    dlg = X.CertSignDialog(win.settings, win)
    dlg.pfx.setText(pfx)
    dlg.pw.setText("smoke-pass")
    out = str(jobdir / "signed.pdf")
    original = F.QFileDialog.getSaveFileName
    F.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (out, ""))
    try:
        F.CertBoxTool(v, win, dlg).finish(0, fitz.Point(300, 600), fitz.Point(500, 660), False)
    finally:
        F.QFileDialog.getSaveFileName = original
    info = certsign.verify(Path(out).read_bytes())
    with fitz.open(out) as d:
        at = [w.rect for w in d[0].widgets()]
    check("certificate signature", len(info) == 1 and info[0].intact and info[0].whole_file and bool(at)
          and abs(at[0].x0 - 300) < 3 and abs(at[0].y0 - 600) < 3, str(at))
    X.SignaturesDialog(info, win).close()
    X.BatchDialog(win).close()
    tx = "Η τιμή είναι 3.5 ευρώ. Δεύτερη πρόταση! Τρίτη;"
    got = [tx[a:b].strip() for a, b in speech.sentences(tx)]
    check("read aloud: sentences", got == ["Η τιμή είναι 3.5 ευρώ.", "Δεύτερη πρόταση!", "Τρίτη;"], str(got))
    wav = speech.synthesize("Καλημέρα.")
    check("read aloud: Windows voice", wav[:4] == b"RIFF" and len(wav) > 8000, f"{len(wav)} bytes")
    for i in reversed(range(win.tabs.count())):
        tab = win.tabs.widget(i)
        if os.path.basename(tab.pdfdoc.path or "") in ("extras.pdf", "signed.pdf"):
            tab.pdfdoc.saved_state_id = tab.pdfdoc.state_id
            win.close_tab(i)

    # closing a tab while it is read aloud
    import winsound
    real_play, real_synth = winsound.PlaySound, speech.synthesize
    winsound.PlaySound = lambda *a: None
    speech.synthesize = lambda text, rate=1.0: bytes(64044)
    try:
        win.open_paths([str(path)])
        F._read(win)
        reader = win._reader
        pump(0.2)
        was = reader is not None and reader.active
        win.tab().pdfdoc.saved_state_id = win.tab().pdfdoc.state_id
        win.close_tab(win.tabs.currentIndex())
        check("closing a tab stops Read Aloud", was and not reader.active, f"{was}")
        pump(0.3)
        win.open_paths([str(path)])
        F._read(win)
        check("Read Aloud works again afterwards", win._reader is not None and win._reader.active)
        F._read(win)
    finally:
        winsound.PlaySound, speech.synthesize = real_play, real_synth
