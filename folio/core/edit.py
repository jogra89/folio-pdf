"""Page content editing: replace text lines, add images and links, crop pages."""
from __future__ import annotations

import math

import pymupdf as fitz

from folio.core.stamping import _font, fix_tounicode


def text_line_at(page: fitz.Page, point) -> dict | None:
    """The text line under a point (unrotated page coordinates) with its dominant style."""
    pt = fitz.Point(point)
    d = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
    for block in d["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            r = fitz.Rect(line["bbox"])
            if (r + (-1, -1, 1, 1)).contains(pt):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans:
                    continue
                main = max(spans, key=lambda s: len(s["text"]))
                text = "".join(s["text"] for s in line["spans"]).rstrip()
                return {"bbox": r, "text": text, "size": main["size"], "color": main["color"],
                        "font": main["font"], "flags": main["flags"], "origin": fitz.Point(line["spans"][0]["origin"]),
                        "dir": tuple(line["dir"])}
    return None


def _family(font: str, flags: int) -> str:
    f = font.lower()
    serif = bool(flags & 4) or any(k in f for k in ("times", "serif", "roman", "georgia", "garamond", "cambria"))
    mono = bool(flags & 8) or any(k in f for k in ("courier", "mono", "consol"))
    bold = bool(flags & 16) or "bold" in f or "black" in f
    if mono:
        return "mono"
    return ("serif" if serif else "sans") + ("-bold" if bold else "")


def remove_text(page: fitz.Page, rect) -> None:
    """Remove the text in rect only. Redaction marks the user has not applied yet stay pending (applying is
    per page and would include them), and links are kept."""
    doc, rect = page.parent, fitz.Rect(rect)
    held = [a.xref for a in page.annots(types=[fitz.PDF_ANNOT_REDACT])]
    _refresh_links(page)
    links = [lk for lk in page.get_links() if fitz.Rect(lk["from"]).intersects(rect)]
    for x in held:
        doc.xref_set_key(x, "Subtype", "/Square")
    try:
        page.add_redact_annot(rect, cross_out=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                              text=fitz.PDF_REDACT_TEXT_REMOVE)
    finally:
        for x in held:
            doc.xref_set_key(x, "Subtype", "/Redact")
    _refresh_links(page)
    left = [tuple(round(v) for v in lk["from"]) for lk in page.get_links()]
    for lk in links:
        if tuple(round(v) for v in lk["from"]) not in left:
            page.insert_link({k: v for k, v in lk.items() if k not in ("xref", "id")})
    if links:
        _refresh_links(page)


def replace_line(page: fitz.Page, line: dict, new_text: str) -> None:
    """Remove the line's text and write new text at the same baseline, size, colour and a matching
    font family (sans/serif/mono, bold). Images and drawings under the line are kept."""
    rect = fitz.Rect(line["bbox"])
    remove_text(page, rect + (0.3, 0.6, -0.3, -0.6))
    if not new_text.strip():
        return
    fontname, fontfile = _font(_family(line["font"], line["flags"]), new_text)
    c = line["color"]
    color = ((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255
    kw = {"fontfile": fontfile} if fontfile else {}
    dx, dy = line["dir"]
    morph = None
    if abs(dy) > 1e-3:  # rotated text line; dir is y-down, the morph matrix works y-up
        angle = math.degrees(math.atan2(-dy, dx))
        morph = (line["origin"], fitz.Matrix(angle))
    page.insert_text(line["origin"], new_text, fontsize=line["size"], fontname=fontname, color=color,
                     morph=morph, **kw)
    if fontfile:
        fix_tounicode(page, fontname)


def add_image(page: fitz.Page, rect, path: str | None = None, stream: bytes | None = None) -> None:
    """Place an image in rect (unrotated page coordinates), upright as the page is displayed."""
    kw = {"filename": path} if path else {"stream": stream}
    page.insert_image(fitz.Rect(rect), keep_proportion=True, rotate=page.rotation, **kw)


def _refresh_links(page: fitz.Page) -> None:
    """insert_link writes the annotation but MuPDF keeps the page's cached link list: refresh it so
    get_links() and the viewer see the new link without reloading the page."""
    try:
        fitz.JM_refresh_links(fitz.mupdf.pdf_page_from_fz_page(page.this))
    except Exception:
        pass


def add_link(page: fitz.Page, rect, uri: str | None = None, target_page: int | None = None) -> None:
    if uri:
        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(rect), "uri": uri})
    elif target_page is not None:
        page.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(rect), "page": target_page,
                          "to": fitz.Point(0, 0)})
    _refresh_links(page)


