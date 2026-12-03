"""Share by e-mail, scanner, read aloud, updates, certificate signatures, paragraphs & images, batch, visual compare."""
from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import QObject, QProcess, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import QFileDialog, QMessageBox

from folio import __version__
from folio.core import edit as E
from folio.ui import theme
from folio.ui.annot_tools import _edit
from folio.ui.features.editpdf import EditTextTool, _BoxTool
from folio.ui.i18n import tr
from folio.ui.tools import TOOLS, Tool
from folio.util import clean_old_temp, sanitize_filename, system_program


# ----------------------------------------------------------- paragraph tool
class ParagraphTool(EditTextTool):
    name = "edit_para"
    label = "Edit paragraph"
    _cache_key = None

    def _line_rect(self, hit):
        if hit is None or not hit.inside:
            return None
        key = (hit.pno, self.view.pdfdoc.state_id)
        if self._cache_key != key:
            self._cache_key = key
            self._blocks = [fitz.Rect(b[:4]) for b in self.view.doc[hit.pno].get_text("blocks")
                            if b[6] == 0 and b[4].strip()]
        for r in self._blocks:
            if r.contains(hit.pt):
                return hit.pno, r
        return None

    def press(self, ev, hit) -> bool:
        if hit is None or not hit.inside:
            return True
        block = E.text_block_at(self.view.doc[hit.pno], hit.pt)
        if block is None:
            self.view.message.emit("Click on a paragraph to edit it")
            return True
        from folio.ui.dialogs.extras import ParagraphDialog
        dlg = ParagraphDialog(block["text"], self.view)
        if dlg.exec():
            text = " ".join(dlg.edit.toPlainText().split("\n"))
            if text != block["text"]:
                _edit(self.view, "Edit paragraph", hit.pno, lambda page: E.replace_block(page, block, text))
        return True


class ImageEditTool(Tool):
    """Click an image; drag it to move, drag a corner to resize, Delete to remove."""
    name = "edit_image"
    label = "Move images"

    def __init__(self, view):
        super().__init__(view)
        self.sel = None      # (pno, image dict)
        self._drag = None
        self._preview: QRectF | None = None

    def _corner(self, vpos):
        if not self.sel:
            return None
        vr = self.view.page_rect_to_view(self.sel[0], self.sel[1]["bbox"])
        for name, pt in (("tl", vr.topLeft()), ("tr", vr.topRight()), ("bl", vr.bottomLeft()), ("br", vr.bottomRight())):
            if (pt - vpos).manhattanLength() <= 10:
                return name
        return None

    def cursor(self, hit):
        return Qt.SizeFDiagCursor if hit is not None and self._corner(hit.vpos) else Qt.ArrowCursor

    def press(self, ev, hit) -> bool:
        if hit is None:
            return True
        c = self._corner(ev.position())
        if c:
            self._drag = (c, ev.position())
            return True
        img = E.image_at(self.view.doc[hit.pno], hit.pt) if hit.inside else None
        self.sel = (hit.pno, img) if img else None
        self._drag = ("move", ev.position()) if img else None
        self.view.viewport().update()
        return True

    def move(self, ev, hit) -> None:
        if not self._drag or ev is None or not self.sel:
            return
        mode, v0 = self._drag
        vr = self.view.page_rect_to_view(self.sel[0], self.sel[1]["bbox"])
        d = ev.position() - v0
        if mode == "move":
            self._preview = vr.translated(d)
        else:
            k = 1 + (d.x() if "r" in mode else -d.x()) / max(1.0, vr.width())
            r = QRectF(0, 0, max(8.0, vr.width() * k), max(8.0, vr.height() * k))
            if mode == "tl":
                r.moveBottomRight(vr.bottomRight())
            elif mode == "tr":
                r.moveBottomLeft(vr.bottomLeft())
            elif mode == "bl":
                r.moveTopRight(vr.topRight())
            else:
                r.moveTopLeft(vr.topLeft())
            self._preview = r
        self.view.viewport().update()

    def release(self, ev, hit) -> None:
        drag, prev = self._drag, self._preview
        self._drag = self._preview = None
        if drag and prev is not None and self.sel and (ev.position() - drag[1]).manhattanLength() > 3:
            pno, img = self.sel
            rect = self.view.view_rect_to_page(pno, prev)
            self.sel = None
            _edit(self.view, "Move image", pno, lambda page: E.move_image(page, img, rect))
        self.view.viewport().update()

    def key_press(self, ev) -> bool:
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.sel:
            pno, img = self.sel
            self.sel = None
            _edit(self.view, "Delete image", pno, lambda page: E.move_image(page, img, None))
            return True
        return False

    def paint(self, p) -> None:
        if not self.sel:
            return
        vr = self._preview or self.view.page_rect_to_view(self.sel[0], self.sel[1]["bbox"])
        acc = QColor(theme.colors()["accent"])
        p.save()
        p.setPen(QPen(acc, 1.4, Qt.DashLine))
        p.drawRect(vr)
        p.setPen(QPen(acc, 1.2))
        p.setBrush(QColor("white"))
        for pt in (vr.topLeft(), vr.topRight(), vr.bottomLeft(), vr.bottomRight()):
            p.drawRect(QRectF(pt.x() - 5, pt.y() - 5, 10, 10))
        p.restore()


