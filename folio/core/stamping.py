"""Watermarks, headers & footers, page numbers and Bates numbering.

Everything is written as page content inside an optional-content group ("layer") named after the
feature, so it can be hidden in viewers that show layers and removed again later.
"""
from __future__ import annotations

import datetime as _dt
import os
from pathlib import Path

import pymupdf as fitz

WIN_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
FONT_FILES = {"sans": "arial.ttf", "sans-bold": "arialbd.ttf", "serif": "times.ttf", "serif-bold": "timesbd.ttf",
              "mono": "cour.ttf", "mono-bold": "courbd.ttf"}
BASE14 = {"sans": "helv", "sans-bold": "hebo", "serif": "tiro", "serif-bold": "tibo", "mono": "cour",
          "mono-bold": "cobo"}


def _font(family: str, text: str = "") -> tuple[str, str | None]:
    """(fontname for insert_text, fontfile or None).

    Text that fits WinAnsi (Latin-1 + common symbols) uses the built-in base-14 fonts: they need no
    embedding and extract perfectly. Other scripts (Greek, Cyrillic...) use Windows TrueType fonts;
    call fix_tounicode() afterwards (their ToUnicode maps space/hyphen to NBSP/soft hyphen)."""
    try:
        text.encode("cp1252")
        return BASE14.get(family, "helv"), None
    except UnicodeEncodeError:
        pass
    f = WIN_FONTS / FONT_FILES.get(family, "arial.ttf")
    if f.exists():
        return f"F{family.replace('-', '')}", str(f)
    return BASE14.get(family, "helv"), None


def fix_tounicode(page: fitz.Page, fontname: str) -> None:
    """MuPDF builds an embedded TrueType font's ToUnicode from the font's cmap, where U+0020/U+00A0
    and U+002D/U+00AD share glyphs and the latter win - so copied text gets no-break spaces and soft
    hyphens. Rewrite those single-glyph mappings."""
    import re
    doc = page.parent
    for xref, _ext, _type, _base, name, *_ in page.get_fonts():
        if name != fontname:
            continue
        t, v = doc.xref_get_key(xref, "ToUnicode")
        if t != "xref":
            continue
        tx = int(v.split()[0])
        data = doc.xref_stream(tx) or b""

        def patch(m):
            block = m.group(0)
            block = re.sub(rb"(<[0-9a-fA-F]{2,4}>\s*)<00[aA]0>", rb"\1<0020>", block)
            return re.sub(rb"(<[0-9a-fA-F]{2,4}>\s*)<00[aA][dD]>", rb"\1<002d>", block)
        new = re.sub(rb"beginbfchar.*?endbfchar", patch, data, flags=re.S)
        # ranges that *start* at NBSP/SHY map a single glyph when lo == hi
        new = re.sub(rb"<([0-9a-fA-F]{4})>\s*<\1>\s*<00[aA]0>", rb"<\1> <\1> <0020>", new)
        new = re.sub(rb"<([0-9a-fA-F]{4})>\s*<\1>\s*<00[aA][dD]>", rb"<\1> <\1> <002d>", new)
        if new != data:
            doc.update_stream(tx, new)


def _layer(doc: fitz.Document, name: str) -> int:
    for xref, info in (doc.get_ocgs() or {}).items():
        if info.get("name") == name:
            return xref
    return doc.add_ocg(name, on=True)


def _text_width(text: str, fontname: str, fontfile: str | None, size: float) -> float:
    font = fitz.Font(fontfile=fontfile) if fontfile else fitz.Font(fontname)
    return font.text_length(text, fontsize=size)


