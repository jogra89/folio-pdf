"""Generate sample documents for tests (written to tests/_samples, which is git-ignored)."""
from __future__ import annotations

import os
from pathlib import Path

import pymupdf as fitz

SAMPLES = Path(__file__).parent / "_samples"
ARIAL = r"C:\Windows\Fonts\arial.ttf"

PARAGRAPHS = [
    "Folio renders pages with MuPDF and keeps everything responsive by rendering only what is visible. "
    "This paragraph exists to give the text extraction, selection and search features something to work with.",
    "Quarterly figures improved across all regions. Revenue grew by twelve percent while operating costs "
    "remained flat, which allowed the team to invest in new tooling and faster document workflows.",
    "Η γρήγορη καφέ αλεπού πηδάει πάνω από τον τεμπέλη σκύλο. Καλημέρα κόσμε! Το Folio υποστηρίζει "
    "αναζήτηση χωρίς τόνους, οπότε η λέξη καλημερα βρίσκει και την καλημέρα.",
    "Section summaries: merge, split, compress and convert documents; recognise text in scans with OCR; "
    "annotate, fill forms and sign. Each tool is also available from the command line for batch work.",
    "The quick brown fox jumps over the lazy dog. Pack my box with five dozen liquor jugs. "
    "Sphinx of black quartz, judge my vow. How vexingly quick daft zebras jump!",
]


def _font_kwargs() -> dict:
    return {"fontname": "F0", "fontfile": ARIAL} if os.path.exists(ARIAL) else {"fontname": "helv"}


def make_text_pdf(path: Path | None = None, pages: int = 24) -> Path:
    path = Path(path or SAMPLES / "text.pdf")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    fk = _font_kwargs()
    for i in range(pages):
        landscape = i == 9
        page = doc.new_page(width=842 if landscape else 595, height=595 if landscape else 842)
        w, h = page.rect.width, page.rect.height
        page.insert_text((56, 72), f"Chapter {i + 1}: Testing Folio", fontsize=20, **fk)
        col_w = (w - 56 * 2 - 24) / 2
        body = "\n\n".join(PARAGRAPHS[(i + k) % len(PARAGRAPHS)] for k in range(6))
        page.insert_textbox(fitz.Rect(56, 96, 56 + col_w, h - 60), body, fontsize=10.5, **fk)
        page.insert_textbox(fitz.Rect(56 + col_w + 24, 96, w - 56, h - 60), body, fontsize=10.5, **fk)
        page.insert_text((w / 2 - 20, h - 30), f"Page {i + 1}", fontsize=9, **fk)
        page.draw_rect(fitz.Rect(40, 40, w - 40, h - 40), color=(0.75, 0.75, 0.8), width=0.6)
    # links on page 1: internal + external
    p0 = doc[0]
    p0.insert_text((56, 800), "Go to chapter 3", fontsize=11, color=(0, 0, 1), **fk)
    p0.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(54, 788, 150, 804), "page": 2, "to": fitz.Point(0, 0)})
    p0.insert_text((200, 800), "example.com", fontsize=11, color=(0, 0, 1), **fk)
    p0.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(198, 788, 270, 804), "uri": "https://example.com"})
    doc.set_toc([[1, f"Chapter {i + 1}", i + 1] for i in range(pages)] + ([[2, "Greek section", 3]] if pages > 2 else []))
    if pages > 5:
        doc[5].set_rotation(90)
    if pages > 12:
        doc[12].set_cropbox(fitz.Rect(30, 30, 565, 812))
    doc.set_metadata({"title": "Folio sample", "author": "Folio tests", "subject": "Testing"})
    doc.save(path, garbage=3, deflate=True)
    return path


def make_big_pdf(path: Path | None = None, pages: int = 1500) -> Path:
    path = Path(path or SAMPLES / "big.pdf")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_textbox(fitz.Rect(56, 56, 540, 800), (PARAGRAPHS[i % 5] + "\n\n") * 6, fontsize=10)
        page.insert_text((280, 820), str(i + 1), fontsize=9)
    doc.save(path, garbage=3, deflate=True)
    return path


if __name__ == "__main__":
    print(make_text_pdf())
    print(make_big_pdf())