class CertBoxTool(_BoxTool):
    name = "cert_box"
    label = "Place signature"

    def __init__(self, view, win, dlg):
        super().__init__(view)
        self.win, self.dlg = win, dlg

    def finish(self, pno, p0, p1, is_click) -> None:
        rect = fitz.Rect(p0, p1).normalize()
        if is_click or rect.width < 40 or rect.height < 18:
            rect = fitz.Rect(p0.x, p0.y, p0.x + 190, p0.y + 58)
        pd = self.view.pdfdoc
        box = rect * ~self.view.doc[pno].transformation_matrix
        box.normalize()
        base = Path(pd.path or os.path.join(os.path.expanduser("~"), pd.display_name)).with_suffix("")
        out, _ = QFileDialog.getSaveFileName(self.win, "Save signed PDF as", f"{base} (signed).pdf", "PDF files (*.pdf)")
        self.view.set_tool(TOOLS["select"](self.view))
        if not out:
            return
        if self.win._find_tab(out) is not None:
            QMessageBox.warning(self.win, "Sign with Certificate", "This file is open in Folio. Choose another name.")
            return
        from folio.core import certsign
        try:
            if pd.modified or not pd.path:
                data = pd.doc.tobytes(garbage=0, encryption=fitz.PDF_ENCRYPT_KEEP)
            else:       # the untouched file keeps earlier signatures valid
                data = Path(pd.path).read_bytes()
            certsign.sign(data, out, self.dlg.pfx.text(), self.dlg.pw.text(), pno, tuple(box), self.dlg.reason.text(),
                          self.dlg.place.text(), pdf_password=pd.password)
        except Exception as e:
            QMessageBox.critical(self.win, "Sign with Certificate", f"Signing failed:\n\n{e}")
            return
        self.win.open_paths([out])
        self.win.show_message("Signed. Do not edit this file any more: changes break the signature.", 10000)