def add_watermark(doc: fitz.Document, text: str = "", image: str | None = None, pages=None, size: float = 60,
                  color=(0.6, 0.6, 0.6), opacity: float = 0.25, angle: float = 45, family: str = "sans-bold",
                  behind: bool = False, position: str = "center", scale: float = 0.5) -> int:
    """Text or image watermark. position: center | top | bottom | tile."""
    ocg = _layer(doc, "Watermark")
    fontname, fontfile = _font(family, text)
    pix_bytes = Path(image).read_bytes() if image else None
    count = 0
    for pno in (pages or range(doc.page_count)):
        page = doc[pno]
        r = page.rect
        if pix_bytes:
            img = fitz.Pixmap(pix_bytes)
            w = r.width * scale
            h = w * img.height / max(1, img.width)
            spots = [fitz.Point(r.width / 2, r.height / 2)] if position != "tile" else \
                [fitz.Point(x, y) for y in (r.height * 0.25, r.height * 0.75) for x in (r.width * 0.25, r.width * 0.75)]
            for c in spots:
                if position == "top":
                    c = fitz.Point(r.width / 2, h / 2 + 36)
                elif position == "bottom":
                    c = fitz.Point(r.width / 2, r.height - h / 2 - 36)
                box = fitz.Rect(c.x - w / 2, c.y - h / 2, c.x + w / 2, c.y + h / 2) * page.derotation_matrix
                page.insert_image(box, stream=pix_bytes, overlay=not behind, oc=ocg, keep_proportion=True,
                                  rotate=page.rotation)
            _set_opacity_last(page, opacity)
            count += 1
            continue
        tw = _text_width(text, fontname, fontfile, size)
        angle_used = angle
        centers = [fitz.Point(r.width / 2, r.height / 2)]
        if position == "top":
            centers, angle_used = [fitz.Point(r.width / 2, 36 + size / 2)], 0
        elif position == "bottom":
            centers, angle_used = [fitz.Point(r.width / 2, r.height - 36 - size / 2)], 0
        elif position == "tile":
            step_x, step_y = max(tw * 1.1, 160), max(size * 4, 140)
            centers = [fitz.Point(x, y) for y in _frange(step_y / 2, r.height, step_y)
                       for x in _frange(step_x / 2, r.width, step_x)]
        for c_disp in centers:
            _centered_text(page, c_disp, text, size, fontname, fontfile, color, opacity, angle_used,
                           overlay=not behind, oc=ocg)
        if fontfile:
            fix_tounicode(page, fontname)
        count += 1
    return count


def _centered_text(page: fitz.Page, c_disp: fitz.Point, text: str, size: float, fontname: str,
                   fontfile: str | None, color, opacity: float, angle: float, overlay: bool = True, oc: int = 0,
                   align: str = "center") -> None:
    """Draw text so that, as *displayed*, it is centred (or left/right aligned) on c_disp and rotated
    `angle` degrees counter-clockwise - on pages with any /Rotate value."""
    tw = _text_width(text, fontname, fontfile, size)
    c = c_disp * page.derotation_matrix  # unrotated page coordinates
    dx = {"center": -tw / 2, "left": 0.0, "right": -tw}[align]
    start = fitz.Point(c.x + dx, c.y + size * 0.35)
    # insert_text applies the morph matrix in PDF (y-up) orientation, so a positive angle turns the
    # text counter-clockwise; the page's own rotation (shown clockwise) is compensated by adding it.
    morph = (c, fitz.Matrix(angle + page.rotation))
    kw = {"fontfile": fontfile} if fontfile else {}
    page.insert_text(start, text, fontsize=size, fontname=fontname, color=color, fill_opacity=opacity,
                     stroke_opacity=opacity, morph=morph, overlay=overlay, oc=oc, **kw)


def _frange(start, stop, step):
    v = start
    while v < stop:
        yield v
        v += step


def _set_opacity_last(page: fitz.Page, opacity: float) -> None:
    """insert_image has no opacity: wrap the last content stream with a transparency ExtGState."""
    if opacity >= 0.999:
        return
    doc = page.parent
    gs = doc.get_new_xref()
    doc.update_object(gs, f"<</Type/ExtGState/ca {opacity:.3f}/CA {opacity:.3f}>>")
    t, v = doc.xref_get_key(page.xref, "Resources")
    target, prefix = (int(v.split()[0]), "") if t == "xref" else (page.xref, "Resources/")
    name = f"FolioWM{gs}"
    et, ev = doc.xref_get_key(target, prefix + "ExtGState")
    if et == "xref":
        doc.xref_set_key(int(ev.split()[0]), name, f"{gs} 0 R")
    elif et == "dict":
        doc.xref_set_key(target, f"{prefix}ExtGState/{name}", f"{gs} 0 R")
    else:
        doc.xref_set_key(target, prefix + "ExtGState", f"<</{name} {gs} 0 R>>")
    contents = page.get_contents()
    if contents:
        last = contents[-1]
        data = doc.xref_stream(last) or b""
        doc.update_stream(last, f"q /{name} gs\n".encode() + data + b"\nQ")


