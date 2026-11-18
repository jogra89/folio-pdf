import os
import zipfile

import pymupdf as fitz
import pytest

from folio.core.convert import tools
from folio.core.convert.create import any_to_pdf, create_pdf, images_to_pdf, text_to_pdf
from folio.core.convert.export import export_document
from folio.core.optimize import compress
from tests.samples import make_text_pdf


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return str(make_text_pdf(tmp_path_factory.mktemp("cv") / "text.pdf", pages=4))


@pytest.fixture(scope="module")
def table_pdf(tmp_path_factory):
    path = tmp_path_factory.mktemp("tb") / "table.pdf"
    doc = fitz.open()
    page = doc.new_page()
    rows = [["Item", "Qty", "Price"], ["Paper", "12", "1,250.50"], ["Ink", "3", "89.90"], ["Pens", "40", "12.00"]]
    x0, y0, cw, rh = 72, 100, 140, 24
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            rect = fitz.Rect(x0 + c * cw, y0 + r * rh, x0 + (c + 1) * cw, y0 + (r + 1) * rh)
            page.draw_rect(rect, color=(0, 0, 0), width=0.8)
            page.insert_text((rect.x0 + 6, rect.y1 - 8), val, fontsize=11)
    doc.save(str(path))
    return str(path)


def test_docx(sample, tmp_path):
    out = str(tmp_path / "out.docx")
    res = export_document(sample, out, "docx", pages=[0, 1])
    assert res["pages"] == 2 and os.path.getsize(out) > 2000
    with zipfile.ZipFile(out) as z:  # text may live in body paragraphs, tables or text boxes
        xml = z.read("word/document.xml").decode("utf-8")
    assert "Chapter 1" in xml and "Testing Folio" in xml and "\xa0" not in xml


def test_xlsx_tables(table_pdf, tmp_path):
    out = str(tmp_path / "t.xlsx")
    res = export_document(table_pdf, out, "xlsx")
    assert res["tables"] == 1
    import openpyxl
    ws = openpyxl.load_workbook(out).worksheets[0]
    values = [[c.value for c in row] for row in ws.iter_rows()]
    assert values[0] == ["Item", "Qty", "Price"]
    assert values[1] == ["Paper", 12, 1250.5]


def test_pptx(sample, tmp_path):
    out = str(tmp_path / "s.pptx")
    export_document(sample, out, "pptx", pages=[0, 2])
    from pptx import Presentation
    prs = Presentation(out)
    assert len(prs.slides) == 2
    texts = [sh.text_frame.text for sh in prs.slides[0].shapes if sh.has_text_frame]
    assert any("Chapter 1" in t for t in texts)


def test_images_text_html_md_json(sample, tmp_path):
    r = export_document(sample, str(tmp_path / "img" / "pg.png"), "png", pages=[0, 1], options={"dpi": 72})
    assert len(r["files"]) == 2 and all(os.path.exists(f) for f in r["files"])
    r = export_document(sample, str(tmp_path / "img" / "pg.jpg"), "jpg", pages=[0], options={"dpi": 72})
    assert r["files"][0].endswith("pg.jpg")
    r = export_document(sample, str(tmp_path / "all.tiff"), "tiff", options={"dpi": 50})
    from PIL import Image
    assert Image.open(r["files"][0]).n_frames == 4
    for fmt, needle in (("txt", "Chapter 1"), ("html", "Chapter 1"), ("md", "Chapter 1"), ("json", "Chapter 1")):
        out = str(tmp_path / f"o.{fmt}")
        export_document(sample, out, fmt, pages=[0])
        assert needle in open(out, encoding="utf-8").read(), fmt


def test_extract_images_and_images_to_pdf(tmp_path):
    from PIL import Image
    img = tmp_path / "photo.jpg"
    Image.new("RGB", (640, 480), (200, 80, 40)).save(img, quality=90)
    png = tmp_path / "pic.png"
    Image.new("RGBA", (300, 200), (0, 128, 255, 128)).save(png)
    out = str(tmp_path / "imgs.pdf")
    res = images_to_pdf([str(img), str(png)], out, paper="A4")
    doc = fitz.open(out)
    assert res["pages"] == 2 and doc[0].rect.width == 842  # landscape photo -> landscape A4
    xref = doc[0].get_images()[0][0]
    assert doc.extract_image(xref)["ext"] in ("jpeg", "jpg")  # JPEG embedded without re-encoding
    r = export_document(out, str(tmp_path / "ex" / "x.png"), "images")
    assert len(r["files"]) == 2


def test_text_to_pdf_and_create(tmp_path):
    t = tmp_path / "notes.txt"
    t.write_text("Γεια σου κόσμε\n" + "line\n" * 200, encoding="utf-8")
    res = text_to_pdf(str(t), str(tmp_path / "notes.pdf"))
    doc = fitz.open(res["output"])
    assert res["pages"] >= 2 and "Γεια σου κόσμε" in doc[0].get_text()
    from PIL import Image
    Image.new("RGB", (100, 100), "white").save(tmp_path / "a.png")
    res = create_pdf([str(t), str(tmp_path / "a.png")], str(tmp_path / "combined.pdf"))
    assert fitz.open(res["output"]).page_count == doc.page_count + 1 and not res["errors"]


@pytest.mark.skipif(not tools.edge(), reason="Edge not available")
def test_html_to_pdf(tmp_path):
    h = tmp_path / "page.html"
    h.write_text("<html><body><h1>Hello Folio</h1><p>Καλημέρα από HTML</p></body></html>", encoding="utf-8")
    res = any_to_pdf(str(h), str(tmp_path / "page.pdf"))
    assert "Hello Folio" in fitz.open(res["output"])[0].get_text()


@pytest.mark.skipif(not (tools.ms_office("Word") or tools.libreoffice()), reason="no Office suite")
def test_office_to_pdf(tmp_path):
    import docx
    d = docx.Document()
    d.add_heading("Quarterly report", 1)
    d.add_paragraph("Η αναφορά δημιουργήθηκε αυτόματα.")
    src = tmp_path / "report.docx"
    d.save(src)
    res = any_to_pdf(str(src), str(tmp_path / "report.pdf"))
    text = fitz.open(res["output"])[0].get_text()
    assert "Quarterly report" in text and "αναφορά" in text, res


@pytest.mark.skipif(not tools.ghostscript(), reason="Ghostscript not installed")
def test_pdfa(sample, tmp_path):
    out = str(tmp_path / "a.pdf")
    export_document(sample, out, "pdfa", pages=[0])
    doc = fitz.open(out)
    assert "OutputIntents" in doc.xref_object(doc.pdf_catalog())


def test_compress(tmp_path):
    doc = fitz.open()
    for i in range(3):
        page = doc.new_page()
        pix = fitz.Pixmap(fitz.csRGB, 1600, 2000, bytes([(x * 7 + i) % 256 for x in range(1600 * 2000 * 3 // 64)]) * 64, 0)
        page.insert_image(page.rect, pixmap=pix)
    src = str(tmp_path / "big.pdf")
    doc.save(src)
    res = compress(src, str(tmp_path / "small.pdf"), preset="screen", engine="folio")
    assert res["after"] < res["before"] * 0.6, res
    assert fitz.open(res["output"]).page_count == 3
    # lossless never grows a file
    res2 = compress(res["output"], str(tmp_path / "again.pdf"), preset="lossless", engine="folio")
    assert res2["after"] <= res2["before"]