# ------------------------------------------------------------------ install
def install(win) -> None:
    A = win.add_action
    TOOLS["edit_para"] = ParagraphTool
    TOOLS["edit_image"] = ImageEditTool
    for key, label, icon, kw in (("edit_para", "Edit Paragraph", "text-box-edit-outline", "reflow text block"),
                                 ("edit_image", "Move && Resize Images", "image-edit-outline", "picture delete")):
        act = A(f"tool_{key}", label, lambda checked, k=key: checked and win.set_tool(k), None, icon, checkable=True,
                category="Edit PDF", keywords=kw)
        win.tool_group.addAction(act)
    A("share_email", "Send by E-mail…", lambda: _share(win), None, "email-outline", category="Share",
      keywords="mail attach outlook")
    A("scan", "Scan from Scanner…", lambda: _scan(win), None, "scanner", category="Scan & OCR", needs_doc=False,
      keywords="paper wia")
    A("read_aloud", "Read Aloud", lambda: _read(win), "Ctrl+Shift+V", "volume-high", category="View",
      keywords="voice speech listen stop")
    A("cert_sign", "Sign with Certificate…", lambda: _cert(win), None, "certificate-outline", category="Certificates",
      keywords="digital signature pfx")
    A("cert_verify", "Check Signatures…", lambda: _verify(win), None, "shield-check-outline", category="Certificates",
      keywords="verify validate digital")
    A("cert_new", "Create a Digital ID…", lambda: _new_id(win), None, "card-account-details-outline",
      category="Certificates", needs_doc=False)
    A("batch", "Batch Actions…", lambda: _batch(win), None, "playlist-play", category="Tools", needs_doc=False,
      keywords="action wizard many files folder")
    A("compare_visual", "Compare Pages Visually…", lambda: _visual(win), None, "compare", category="Review",
      needs_doc=False, keywords="layout images difference")
    A("updates", "Check for Updates…", lambda: _updates(win, False), None, "update", category="Help", needs_doc=False)
    win.set_short_labels({"tool_edit_para": "Paragraph", "tool_edit_image": "Move images", "scan": "Scan",
                          "compare_visual": "Visual compare", "cert_sign": "Sign", "cert_verify": "Check signatures",
                          "cert_new": "New digital ID"})
    a, rb = win.actions, win.ribbon
    for cat, keys in (("edit", (None, "tool_edit_para", "tool_edit_image")), ("ocr", (None, "scan")),
                      ("review", ("compare_visual",))):
        for k in keys:
            rb.add_tool(cat, a[k] if k else None)
    rb.add_category("cert", "Certificates")
    for k in ("cert_sign", "cert_verify", "cert_new"):
        rb.add_tool("cert", a[k])
    win.menus["file"].insertAction(a["close"], a["share_email"])
    m = win.menus["tools"]
    m.addSeparator()
    m.addActions([a[k] for k in ("tool_edit_para", "tool_edit_image", "scan", "read_aloud", "compare_visual", "batch")])
    sub = m.addMenu("&Certificates")
    sub.addActions([a["cert_sign"], a["cert_verify"], a["cert_new"]])
    win.menus["help"].addAction(a["updates"])
    win._reader = None
    QTimer.singleShot(9000, lambda: _updates(win, True))
    threading.Thread(target=clean_old_temp, daemon=True).start()


# -------------------------------------------------------------------- share
def _mapi_send(path: str, subject: str) -> int:
    """Opens the default mail program's "new message" window with the file attached (it never sends by itself)."""
    import ctypes
    from ctypes import wintypes as w

    class FileDesc(ctypes.Structure):
        _fields_ = [("r", w.ULONG), ("flags", w.ULONG), ("pos", w.ULONG), ("path", w.LPWSTR), ("name", w.LPWSTR),
                    ("type", ctypes.c_void_p)]

    class Message(ctypes.Structure):
        _fields_ = [("r", w.ULONG), ("subject", w.LPWSTR), ("text", w.LPWSTR), ("type", w.LPWSTR), ("date", w.LPWSTR),
                    ("conv", w.LPWSTR), ("flags", w.ULONG), ("orig", ctypes.c_void_p), ("nrec", w.ULONG),
                    ("rec", ctypes.c_void_p), ("nfile", w.ULONG), ("files", ctypes.POINTER(FileDesc))]
    f = FileDesc(0, 0, 0xFFFFFFFF, path, os.path.basename(path), None)
    msg = Message(0, subject, "", None, None, None, 0, None, 0, None, 1, ctypes.pointer(f))
    fn = ctypes.WinDLL("mapi32").MAPISendMailW
    fn.argtypes = [ctypes.c_size_t, ctypes.c_size_t, ctypes.POINTER(Message), w.ULONG, w.ULONG]
    fn.restype = w.ULONG
    return int(fn(0, 0, ctypes.byref(msg), 0x8 | 0x1, 0))     # MAPI_DIALOG | MAPI_LOGON_UI


class _MailResult(QObject):
    done = Signal(int)


def _share(win) -> None:
    tab = win.tab()
    if tab is None:
        return
    path = os.path.join(tempfile.mkdtemp(prefix="folio-mail-"),
                        sanitize_filename(Path(tab.pdfdoc.display_name).stem) + ".pdf")
    tab.pdfdoc.ensure_pdf()
    tab.pdfdoc.save_copy(path)
    res = _MailResult(win)

    def finished(code: int) -> None:
        if code in (0, 1):       # done, or cancelled by the user
            return
        QMessageBox.information(win, "Send by E-mail", "Your mail program cannot receive files from other apps (the new "
                                "Outlook and Gmail can't). The PDF is now shown in its folder: drag it into your message.")
        subprocess.Popen([system_program("explorer"), "/select,", path])
        os.startfile("mailto:")
    res.done.connect(finished)

    def run() -> None:
        try:
            code = _mapi_send(path, Path(path).stem)
        except (OSError, AttributeError):
            code = 2
        res.done.emit(code)
    threading.Thread(target=run, daemon=True).start()
    win.show_message("Opening your mail program…")


