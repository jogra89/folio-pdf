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


def replace_line(page: fitz.Page, line: dict, new_text: str) -> None:
    """Remove the line's text and write new text at the same baseline, size, colour and a matching
    font family (sans/serif/mono, bold). Images and drawings under the line are kept."""
    rect = fitz.Rect(line["bbox"])
    page.add_redact_annot(rect + (0.3, 0.6, -0.3, -0.6), cross_out=False)
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                          text=fitz.PDF_REDACT_TEXT_REMOVE)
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
                "font": main["font"], "flags": main["flags"], "pitch": pitch}
    return None


def replace_block(page: fitz.Page, block: dict, text: str) -> fitz.Rect:
    """Replace a paragraph: the new text re-flows inside the same width and may grow downwards."""
    rect = fitz.Rect(block["bbox"])
    page.add_redact_annot(rect + (0.3, 0.6, -0.3, -0.6), cross_out=False)
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                          text=fitz.PDF_REDACT_TEXT_REMOVE)
    if not text.strip():
        return rect
    fontname, fontfile = _font(_family(block["font"], block["flags"]), text)
    c = block["color"]
    color = ((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255
    kw = {"fontfile": fontfile} if fontfile else {}
    if block.get("pitch"):
        kw["lineheight"] = max(0.9, min(2.5, block["pitch"]))
    size = block["size"]
    limit = page.rect.height if page.rotation in (0, 180) else page.rect.width
    while True:
        box = fitz.Rect(rect.x0, rect.y0, rect.x1 + 2, rect.y1 + size * 0.4)
        while True:
            if page.insert_textbox(box, text, fontsize=size, fontname=fontname, color=color, **kw) >= 0:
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
    doc = page.parent
    uses = sum(1 for p in doc for i in p.get_image_info(xrefs=True) if i.get("xref") == img["xref"])
    if uses > 1:
        raise ValueError("This image is used more than once in the document and cannot be moved separately")
    pix = fitz.Pixmap(doc, img["xref"])
    smask = doc.extract_image(img["xref"]).get("smask", 0)
    if pix.colorspace and pix.colorspace.n > 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    if smask:
        pix = fitz.Pixmap(pix if not pix.alpha else fitz.Pixmap(pix, 0), fitz.Pixmap(doc, smask))
    page.delete_image(img["xref"])
    doc.InsertedImages = {}   # or PyMuPDF would re-use the image that was just blanked
    if rect is not None:
        page.insert_image(fitz.Rect(rect), pixmap=pix, keep_proportion=False, rotate=page.rotation)
