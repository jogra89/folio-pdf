import os

import pymupdf as fitz
import pytest

from folio.core.document import PasswordRequired, PdfDocument
from folio.core.search import SearchOptions, search_page
from folio.core.textmodel import PageText
from folio.util import PageRangeError, format_page_ranges, parse_page_ranges, sanitize_filename
from tests.samples import make_text_pdf


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    return make_text_pdf(tmp_path_factory.mktemp("s") / "text.pdf")


def test_page_ranges():
    assert parse_page_ranges("1-3, 5", 10) == [0, 1, 2, 4]
    assert parse_page_ranges("8-", 10) == [7, 8, 9]
    assert parse_page_ranges("-2", 10) == [0, 1]
    assert parse_page_ranges("3-1", 10) == [2, 1, 0]
    assert parse_page_ranges("odd", 5) == [0, 2, 4]
    assert parse_page_ranges("even", 5) == [1, 3]
    assert parse_page_ranges("last", 5) == [4]
    assert parse_page_ranges("", 3) == [0, 1, 2]
    with pytest.raises(PageRangeError):
        parse_page_ranges("12", 10)
    with pytest.raises(PageRangeError):
        parse_page_ranges("abc", 10)
    assert format_page_ranges([0, 1, 2, 4, 6, 7]) == "1-3, 5, 7-8"


def test_sanitize_filename():
    assert sanitize_filename('a<b>:c"?.pdf') == "a_b__c__.pdf"
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("  ") == "untitled"


def test_open_and_sizes(sample):
    pd = PdfDocument.open(str(sample))
    assert pd.page_count == 24
    sizes = pd.page_sizes()
    assert sizes[5] == (842.0, 595.0)  # rotated portrait page displays landscape
    assert sizes[9] == (842.0, 595.0)  # landscape page
    assert sizes[12] == (535.0, 782.0)  # cropped page
    assert not pd.modified
    assert pd.file_backed is False  # small files are read into memory (no file lock)


def test_textmodel_selection(sample):
    doc = fitz.open(sample)
    pt = PageText(doc[0])
    assert not pt.empty
    assert "Chapter 1" in pt.text
    first = pt.lines[0]
    caret = pt.caret_at(first.x0 + 1, (first.y0 + first.y1) / 2)
    assert caret == first.start
    a, b = pt.word_range(first.start + 1)
    assert pt.text[a:b] == "Chapter"
    rects = pt.rects_for_range(first.start, first.end)
    assert len(rects) == 1 and rects[0].width > 50


def test_search_accent_and_case_insensitive(sample):
    doc = fitz.open(sample)
    page = doc[2]
    hits = search_page(page, SearchOptions("καλημερα"))
    assert hits, "accent-insensitive Greek search should match 'Καλημέρα'"
    hits_cs = search_page(page, SearchOptions("καλημερα", ignore_accents=False))
    texts = [h.context[1].lower() for h in hits_cs]
    assert all("έ" not in t for t in texts)
    assert search_page(page, SearchOptions("QUICK BROWN"))
    assert not search_page(page, SearchOptions("QUICK BROWN", case_sensitive=True))
    assert search_page(page, SearchOptions(r"tw\w+ percent", regex=True))
    assert search_page(page, SearchOptions("fox", whole_words=True))
    assert not search_page(page, SearchOptions("fo", whole_words=True))
    # phrases match across line breaks
    assert search_page(page, SearchOptions("operating costs remained flat"))


def test_edit_undo_redo_save(sample, tmp_path):
    pd = PdfDocument.open(str(sample))
    events = []
    pd.add_listener(lambda kind, pages: events.append(kind))
    with pd.edit("Rotate", kind="structure"):
        pd.doc[0].set_rotation(90)
    assert pd.modified and pd.can_undo and pd.doc[0].rotation == 90
    assert pd.undo() == "Rotate"
    assert pd.doc[0].rotation == 0 and not pd.modified
    assert pd.redo() == "Rotate"
    assert pd.doc[0].rotation == 90
    # failed edit rolls back
    with pytest.raises(RuntimeError):
        with pd.edit("Broken"):
            pd.doc.delete_page(0)
            raise RuntimeError("boom")
    assert pd.page_count == 24
    out = tmp_path / "out.pdf"
    pd.save(str(out))
    assert not pd.modified and pd.path == str(out)
    assert fitz.open(out)[0].rotation == 90
    # save again in place (document now memory backed) must work on Windows
    with pd.edit("Delete page", kind="structure"):
        pd.doc.delete_page(-1)
    pd.save()
    assert fitz.open(out).page_count == 23
    assert "structure" in events and "reload" in events


def test_password(tmp_path, sample):
    doc = fitz.open(sample)
    enc = tmp_path / "enc.pdf"
    doc.save(enc, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    with pytest.raises(PasswordRequired):
        PdfDocument.open(str(enc))
    with pytest.raises(PasswordRequired) as e:
        PdfDocument.open(str(enc), "nope")
    assert e.value.wrong
    pd = PdfDocument.open(str(enc), "secret")
    with pd.edit("Rotate"):
        pd.doc[1].set_rotation(180)
    pd.undo()
    pd.redo()  # snapshot of an encrypted document must re-authenticate
    out = tmp_path / "enc2.pdf"
    pd.save(str(out))
    assert fitz.open(out).needs_pass  # encryption kept


def test_non_pdf_converted_on_edit(tmp_path):
    img = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 200, 100), 0)
    img.clear_with(200)
    p = tmp_path / "pic.png"
    img.save(p)
    pd = PdfDocument.open(str(p))
    assert not pd.is_pdf
    with pd.edit("Rotate"):
        pd.doc[0].set_rotation(90)
    assert pd.is_pdf and pd.converted_from == "PNG"
    out = pd.save(str(tmp_path / "pic.pdf"))
    assert os.path.exists(out) and pd.converted_from is None