# --------------------------------------------------------------------- scan
_SCAN_PS = r"""
$ErrorActionPreference = 'Stop'
try {
  $d = New-Object -ComObject WIA.CommonDialog
  $img = $d.ShowAcquireImage(1, 0, 131072, '{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}', $false, $true, $false)
  if ($img -eq $null) { exit 3 }
  $img.SaveFile($args[0])
  exit 0
} catch {
  if ($_.Exception.Message -match '80210015') { exit 4 }
  if ($_.Exception.Message -match '80210064') { exit 3 }
  [Console]::Error.WriteLine($_.Exception.Message); exit 5
}
"""


def _scan(win) -> None:
    folder = tempfile.mkdtemp(prefix="folio-scan-")
    script = os.path.join(folder, "scan.ps1")
    Path(script).write_text(_SCAN_PS, encoding="utf-8-sig")
    pages: list[str] = []

    def one() -> None:
        out = os.path.join(folder, f"page{len(pages) + 1:03d}.jpg")
        proc = QProcess(win)

        def finished(code, _st) -> None:
            if code == 0 and os.path.exists(out):
                pages.append(out)
                if QMessageBox.question(win, "Scan from Scanner", "Scan another page?") == QMessageBox.Yes:
                    one()
                    return
            elif code == 4:
                QMessageBox.information(win, "Scan from Scanner", "No scanner was found. Turn it on and connect it, "
                                                                  "then try again.")
            elif code == 5:
                err = bytes(proc.readAllStandardError()).decode("utf-8", "replace")
                QMessageBox.warning(win, "Scan from Scanner", err[:400])
            if pages:
                _scan_done(win, pages, folder)
        proc.finished.connect(finished)
        proc.errorOccurred.connect(lambda e: e == QProcess.ProcessError.FailedToStart and QMessageBox.warning(
            win, "Scan from Scanner", "Windows scanning could not be started."))
        proc.start(system_program("powershell"), ["-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", script, out])
    one()


def _scan_done(win, pages: list[str], folder: str) -> None:
    from folio.core.convert.create import images_to_pdf
    from folio.core.document import PdfDocument
    out = os.path.join(folder, "Scan.pdf")
    images_to_pdf(pages, out)
    win.add_document(PdfDocument.from_bytes(Path(out).read_bytes(), "Scan.pdf"))
    shutil.rmtree(folder, ignore_errors=True)
    if QMessageBox.question(win, "Scan from Scanner", "Make the scan searchable now (OCR)?") == QMessageBox.Yes:
        win.actions["ocr"].trigger()


# ---------------------------------------------------------------- read aloud
def _read(win) -> None:
    if win._reader is not None:
        old, win._reader = win._reader, None
        try:
            if old.active:
                old.stop()
                return
        except RuntimeError:        # its tab was closed
            pass
    v = win.view()
    if v is None:
        return
    from folio.ui.speech import Reader
    r = win._reader = Reader(v)
    r.finished.connect(lambda: win.show_message("Reading stopped"))
    win.tab().aboutToClose.connect(r.stop)
    if not r.start(v.current_page, v.selection_ranges() if v.has_selection() else None):
        QMessageBox.information(win, "Read Aloud", "There is no text to read here. For a scanned document, use Scan & "
                                                   "OCR first.")
    else:
        win.show_message("Reading aloud. Choose Read Aloud again to stop.", 6000)


# -------------------------------------------------------------- certificates
def _cert(win) -> None:
    tab = win.tab()
    if tab is None:
        return
    from folio.ui.dialogs.extras import CertSignDialog
    dlg = CertSignDialog(win.settings, win)
    if dlg.exec():
        tab.pdfdoc.ensure_pdf()
        tab.view.set_tool(CertBoxTool(tab.view, win, dlg))
        win.show_message("Drag a box on the page where the signature should appear", 8000)