def _tokens(template: str, pno: int, total: int, filename: str, bates: str, label: str) -> str:
    today = _dt.date.today()
    return (template.replace("<<page>>", str(pno + 1)).replace("<<pages>>", str(total))
            .replace("<<label>>", label).replace("<<date>>", today.strftime("%d/%m/%Y"))
            .replace("<<iso_date>>", today.isoformat()).replace("<<file>>", filename)
            .replace("<<bates>>", bates))


def add_header_footer(doc: fitz.Document, slots: dict[str, str], pages=None, size: float = 10,
                      color=(0, 0, 0), family: str = "sans", margin: float = 30, filename: str = "",
                      bates_prefix: str = "", bates_start: int = 1, bates_digits: int = 6, bates_suffix: str = "",
                      skip_first: bool = False) -> int:
    """slots: {"top-left": "...", "top-center": ..., "bottom-right": "Page <<page>> of <<pages>>", ...}
    Tokens: <<page>> <<pages>> <<label>> <<date>> <<iso_date>> <<file>> <<bates>>."""
    ocg = _layer(doc, "Header & Footer")
    total = doc.page_count
    sel = list(pages or range(total))
    count = 0
    for i, pno in enumerate(sel):
        if skip_first and i == 0:
            continue
        page = doc[pno]
        r = page.rect  # displayed size
        bates = f"{bates_prefix}{str(bates_start + count).zfill(bates_digits)}{bates_suffix}"
        try:
            label = page.get_label() or str(pno + 1)
        except Exception:
            label = str(pno + 1)
        for slot, template in slots.items():
            if not template:
                continue
            text = _tokens(template, pno, total, filename, bates, label)
            fontname, fontfile = _font(family, text)
            vpos, hpos = slot.split("-")
            y = margin + size * 0.5 if vpos == "top" else r.height - margin - size * 0.3
            x = {"left": margin, "center": r.width / 2, "right": r.width - margin}[hpos]
            _centered_text(page, fitz.Point(x, y), text, size, fontname, fontfile, color, 1.0, 0, True, ocg,
                           align=hpos)
            if fontfile:
                fix_tounicode(page, fontname)
        count += 1
    return count


def has_layer(doc: fitz.Document, name: str) -> bool:
    try:
        return any(info.get("name") == name for info in (doc.get_ocgs() or {}).values())
    except Exception:
        return False


def remove_layer(doc: fitz.Document, name: str) -> int:
    """Remove content added in a layer (watermark / header & footer) by Folio."""
    target = [xref for xref, info in (doc.get_ocgs() or {}).items() if info.get("name") == name]
    if not target:
        return 0
    removed = 0
    import re
    for page in doc:
        t, v = doc.xref_get_key(page.xref, "Resources")
        res_xref, prefix = (int(v.split()[0]), "") if t == "xref" else (page.xref, "Resources/")
        props = doc.xref_get_key(res_xref, prefix + "Properties")
        names = []
        if props[0] in ("dict", "xref"):
            pobj = doc.xref_object(int(props[1].split()[0])) if props[0] == "xref" else props[1]
            for m in re.finditer(r"/(\w+)\s+(\d+)\s+0\s+R", pobj):
                if int(m.group(2)) in target:
                    names.append(m.group(1))
        if not names:
            continue
        for x in page.get_contents():
            data = doc.xref_stream(x) or b""
            new = data
            for n in names:
                new = re.sub(rb"/OC\s*/" + n.encode() + rb"\s*BDC.*?EMC", b"", new, flags=re.S)
            if new != data:
                doc.update_stream(x, new)
                removed += 1
    return removed