def remove_links(page: fitz.Page, rect=None) -> int:
    n = 0
    for lk in page.get_links():
        if rect is None or fitz.Rect(lk["from"]).intersects(fitz.Rect(rect)):
            page.delete_link(lk)
            n += 1
    return n


def crop_pages(doc: fitz.Document, pages, rect) -> None:
    """Crop pages to `rect` given in the (unrotated) coordinates of the page it was drawn on."""
    rect = fitz.Rect(rect)
    for pno in pages:
        page = doc[pno]
        cb = page.cropbox
        new = fitz.Rect(rect.x0 + cb.x0, rect.y0 + cb.y0, rect.x1 + cb.x0, rect.y1 + cb.y0) & page.mediabox
        if not new.is_empty:
            page.set_cropbox(new)


def content_bbox(page: fitz.Page) -> fitz.Rect | None:
    r = fitz.Rect()
    for _kind, bbox in page.get_bboxlog():
        b = fitz.Rect(bbox) & page.rect
        if not b.is_empty and b.width < page.rect.width * 0.999:
            r |= b
    return None if r.is_empty else r


def trim_margins(doc: fitz.Document, pages, pad: float = 12.0) -> int:
    n = 0
    for pno in pages:
        page = doc[pno]
        bb = content_bbox(page)
        if bb is None:
            continue
        crop_pages(doc, [pno], (bb + (-pad, -pad, pad, pad)) & page.rect)
        n += 1
    return n


# ------------------------------------------------------------- paragraphs
def text_block_at(page: fitz.Page, point) -> dict | None:
    """The paragraph under a point: text (lines joined), box, style and line spacing."""
    pt = fitz.Point(point)
    for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
        if block.get("type") != 0 or not (fitz.Rect(block["bbox"]) + (-2, -2, 2, 2)).contains(pt):
            continue
        lines = [ln for ln in block["lines"] if "".join(s["text"] for s in ln["spans"]).strip()]
        if not lines or any(abs(ln["dir"][1]) > 0.01 for ln in lines):
            return None
        spans = [s for ln in lines for s in ln["spans"] if s["text"].strip()]
        main = max(spans, key=lambda s: len(s["text"]))
        rows: list[list] = []
        for ln in lines:                     # pieces of one visual line
            if rows and abs(ln["bbox"][1] - rows[-1][0]["bbox"][1]) < 0.5 * main["size"]:
                rows[-1].append(ln)
            else:
                rows.append([ln])
        texts = ["".join(s["text"] for ln in sorted(r, key=lambda x: x["bbox"][0]) for s in ln["spans"]).strip() for r in rows]
        out = ""
        for i, t in enumerate(texts):
            if out.endswith(("-", "\u00ad")) and len(out) > 1 and out[-2].isalpha() and t[:1].islower():
                out = out[:-1] + t
            else:
                out += (" " if out else "") + t
        pitch = None
        if len(rows) > 1:
            ys = [r[0]["bbox"][1] for r in rows]
            pitch = (ys[-1] - ys[0]) / (len(ys) - 1) / main["size"]
        return {"bbox": fitz.Rect(block["bbox"]), "text": out, "size": main["size"], "color": main["color"],
                "font": main["font"], "flags": main["flags"], "pitch": pitch, "rows": len(rows),
                "align": _alignment(rows)}
    return None


def _alignment(rows: list[list]) -> int:
    """0 left, 1 centred, 2 right, 3 justified."""
    if len(rows) < 2:
        return 0
    x0 = [min(ln["bbox"][0] for ln in r) for r in rows]
    x1 = [max(ln["bbox"][2] for ln in r) for r in rows]
    mid = [(a + b) / 2 for a, b in zip(x0, x1)]

    def same(v, tol=2.0):
        return max(v) - min(v) <= tol
    if same(x0):
        return 3 if len(rows) > 2 and same(x1[:-1], 1.5) else 0
    if same(mid):
        return 1
    return 2 if same(x1) else 0


