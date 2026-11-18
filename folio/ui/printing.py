"""Printing through the system print dialog (pages rasterised at up to 300 dpi)."""
from __future__ import annotations

import pymupdf as fitz
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtPrintSupport import QAbstractPrintDialog, QPrintDialog, QPrinter
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from folio.ui.render import pixmap_to_qimage


def print_document(parent, pdfdoc, current_page: int = 0, selected_pages: list[int] | None = None) -> None:
    doc = pdfdoc.doc
    n = doc.page_count
    printer = QPrinter(QPrinter.HighResolution)
    printer.setDocName(pdfdoc.display_name)
    printer.setFromTo(1, n)
    dlg = QPrintDialog(printer, parent)
    dlg.setWindowTitle(f"Print {pdfdoc.display_name}")
    dlg.setMinMax(1, n)
    dlg.setOption(QAbstractPrintDialog.PrintCurrentPage, True)
    dlg.setOption(QAbstractPrintDialog.PrintPageRange, True)
    dlg.setOption(QAbstractPrintDialog.PrintSelection, bool(selected_pages))
    if dlg.exec() != QPrintDialog.Accepted:
        return
    rng = dlg.printRange()
    if rng == QAbstractPrintDialog.CurrentPage:
        pages = [current_page]
    elif rng == QAbstractPrintDialog.Selection and selected_pages:
        pages = list(selected_pages)
    elif rng == QAbstractPrintDialog.PageRange:
        pages = list(range(max(1, printer.fromPage()) - 1, min(n, printer.toPage())))
    else:
        pages = list(range(n))
    if printer.pageOrder() == QPrinter.LastPageFirst:
        pages.reverse()
    if not pages:
        return
    painter = QPainter()
    if not painter.begin(printer):
        QMessageBox.warning(parent, "Print", "Could not start the print job.")
        return
    prog = QProgressDialog("Printing…", "Cancel", 0, len(pages), parent)
    prog.setWindowModality(Qt.WindowModal)
    prog.setMinimumDuration(400)
    dpi = min(printer.resolution(), 300)
    target = printer.pageRect(QPrinter.DevicePixel)
    tw, th = target.width(), target.height()
    try:
        for i, pno in enumerate(pages):
            if prog.wasCanceled():
                printer.abort()
                break
            if i:
                printer.newPage()
            page = doc.load_page(pno)
            pr = page.rect
            rotate = (pr.width > pr.height) != (tw > th)
            mat = fitz.Matrix(dpi / 72, dpi / 72)
            if rotate:
                mat = mat.prerotate(90)
            pix = page.get_pixmap(matrix=mat, alpha=False, annots=True)
            img = pixmap_to_qimage(pix)
            k = min(tw / img.width(), th / img.height())
            w, h = img.width() * k, img.height() * k
            painter.drawImage(QRectF((tw - w) / 2, (th - h) / 2, w, h), img)
            prog.setValue(i + 1)
            QApplication.processEvents()
    finally:
        painter.end()
        prog.close()
