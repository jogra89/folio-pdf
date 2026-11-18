import pymupdf as fitz

from folio.core import annotations as A
from folio.core import forms as F


def page_with_text():
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Highlight this important sentence please.", fontsize=12)
    return doc, page


def test_create_list_and_edit():
    doc, page = page_with_text()
    rects = page.search_for("important sentence")
    A.add_markup(page, "highlight", rects, (1, 0.9, 0.2), "Tester")
    A.add_markup(page, "underline", rects, (0, 0.6, 0), "Tester")
    A.add_note(page, (300, 100), "Check this", "Tester")
    tb = A.add_textbox(page, (72, 150, 300, 200), "Γεια σου κόσμε", "Tester", fontsize=14, color=(0.8, 0, 0))
    ink = A.add_ink(page, [[(100, 300), (150, 330), (200, 300)]], (0, 0, 1), 2.0, "Tester")
    A.add_shape(page, "rect", (300, 300), (400, 360), (1, 0, 0), 1.5, "Tester")
    A.add_shape(page, "arrow", (300, 400), (450, 420), (0, 0, 0), 1.0, "Tester")
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 20), 0)
    pix.clear_with(50)
    A.add_stamp(page, (72, 500, 192, 560), pix, "Tester")
    A.add_stamp(page, (300, 500, 500, 560), fitz.STAMP_Approved, "Tester")
    items = A.list_annotations(doc)
    names = [i.name for i in items]
    assert names.count("Highlight") == 1 and "Text box" in names and "Drawing" in names and names.count("Stamp") == 2
    hl = next(i for i in items if i.name == "Highlight")
    assert "important sentence" in hl.content and hl.author == "Tester"
    # text box: style read back, content edit keeps style
    fs, col = A.textbox_style(tb)
    assert fs == 14 and abs(col[0] - 0.8) < 0.01
    tb2 = A.set_content(tb, "Καλημέρα")
    assert "Καλημέρα" in page.get_text("text", clip=tb2.rect)
    assert A.textbox_style(tb2)[0] == 14
    # move ink (recreated) and rect shape
    before = fitz.Rect(ink.rect)
    ink2 = A.move(page, ink, 50, 20)
    assert abs(ink2.rect.x0 - before.x0 - 50) < 1 and abs(ink2.rect.y0 - before.y0 - 20) < 1
    sq = next(a for a in page.annots() if a.type[0] == fitz.PDF_ANNOT_SQUARE)
    sq = A.resize(page, sq, (300, 300, 500, 400))
    assert abs(sq.rect.width - 200) < 3
    A.restyle(sq, stroke=(0, 0, 1), opacity=0.5, width=3)
    assert abs(sq.opacity - 0.5) < 0.01 and sq.colors["stroke"] == [0.0, 0.0, 1.0] or tuple(sq.colors["stroke"]) == (0, 0, 1)
    tb3 = A.restyle(tb2, fontsize=20)
    assert A.textbox_style(tb3)[0] == 20


def test_forms_fill_export_flatten(tmp_path):
    doc = fitz.open()
    page = doc.new_page()
    F.add_field(page, "text", (72, 72, 300, 92), name="name")
    F.add_field(page, "checkbox", (72, 110, 86, 124), name="agree")
    F.add_field(page, "combo", (72, 140, 200, 160), name="city", choices=["Athens", "Patras", "Volos"])
    F.add_field(page, "radio", (72, 180, 86, 194), group="size")
    ws = F.page_widgets(page)
    assert len(ws) == 4
    xref_name = next(x for x, t, r, n in ws if n == "name")
    F.set_value(page, xref_name, "Γιάννης")
    xref_cb = next(x for x, t, r, n in ws if n == "agree")
    assert F.toggle(page, xref_cb) is True
    F.set_value(page, next(x for x, t, r, n in ws if n == "city"), "Patras")
    data = F.export_data(doc)
    assert data["name"] == "Γιάννης" and data["agree"] is True and data["city"] == "Patras"
    path = tmp_path / "data.json"
    F.save_json(doc, str(path))
    assert F.reset(doc) >= 3 and F.export_data(doc)["name"] == ""
    assert F.load_json(doc, str(path)) >= 3 and F.export_data(doc)["name"] == "Γιάννης"
    F.flatten(doc)
    assert not list(doc[0].widgets()) and "Γιάννης" in doc[0].get_text()
