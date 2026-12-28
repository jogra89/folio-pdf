"""Verify the preview and print output without sending a job to a physical printer."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QPageLayout, QPageRanges
from PySide6.QtWidgets import QApplication, QDialog

from folio.core.document import PdfDocument
from folio.ui import printing


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["folio-test", "-platform", "offscreen"])


def test_preview_prints_the_configured_pages(app, tmp_path, monkeypatch):
    output = tmp_path / "printed.pdf"
    pdf = PdfDocument.new_blank(pages=4)
    colors = [(1, 0, 0), (0, 1, 0), (1, 1, 0), (0, 0, 1)]
    for page, color in zip(pdf.doc, colors):
        page.draw_rect(page.rect, fill=color, color=color)

    class SettingsDialog(QDialog):
        def __init__(self, printer, parent):
            super().__init__(parent)
            self.printer = printer

        def setMinMax(self, *_):
            pass

        def setOption(self, *_):
            pass

        def setPrintRange(self, *_):
            pass

        def printRange(self):
            return printing.QAbstractPrintDialog.PageRange

        def exec(self):
            self.printer.setPageRanges(QPageRanges.fromString("2,4"))
            self.printer.setPageOrientation(QPageLayout.Landscape)
            return QDialog.Accepted

    class Preview(printing._PrintPreview):
        def __init__(self, parent, pdfdoc, printer, *args):
            printer.setOutputFormat(printing.QPrinter.PdfFormat)
            printer.setOutputFileName(str(output))
            super().__init__(parent, pdfdoc, printer, *args)

        def exec(self):
            assert self.pages == range(4)
            assert self.source_page.text() == "Document page 2"
            assert not output.exists()
            self._settings()
            assert list(self.pages) == [1, 3]
            assert self.paper.image.width() > self.paper.image.height()
            image = self.paper.image
            assert image.pixelColor(image.width() // 2, image.height() // 2).getRgb()[:3] == (0, 255, 0)
            self.next.click()
            assert self.source_page.text() == "Document page 4"
            assert not output.exists()
            QTimer.singleShot(0, self.print_button.click)
            return super().exec()

    monkeypatch.setattr(printing, "_PrintPreview", Preview)
    monkeypatch.setattr(printing, "QPrintDialog", SettingsDialog)
    try:
        printing.print_document(None, pdf, current_page=1)
        with fitz.open(output) as printed:
            assert len(printed) == 2
            for page, expected in zip(printed, [(0, 255, 0), (0, 0, 255)]):
                assert page.rect.width > page.rect.height
                pixmap = page.get_pixmap()
                actual = pixmap.pixel(pixmap.width // 2, pixmap.height // 2)
                assert actual == pytest.approx(expected, abs=3)
    finally:
        pdf.close()


def test_cancel_preview_does_not_create_output(app, tmp_path, monkeypatch):
    output = tmp_path / "cancelled.pdf"
    pdf = PdfDocument.new_blank()

    class Preview(printing._PrintPreview):
        def __init__(self, parent, pdfdoc, printer, *args):
            printer.setOutputFormat(printing.QPrinter.PdfFormat)
            printer.setOutputFileName(str(output))
            super().__init__(parent, pdfdoc, printer, *args)

        def exec(self):
            QTimer.singleShot(0, self.reject)
            return super().exec()

    monkeypatch.setattr(printing, "_PrintPreview", Preview)
    try:
        printing.print_document(None, pdf)
        assert not output.exists()
    finally:
        pdf.close()
