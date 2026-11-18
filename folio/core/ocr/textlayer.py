"""Invisible OCR text layer ("sandwich" PDF) using a glyph-less CID font.

Same technique as Tesseract's PDF renderer / OCRmyPDF: every Unicode character maps to one empty
glyph of width 0.5 em, the ToUnicode map is the identity, so the text is selectable, searchable and
copyable in any script while drawing nothing (text render mode 3). Each word is positioned with its
own text matrix and horizontally scaled (Tz) to cover exactly the word's area on the image.

Our layer is a separate content stream starting with /FolioOCR BMC, so it can be removed again
(redo OCR) without touching the page's real content.
"""
from __future__ import annotations

import math
from functools import lru_cache

import pymupdf as fitz

MARK = b"/FolioOCR BMC"
FONT_RES = "FolioOCR"

TOUNICODE = b"""/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /Adobe-Identity-UCS def
/CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
1 beginbfrange
<0000> <FFFF> <0000>
endbfrange
endcmap
CMapName currentdict /CMap defineresource pop
end
end
"""


@lru_cache(maxsize=1)
def glyphless_ttf() -> bytes:
    """A 2-glyph TrueType font (.notdef + one empty glyph, 500/1000 em wide)."""
    import io
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder([".notdef", "space"])
    fb.setupCharacterMap({0x20: "space"})
    empty = TTGlyphPen(None).glyph()
    fb.setupGlyf({".notdef": empty, "space": empty})
    fb.setupHorizontalMetrics({".notdef": (500, 0), "space": (500, 0)})
    fb.setupHorizontalHeader(ascent=1000, descent=0)
    fb.setupNameTable({"familyName": "GlyphLessFont", "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=1000, sTypoDescender=0, usWinAscent=1000, usWinDescent=0)
    fb.setupPost()
    buf = io.BytesIO()
    fb.save(buf)
    return buf.getvalue()


def create_font(doc: fitz.Document) -> int:
    """Add the glyph-less Type0 font objects to the document; returns the font dict xref."""
    def new_stream(data: bytes, extra: str = "") -> int:
        x = doc.get_new_xref()
        doc.update_object(x, f"<<{extra}>>")
        doc.update_stream(x, data, new=True, compress=True)
        return x

    ttf = glyphless_ttf()
    ff = new_stream(ttf)
    doc.xref_set_key(ff, "Length1", str(len(ttf)))
    desc = doc.get_new_xref()
    doc.update_object(desc, f"<</Type/FontDescriptor/FontName/GlyphLessFont/Flags 5/FontBBox[0 0 500 1000]"
                            f"/ItalicAngle 0/Ascent 1000/Descent 0/CapHeight 1000/StemV 80/FontFile2 {ff} 0 R>>")
    cidmap = new_stream(b"\x00\x01" * 65536)
    tou = new_stream(TOUNICODE)
    cid = doc.get_new_xref()
    doc.update_object(cid, f"<</Type/Font/Subtype/CIDFontType2/BaseFont/GlyphLessFont"
                           f"/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>"
                           f"/FontDescriptor {desc} 0 R/DW 500/CIDToGIDMap {cidmap} 0 R>>")
    t0 = doc.get_new_xref()
    doc.update_object(t0, f"<</Type/Font/Subtype/Type0/BaseFont/GlyphLessFont/Encoding/Identity-H"
                          f"/DescendantFonts[{cid} 0 R]/ToUnicode {tou} 0 R>>")
    return t0


def _inherited_resources(doc: fitz.Document, page_xref: int) -> str | None:
    x = page_xref
    for _ in range(64):
        t, v = doc.xref_get_key(x, "Parent")
        if t != "xref":
            return None
        x = int(v.split()[0])
        t, v = doc.xref_get_key(x, "Resources")
        if t in ("xref", "dict"):
            return v
    return None


def add_font_resource(doc: fitz.Document, page: fitz.Page, font_xref: int, name: str = FONT_RES) -> None:
    px = page.xref
    t, v = doc.xref_get_key(px, "Resources")
    if t == "null":
        inherited = _inherited_resources(doc, px)
        doc.xref_set_key(px, "Resources", inherited or "<<>>")
        t, v = doc.xref_get_key(px, "Resources")
    if t == "xref":
        target, prefix = int(v.split()[0]), ""
    else:
        target, prefix = px, "Resources/"
    ft, fv = doc.xref_get_key(target, prefix + "Font")
    ref = f"{font_xref} 0 R"
    if ft == "xref":
        doc.xref_set_key(int(fv.split()[0]), name, ref)
    elif ft == "dict":
        doc.xref_set_key(target, f"{prefix}Font/{name}", ref)
    else:
        doc.xref_set_key(target, prefix + "Font", f"<</{name} {ref}>>")


def _hex_utf16(text: str) -> str:
    out = []
    for ch in text:
        cp = ord(ch)
        out.append(f"{cp:04X}" if cp <= 0xFFFF and not 0xD800 <= cp <= 0xDFFF else "FFFD")
    return "".join(out)


def build_stream(words: list[tuple]) -> bytes:
    """words: (text, x, y, cos, sin, fontsize, hscale%) in PDF user space."""
    parts = [MARK.decode(), "\nq\nBT\n3 Tr\n"]
    cur_fs = None
    for text, x, y, c, s, fs, tz in words:
        if not text:
            continue
        if fs != cur_fs:
            parts.append(f"/{FONT_RES} {fs:.2f} Tf\n")
            cur_fs = fs
        parts.append(f"{c:.5f} {s:.5f} {-s:.5f} {c:.5f} {x:.2f} {y:.2f} Tm {tz:.2f} Tz <{_hex_utf16(text)}> Tj\n")
    parts.append("ET\nQ\nEMC\n")
    return "".join(parts).encode("ascii")


def add_text_layer(doc: fitz.Document, page: fitz.Page, font_xref: int, words: list[tuple]) -> None:
    if not words:
        return
    add_font_resource(doc, page, font_xref)
    page.wrap_contents()  # make sure our text starts from the default graphics state
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, build_stream(words), new=True, compress=True)
    contents = page.get_contents()
    arr = " ".join(f"{x} 0 R" for x in contents + [xref])
    doc.xref_set_key(page.xref, "Contents", f"[{arr}]")


def remove_ocr_layer(doc: fitz.Document, page: fitz.Page) -> bool:
    """Remove Folio OCR layers from a page. Returns True if something was removed."""
    contents = page.get_contents()
    keep = []
    removed = False
    for x in contents:
        try:
            data = doc.xref_stream(x) or b""
        except Exception:
            data = b""
        if data.lstrip().startswith(MARK):
            removed = True
            continue
        keep.append(x)
    if removed:
        doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in keep) + "]")
    return removed


def strip_invisible_text(page: fitz.Page) -> bool:
    """Remove text when *all* text on the page is invisible (another tool's OCR layer)."""
    trace = page.get_texttrace()
    if not trace or any(s["type"] != 3 for s in trace):
        return False
    page.add_redact_annot(page.rect)
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                          text=fitz.PDF_REDACT_TEXT_REMOVE)
    return True


def word_placement(p_start: fitz.Point, p_end: fitz.Point, p_top: fitz.Point, nchars: int) -> tuple:
    """From baseline start/end and top-left points (PDF space) -> (x, y, cos, sin, fontsize, Tz)."""
    dx, dy = p_end.x - p_start.x, p_end.y - p_start.y
    width = math.hypot(dx, dy)
    height = math.hypot(p_top.x - p_start.x, p_top.y - p_start.y)
    if width <= 0 or height <= 0:
        return None
    c, s = dx / width, dy / width
    fs = max(1.0, min(height, 600.0))
    tz = 100.0 * width / max(1, nchars) / (0.5 * fs)
    return p_start.x, p_start.y, c, s, round(fs, 2), max(1.0, min(tz, 10000.0))
