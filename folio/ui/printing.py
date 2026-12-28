"""Folio print preview and system printer settings."""
from __future__ import annotations

import pymupdf as fitz
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtPrintSupport import QAbstractPrintDialog, QPrintDialog, QPrinter
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QMessageBox, QProgressDialog, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from folio.ui.render import pixmap_to_qimage


def _centered_rect(width: float, height: float, area: QRectF) -> QRectF:
    scale = min(area.width() / width, area.height() / height)
    rect = QRectF(0, 0, width * scale, height * scale)
    rect.moveCenter(area.center())
    return rect


def _draw_page(painter, page, area: QRectF, dpi: float, grayscale: bool) -> None:
    size = page.rect
    rotate = (size.width > size.height) != (area.width() > area.height())
    matrix = fitz.Matrix(dpi / 72, dpi / 72)
    if rotate:
        matrix.prerotate(90)
    colorspace = fitz.csGRAY if grayscale else fitz.csRGB
    pix = page.get_pixmap(matrix=matrix, colorspace=colorspace, alpha=False, annots=True)
    image = pixmap_to_qimage(pix)
    width, height = (size.height, size.width) if rotate else (size.width, size.height)
    painter.drawImage(_centered_rect(width, height, area), image)


def _pages_to_print(printer, print_range, count: int, current: int, selected: list[int]):
    if print_range == QAbstractPrintDialog.CurrentPage:
        pages = [current]
    elif print_range == QAbstractPrintDialog.Selection and selected:
        pages = selected
    elif print_range == QAbstractPrintDialog.PageRange:
        pages = [page for span in printer.pageRanges().toRangeList()
                 for page in range(max(1, span.from_) - 1, min(count, span.to))]
    else:
        pages = range(count)
    return pages[::-1] if printer.pageOrder() == QPrinter.LastPageFirst else pages


class _PaperView(QWidget):
    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.setMinimumSize(320, 280)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), self.palette().midlight())
        if not self.image.isNull():
            area = QRectF(self.rect()).adjusted(12, 12, -12, -12)
            paper = _centered_rect(self.image.width(), self.image.height(), area)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(paper, self.image)
        painter.end()


