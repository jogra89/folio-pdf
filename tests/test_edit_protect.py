import math

import pymupdf as fitz
import pytest

from folio.core import compare as C
from folio.core import edit as E
from folio.core import protect as P
from folio.core import stamping as S
from folio.core.document import PdfDocument


def doc_with_text(rot: int = 0):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Contact: maria@example.com or +30 210 123 4567.", fontsize=12)
    page.insert_text((72, 140), "Card 4111 1111 1111 1111 expires soon.", fontsize=12)
    page.insert_text((72, 180), "The quick brown fox jumps.", fontsize=12, fontname="tiro")
    if rot:
        page.set_rotation(rot)
    return doc


def _displayed_angle(page: fitz.Page, needle: str) -> float:
    """Direction (degrees CCW, as displayed) of the line containing needle."""
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            if needle in "".join(s["text"] for s in ln["spans"]):
                dx, dy = ln["dir"]
                v = fitz.Point(dx, dy) * page.rotation_matrix - fitz.Point(0, 0) * page.rotation_matrix
                return round(math.degrees(math.atan2(-v.y, v.x))) % 360
    raise AssertionError(f"{needle!r} not found")


def test_encrypt_and_remove(tmp_path):
    doc = doc_with_text()
    src = tmp_path / "a.pdf"
    doc.save(src)
    pd = PdfDocument.open(str(src))
    pd.security = P.security_settings("open123", "owner456", {"print"})
    pd.save(str(tmp_path / "enc.pdf"))
    enc = fitz.open(tmp_path / "enc.pdf")
    assert enc.needs_pass and enc.authenticate("open123")
    assert enc.permissions & fitz.PDF_PERM_PRINT and not enc.permissions & fitz.PDF_PERM_COPY
    pd2 = PdfDocument.open(str(tmp_path / "enc.pdf"), "owner456")
    pd2.security = P.remove_security()
    pd2.save(str(tmp_path / "plain.pdf"))
    assert not fitz.open(tmp_path / "plain.pdf").needs_pass
    with pytest.raises(ValueError):
        P.security_settings("", "")


def test_redaction_patterns_and_apply():
    doc = doc_with_text()
    n = P.redact_patterns(doc, ["Email addresses", "Credit card numbers", "Phone numbers"])
    assert n >= 3 and P.pending_count(doc) == n
    P.apply(doc)
    text = doc[0].get_text()
    assert "maria@example.com" not in text and "4111" not in text and "210 123" not in text
    assert "Contact:" in text and "quick brown fox" in text and P.pending_count(doc) == 0


@pytest.mark.parametrize("maker", ["insert_text", "textwriter", "htmlbox", "kerned_tj"])
def test_redaction_keeps_layout(maker):
    """Text after a redacted run must not move. MuPDF 1.28 (PyMuPDF 2.0/2.1) drops the advance of the
    first removed glyph, sliding the rest of the line under the black box - keep PyMuPDF pinned."""
    doc = fitz.open()
    pg = doc.new_page()
    line = "Contact: maria@example.com today and tomorrow."
    if maker == "insert_text":
        pg.insert_text((72, 100), line, fontsize=12)
    elif maker == "textwriter":
        tw = fitz.TextWriter(pg.rect)
        tw.append((72, 100), line, font=fitz.Font("helv"), fontsize=12)
        tw.write_text(pg)
    elif maker == "htmlbox":
        pg.insert_htmlbox(fitz.Rect(72, 72, 520, 200), f"<p style='font-size:12pt'>{line}</p>")
    else:  # word-processor style: one TJ array with kerning numbers
        pg.insert_text((0, 0), " ", fontsize=1)
        doc.update_stream(pg.get_contents()[0], b"BT /helv 12 Tf 72 742 Td [(Contact: ma)-10(ria@exam)20"
                                                b"(ple.com to)-5(day and tomorrow.)] TJ ET")
    before = {w[4]: (w[0], w[1]) for w in pg.get_text("words")}
    P.mark(pg, pg.search_for("maria@example.com"))
    P.apply(doc)
    after = {w[4]: (w[0], w[1]) for w in pg.get_text("words")}
    assert "maria@example.com" not in after
    for word in ("Contact:", "today", "and", "tomorrow."):
        assert abs(after[word][0] - before[word][0]) < 0.05, (word, before[word], after[word])