def replace_block(page: fitz.Page, block: dict, text: str) -> fitz.Rect:
    """Replace a paragraph: the new text re-flows inside the same width and may grow downwards."""
    rect = fitz.Rect(block["bbox"])
    remove_text(page, rect + (0.3, 0.6, -0.3, -0.6))
    if not text.strip():
        return rect
    fontname, fontfile = _font(_family(block["font"], block["flags"]), text)
    c = block["color"]
    color = ((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255
    kw = {"fontfile": fontfile} if fontfile else {}
    if block.get("pitch"):
        kw["lineheight"] = max(0.9, min(2.5, block["pitch"]))
    size, align = block["size"], block.get("align", 0)
    width, limit = (page.rect.width, page.rect.height) if page.rotation in (0, 180) else \
        (page.rect.height, page.rect.width)
    x0, x1 = rect.x0, rect.x1 + 2
    if block.get("rows", 2) == 1:           # a single line may grow to the edge of the page before it wraps
        if abs(rect.x0 + rect.x1 - width) < 8 and rect.x0 > width * 0.15:      # a heading centred on the page
            align, x0, x1 = 1, 36, width - 36
        else:
            x1 = max(x1, width - 36)
    elif align == 1:
        x0 -= 2
    while True:
        box = fitz.Rect(x0, rect.y0, x1, rect.y1 + size * 0.4)
        while True:
            if page.insert_textbox(box, text, fontsize=size, fontname=fontname, color=color, align=align, **kw) >= 0:
                if fontfile:
                    fix_tounicode(page, fontname)
                return box
            if box.y1 + size > limit - 10:
                break
            box.y1 += size
        size *= 0.94
        if size < 4:
            raise ValueError("The text is too long for this page")


# ----------------------------------------------------------------- images
def image_at(page: fitz.Page, point) -> dict | None:
    """Topmost image under a point: {"xref", "bbox"} (unrotated page coordinates)."""
    pt = fitz.Point(point)
    hit = None
    for info in page.get_image_info(xrefs=True):
        r = fitz.Rect(info["bbox"])
        if info.get("xref") and r.contains(pt):
            hit = {"xref": info["xref"], "bbox": r}
    return hit


def move_image(page: fitz.Page, img: dict, rect) -> None:
    """Move / resize (rect=None: delete) one image."""
    doc, xref = page.parent, img["xref"]
    uses = sum(1 for i in page.get_image_info(xrefs=True) if i.get("xref") == xref)
    for pno in range(doc.page_count):        # look closely only at pages that list this image
        if uses > 1:
            break
        if pno != page.number and any(i[0] == xref for i in doc.get_page_images(pno)):
            uses += sum(1 for i in doc[pno].get_image_info(xrefs=True) if i.get("xref") == xref)
    if uses > 1:
        raise ValueError("This image is used more than once in the document and cannot be moved separately")
    kw = {}
    if rect is not None:
        try:
            raw = doc.extract_image(xref)
        except Exception:
            raw = {}
        if not raw:
            raise ValueError("This kind of image cannot be moved")
        smask = raw.get("smask", 0)
        kind, cs = doc.xref_get_key(xref, "ColorSpace")
        if kind == "xref":
            cs = doc.xref_object(int(cs.split()[0]))
        plain = doc.xref_get_key(xref, "Decode")[0] == "null" and             any(k in cs for k in ("DeviceRGB", "DeviceGray", "ICCBased")) and "Indexed" not in cs
        if raw.get("ext") == "jpeg" and raw.get("colorspace") in (1, 3) and plain and not smask:
            kw = {"stream": raw["image"]}     # the photo itself, without compressing it again
        else:
            pix = fitz.Pixmap(doc, xref)
            if pix.colorspace and pix.colorspace.n > 3:
                pix = fitz.Pixmap(fitz.csRGB, pix)
            if smask:
                pix = fitz.Pixmap(pix if not pix.alpha else fitz.Pixmap(pix, 0), fitz.Pixmap(doc, smask))
            kw = {"pixmap": pix}
    page.delete_image(xref)
    doc.InsertedImages = {}   # or PyMuPDF would re-use the image that was just blanked
    if rect is not None:
        page.insert_image(fitz.Rect(rect), keep_proportion=False, rotate=page.rotation, **kw)