class _PrintPreview(QDialog):
    def __init__(self, parent, pdfdoc, printer, current_page: int, selected_pages: list[int]):
        super().__init__(parent)
        self.doc = pdfdoc.doc
        self.printer = printer
        self.current_page = current_page
        self.selected_pages = selected_pages
        self.print_range = QAbstractPrintDialog.AllPages
        self.pages = _pages_to_print(printer, self.print_range, self.doc.page_count,
                                     current_page, selected_pages)
        self.setWindowTitle(f"Print preview — {pdfdoc.display_name}")
        self.resize(650, 700)

        self.destination = QLabel()
        self.destination.setTextFormat(Qt.PlainText)
        self.destination.setWordWrap(True)
        settings = QPushButton("Printer settings…")
        settings.setToolTip("Apply the printer settings, then print from the Folio preview.")
        settings.clicked.connect(self._settings)
        destination_row = QHBoxLayout()
        destination_row.addWidget(self.destination, 1)
        destination_row.addWidget(settings)

        self.paper = _PaperView()
        self.page_error = QLabel("Could not render the print preview.")
        self.page_error.hide()
        self.previous = QPushButton("Previous")
        self.next = QPushButton("Next")
        self.position = QSpinBox()
        self.position.setAccessibleName("Preview sheet")
        self.position.setKeyboardTracking(False)
        self.position.valueChanged.connect(self._show_page)
        self.previous.clicked.connect(self.position.stepDown)
        self.next.clicked.connect(self.position.stepUp)
        self.page_count = QLabel()
        self.source_page = QLabel()
        navigation = QHBoxLayout()
        navigation.addStretch()
        for item in (self.previous, self.position, self.page_count, self.next):
            navigation.addWidget(item)
        navigation.addStretch()

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.print_button = buttons.addButton("Print", QDialogButtonBox.AcceptRole)
        self.print_button.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(destination_row)
        layout.addWidget(self.paper, 1)
        layout.addWidget(self.page_error, alignment=Qt.AlignHCenter)
        layout.addLayout(navigation)
        layout.addWidget(self.source_page, alignment=Qt.AlignHCenter)
        layout.addWidget(buttons)
        self._refresh(self.pages.index(current_page) + 1 if current_page in self.pages else 1)

    def _settings(self) -> None:
        dlg = QPrintDialog(self.printer, self)
        dlg.setMinMax(1, self.doc.page_count)
        dlg.setOption(QAbstractPrintDialog.PrintCurrentPage, True)
        dlg.setOption(QAbstractPrintDialog.PrintPageRange, True)
        dlg.setOption(QAbstractPrintDialog.PrintSelection, bool(self.selected_pages))
        dlg.setPrintRange(self.print_range)
        if dlg.exec() == QPrintDialog.Accepted:
            self.print_range = dlg.printRange()
            self.pages = _pages_to_print(self.printer, self.print_range, self.doc.page_count,
                                         self.current_page, self.selected_pages)
            self._refresh()
        dlg.deleteLater()

    def _refresh(self, position: int = 1) -> None:
        if self.printer.outputFileName():
            self.destination.setText(self.printer.outputFileName())
        else:
            self.destination.setText(self.printer.printerName() or "No printer selected")
        self.position.blockSignals(True)
        self.position.setRange(1, max(1, len(self.pages)))
        self.position.setValue(position)
        self.position.blockSignals(False)
        self.position.setEnabled(len(self.pages) > 1)
        self.page_count.setText(f"of {len(self.pages)}")
        self._show_page(self.position.value())

    def _show_page(self, position: int) -> None:
        self.previous.setEnabled(position > 1)
        self.next.setEnabled(position < len(self.pages))
        self.paper.image = QImage()
        self.page_error.hide()
        ready = bool(self.printer.printerName() or self.printer.outputFileName())
        self.print_button.setEnabled(bool(self.pages) and self.printer.isValid() and ready)
        if self.pages:
            pno = self.pages[position - 1]
            self.source_page.setText(f"Document page {pno + 1}")
            try:
                self.paper.image = _preview_sheet(self.printer, self.doc.load_page(pno))
            except Exception:
                self.page_error.show()
                self.print_button.setEnabled(False)
        else:
            self.source_page.clear()
        self.paper.update()


def _preview_sheet(printer, page) -> QImage:
    layout = printer.pageLayout()
    paper = layout.fullRectPoints()
    printable = layout.paintRectPoints()
    scale = 1000 / max(paper.width(), paper.height())
    image = QImage(round(paper.width() * scale), round(paper.height() * scale), QImage.Format_RGB32)
    image.fill(Qt.white)
    area = QRectF(printable.x() * scale, printable.y() * scale,
                  printable.width() * scale, printable.height() * scale)
    dpi = min(144, 72 * 1200 / max(page.rect.width, page.rect.height))
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        _draw_page(painter, page, area, dpi, printer.colorMode() == QPrinter.GrayScale)
    finally:
        painter.end()
    return image


def print_document(parent, pdfdoc, current_page: int = 0, selected_pages: list[int] | None = None) -> None:
    doc = pdfdoc.doc
    if not doc.page_count:
        return
    printer = QPrinter(QPrinter.HighResolution)
    printer.setDocName(pdfdoc.display_name)
    printer.setFromTo(1, doc.page_count)
    preview = _PrintPreview(parent, pdfdoc, printer, current_page, selected_pages or [])
    accepted = preview.exec() == QDialog.Accepted and preview.print_button.isEnabled()
    pages = preview.pages
    preview.deleteLater()
    if not accepted:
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
    area = QRectF(0, 0, target.width(), target.height())
    grayscale = printer.colorMode() == QPrinter.GrayScale
    error = False
    try:
        for i, pno in enumerate(pages):
            if prog.wasCanceled():
                printer.abort()
                break
            if i and not printer.newPage():
                raise RuntimeError("Could not start the next print page.")
            _draw_page(painter, doc.load_page(pno), area, dpi, grayscale)
            prog.setValue(i + 1)
            QApplication.processEvents()
    except Exception:
        printer.abort()
        error = True
    finally:
        painter.end()
        prog.close()
        prog.deleteLater()
    if error:
        QMessageBox.warning(parent, "Print", "Could not complete the print job.")