def test_sanitize():
    doc = doc_with_text()
    doc.set_metadata({"author": "Secret Person", "title": "Internal"})
    doc.embfile_add("notes.txt", b"hidden")
    P.sanitize(doc)
    assert not (doc.metadata or {}).get("author") and doc.embfile_count() == 0


@pytest.mark.parametrize("rot", [0, 90, 270])
def test_watermark_and_header_footer(rot):
    doc = doc_with_text(rot)
    S.add_watermark(doc, "CONFIDENTIAL", size=40, angle=45)
    S.add_header_footer(doc, {"bottom-right": "Page <<page>> of <<pages>>", "top-left": "<<bates>>"},
                        bates_prefix="ACME-", bates_digits=4)
    page = doc[0]
    text = page.get_text()
    assert "CONFIDENTIAL" in text and "Page 1 of 1" in text and "ACME-0001" in text
    assert _displayed_angle(page, "CONFIDENTIAL") == 45
    assert _displayed_angle(page, "Page 1 of 1") == 0
    # footer sits at the bottom of the *displayed* page
    r = page.search_for("Page 1 of 1")[0] * page.rotation_matrix
    assert r.y0 > page.rect.height * 0.85 and r.x1 > page.rect.width * 0.6
    assert S.remove_layer(doc, "Watermark") >= 1
    assert "CONFIDENTIAL" not in doc[0].get_text()


def test_greek_stamps_extract_cleanly():
    """Non-WinAnsi text uses an embedded TrueType font; its ToUnicode must not yield NBSP/soft hyphens."""
    doc = doc_with_text()
    S.add_watermark(doc, "ΕΜΠΙΣΤΕΥΤΙΚΟ - ΜΗ ΔΙΑΝΕΜΕΤΑΙ", size=30)
    S.add_header_footer(doc, {"bottom-center": "Σελίδα <<page>> από <<pages>>"})
    line = E.text_line_at(doc[0], (100, 176))
    E.replace_line(doc[0], line, "Η γρήγορη αλεπού - δοκιμή")
    text = doc[0].get_text()
    assert "ΕΜΠΙΣΤΕΥΤΙΚΟ - ΜΗ ΔΙΑΝΕΜΕΤΑΙ" in text and "Σελίδα 1 από 1" in text
    assert "Η γρήγορη αλεπού - δοκιμή" in text and "\xa0" not in text and "\xad" not in text


def test_replace_line_add_link_crop():
    doc = doc_with_text()
    page = doc[0]
    line = E.text_line_at(page, (100, 176))
    assert line and "quick brown fox" in line["text"]
    E.replace_line(page, line, "The slow red fox sleeps.")
    text = page.get_text()
    assert "slow red fox" in text and "quick brown" not in text and "Contact:" in text
    E.add_link(page, (72, 90, 200, 104), uri="https://example.com")
    assert page.get_links()[0]["uri"] == "https://example.com"
    E.crop_pages(doc, [0], (50, 50, 400, 300))
    assert abs(doc[0].rect.width - 350) < 0.01 and abs(doc[0].rect.height - 250) < 0.01
    d2 = doc_with_text()
    assert E.trim_margins(d2, [0]) == 1 and d2[0].rect.width < 595


def test_compare(tmp_path):
    a, b = fitz.open(), fitz.open()
    a.new_page().insert_text((72, 72), "The contract starts on 1 March and ends in May.", fontsize=11)
    b.new_page().insert_text((72, 72), "The contract starts on 3 March and ends in June 2027.", fontsize=11)
    pa, pb = str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf")
    a.save(pa)
    b.save(pb)
    res = C.compare(pa, pb)
    kinds = {(c.old_text, c.new_text) for c in res["changes"]}
    assert ("1", "3") in kinds and any(c.new_text.endswith("2027.") for c in res["changes"])
    C.mark_differences(pa, pb, str(tmp_path / "ma.pdf"), str(tmp_path / "mb.pdf"), res["changes"])
    assert len(list(fitz.open(tmp_path / "mb.pdf")[0].annots())) == 1
    assert "differences" in C.report_text(res, pa, pb)