def _verify(win) -> None:
    tab = win.tab()
    if tab is None:
        return
    from folio.core import certsign
    pd = tab.pdfdoc
    try:
        if pd.path and os.path.exists(pd.path):     # the file itself: unsaved changes are not part of it
            data = Path(pd.path).read_bytes()
        else:
            data = pd.doc.tobytes(encryption=fitz.PDF_ENCRYPT_KEEP)
        infos = certsign.verify(data, pd.password)
    except Exception as e:
        QMessageBox.warning(win, "Check Signatures", str(e))
        return
    if not infos:
        QMessageBox.information(win, "Check Signatures", "This document has no certificate signatures.")
        return
    from folio.ui.dialogs.extras import SignaturesDialog
    SignaturesDialog(infos, win).exec()


def _new_id(win) -> None:
    from folio.ui.dialogs.extras import NewIdDialog
    d = NewIdDialog(win)
    if d.exec() and d.path:
        win.settings.set("cert/pfx", d.path)


# ------------------------------------------------------------- batch, compare
def _batch(win) -> None:
    from folio.ui.dialogs.extras import BatchDialog
    BatchDialog(win).exec()


def _visual(win) -> None:
    tab, pf = win.tab(), "PDF files (*.pdf)"
    start = os.path.dirname(tab.pdfdoc.path) if tab is not None and tab.pdfdoc.path else ""
    a, _ = QFileDialog.getOpenFileName(win, "Older version", start, pf)
    b = QFileDialog.getOpenFileName(win, "Newer version", os.path.dirname(a), pf)[0] if a else ""
    if not b:
        return
    folder = tempfile.mkdtemp(prefix="folio-compare-")
    out = os.path.join(folder, sanitize_filename(f"{Path(a).stem} vs {Path(b).stem}")[:80] + ".pdf")
    from folio.ui.jobs import run_with_progress

    def done(res: dict) -> None:
        if not res["different"]:
            QMessageBox.information(win, "Compare Pages Visually", "The two files look exactly the same.")
            return
        from folio.core.document import PdfDocument
        win.add_document(PdfDocument.from_bytes(Path(res["output"]).read_bytes(), os.path.basename(out)))
        shutil.rmtree(folder, ignore_errors=True)
        win.show_message(f"{len(res['different'])} / {res['pages']} pages look different (see the bookmarks)", 8000)
    run_with_progress(win, win.jobs, "folio.core.compare:visual_compare", "Compare Pages Visually", on_success=done,
                      path_a=a, path_b=b, output=out)


# ------------------------------------------------------------------- updates
class _Check(QObject):
    """Asks GitHub on a plain thread, so closing Folio never has to wait for a slow connection."""
    result = Signal(object)
    failed = Signal(str)

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        from folio.core import updates
        try:
            send, value = self.result, updates.check(__version__)
        except Exception as e:
            send, value = self.failed, str(e)
        try:
            send.emit(value)
        except RuntimeError:        # Folio was closed meanwhile
            pass


def _updates(win, quiet: bool) -> None:
    if quiet:
        today = dt.date.today().isoformat()
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or not win.settings.get("updates/auto", True) or \
                win.settings.get("updates/last", "") == today:
            return
    th = win._update_thread = _Check(win)

    def got(info) -> None:
        win.settings.set("updates/last", dt.date.today().isoformat())
        if info is None:
            if not quiet:
                QMessageBox.information(win, "Check for Updates", f"Folio {__version__} is the newest version.")
            return
        r = QMessageBox.question(win, "Check for Updates", f"Folio {info['version']} is available "
                                 f"({info['size'] // 1048576} MB). Download and install it now?")
        if r == QMessageBox.Yes:
            from folio.ui.jobs import run_with_progress
            run_with_progress(win, win.jobs, "folio.core.updates:download", "Downloading the update",
                              on_success=lambda p: _install_update(win, p), info=info)

    def failed(e: str) -> None:
        if not quiet:
            QMessageBox.information(win, "Check for Updates", f"The download page could not be reached.\n\n{e}")
    th.result.connect(got)
    th.failed.connect(failed)
    th.start()


def _install_update(win, path: str) -> None:
    if win.close_all():
        subprocess.Popen([path, "/SILENT", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"])
        win.close()
