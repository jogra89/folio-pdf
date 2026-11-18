"""Annotation helpers: create, list, move/resize, restyle, delete (all coordinates unrotated page space)."""
from __future__ import annotations

import datetime as _dt
import html
from dataclasses import dataclass

import pymupdf as fitz

NAMES = {
    fitz.PDF_ANNOT_TEXT: "Note", fitz.PDF_ANNOT_FREE_TEXT: "Text box", fitz.PDF_ANNOT_LINE: "Line",
    fitz.PDF_ANNOT_SQUARE: "Rectangle", fitz.PDF_ANNOT_CIRCLE: "Ellipse", fitz.PDF_ANNOT_POLYGON: "Polygon",
    fitz.PDF_ANNOT_POLY_LINE: "Polyline", fitz.PDF_ANNOT_HIGHLIGHT: "Highlight",
    fitz.PDF_ANNOT_UNDERLINE: "Underline", fitz.PDF_ANNOT_SQUIGGLY: "Squiggly",
    fitz.PDF_ANNOT_STRIKE_OUT: "Strikethrough", fitz.PDF_ANNOT_STAMP: "Stamp", fitz.PDF_ANNOT_CARET: "Caret",
    fitz.PDF_ANNOT_INK: "Drawing", fitz.PDF_ANNOT_FILE_ATTACHMENT: "Attachment",
    fitz.PDF_ANNOT_REDACT: "Redaction",
}
SKIP = {fitz.PDF_ANNOT_LINK, fitz.PDF_ANNOT_WIDGET, fitz.PDF_ANNOT_POPUP}
VERTEX_TYPES = {fitz.PDF_ANNOT_INK, fitz.PDF_ANNOT_LINE, fitz.PDF_ANNOT_POLYGON, fitz.PDF_ANNOT_POLY_LINE}
MARKUP_TYPES = {fitz.PDF_ANNOT_HIGHLIGHT, fitz.PDF_ANNOT_UNDERLINE, fitz.PDF_ANNOT_SQUIGGLY,
                fitz.PDF_ANNOT_STRIKE_OUT}

STAMPS = [("Approved", fitz.STAMP_Approved), ("Not Approved", fitz.STAMP_NotApproved),
          ("Draft", fitz.STAMP_Draft), ("Final", fitz.STAMP_Final), ("Confidential", fitz.STAMP_Confidential),
          ("For Comment", fitz.STAMP_ForComment), ("Experimental", fitz.STAMP_Experimental),
          ("Expired", fitz.STAMP_Expired), ("As Is", fitz.STAMP_AsIs), ("Sold", fitz.STAMP_Sold),
          ("Departmental", fitz.STAMP_Departmental), ("Top Secret", fitz.STAMP_TopSecret),
          ("For Public Release", fitz.STAMP_ForPublicRelease),
          ("Not For Public Release", fitz.STAMP_NotForPublicRelease)]


@dataclass
class AnnotInfo:
    page: int
    xref: int
    type: int
    name: str
    rect: fitz.Rect
    author: str
    content: str
    modified: str
    color: tuple | None


def _date(s: str) -> str:
    if not s:
        return ""
    s = s.replace("D:", "")
    try:
        return _dt.datetime.strptime(s[:14], "%Y%m%d%H%M%S").strftime("%d %b %Y %H:%M")
    except ValueError:
        return s


def list_annotations(doc: fitz.Document) -> list[AnnotInfo]:
    out = []
    for pno in range(doc.page_count):
        page = doc[pno]
        for a in page.annots():
            if a.type[0] in SKIP:
                continue
            info = a.info
            out.append(AnnotInfo(pno, a.xref, a.type[0], NAMES.get(a.type[0], a.type[1]), fitz.Rect(a.rect),
                                 info.get("title", ""), info.get("content", ""),
                                 _date(info.get("modDate") or info.get("creationDate", "")),
                                 (a.colors or {}).get("stroke")))
    return out


def find(page: fitz.Page, xref: int):
    for a in page.annots():
        if a.xref == xref:
            return a
    return None


def _finish(annot, author: str, opacity: float | None = None, content: str | None = None):
    info = {"title": author}
    if content is not None:
        info["content"] = content
    annot.set_info(info)
    if opacity is not None:
        annot.set_opacity(opacity)
    annot.update()
    return annot


# --------------------------------------------------------------- creation
def add_markup(page: fitz.Page, kind: str, rects: list, color, author: str, opacity: float = 1.0):
    quads = [fitz.Rect(r).quad for r in rects]
    fn = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
          "strikeout": page.add_strikeout_annot, "squiggly": page.add_squiggly_annot}[kind]
    annot = fn(quads)
    annot.set_colors(stroke=color)
    text = " ".join(page.get_textbox(fitz.Rect(r)).strip() for r in rects)
    return _finish(annot, author, opacity, text[:500])


def add_note(page: fitz.Page, point, text: str, author: str, color=(1, 0.85, 0.2), icon: str = "Comment"):
    annot = page.add_text_annot(fitz.Point(point), text, icon=icon)
    annot.set_colors(stroke=color)
    return _finish(annot, author)


def add_textbox(page: fitz.Page, rect, text: str, author: str, fontsize: float = 12, color=(0, 0, 0),
                fill=None, border=None, border_width: float = 0.0, opacity: float = 1.0):
    hexcol = "#%02x%02x%02x" % tuple(int(c * 255) for c in color)
    style = f"font-size:{fontsize}pt; color:{hexcol}; font-family: Helvetica, Arial, sans-serif"
    body = "<p>" + "<br/>".join(html.escape(line) for line in text.split("\n")) + "</p>"
    annot = page.add_freetext_annot(fitz.Rect(rect), body, fontsize=fontsize, text_color=color, fill_color=fill,
                                    border_color=border, border_width=border_width, richtext=True, style=style,
                                    opacity=opacity)
    return _finish(annot, author, None, text)


def add_ink(page: fitz.Page, strokes: list[list], color, width: float, author: str, opacity: float = 1.0):
    annot = page.add_ink_annot([[tuple(p) for p in s] for s in strokes])
    annot.set_colors(stroke=color)
    annot.set_border(width=width)
    return _finish(annot, author, opacity)


def add_shape(page: fitz.Page, kind: str, p1, p2, color, width: float, author: str, fill=None,
              opacity: float = 1.0, dashed: bool = False):
    p1, p2 = fitz.Point(p1), fitz.Point(p2)
    if kind in ("line", "arrow"):
        annot = page.add_line_annot(p1, p2)
        if kind == "arrow":
            annot.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_OPEN_ARROW)
    else:
        rect = fitz.Rect(p1, p2).normalize()
        annot = page.add_rect_annot(rect) if kind == "rect" else page.add_circle_annot(rect)
    annot.set_colors(stroke=color, fill=fill if kind not in ("line", "arrow") else None)
    annot.set_border(width=width, dashes=[4, 3] if dashed else None)
    return _finish(annot, author, opacity)


def add_stamp(page: fitz.Page, rect, stamp, author: str, opacity: float = 1.0):
    """stamp: one of the STAMPS ids, or an image (Pixmap / bytes / file name) e.g. a signature."""
    annot = page.add_stamp_annot(fitz.Rect(rect), stamp=stamp)
    return _finish(annot, author, opacity)


# ------------------------------------------------------------------ editing
def _copy_style(src, dst) -> None:
    c = src.colors or {}
    dst.set_colors(stroke=c.get("stroke"), fill=c.get("fill"))
    b = src.border or {}
    dst.set_border(width=b.get("width", 1) or 1, dashes=b.get("dashes") or None)
    if src.opacity is not None and 0 <= src.opacity < 1:
        dst.set_opacity(src.opacity)
    try:
        le = src.line_ends
        if le and any(le):
            dst.set_line_ends(*le)
    except Exception:
        pass
    info = src.info
    dst.set_info({k: info.get(k, "") for k in ("title", "content", "subject")})


def _recreate(page: fitz.Page, annot, vertices):
    t = annot.type[0]
    if t == fitz.PDF_ANNOT_INK:
        new = page.add_ink_annot(vertices)
    elif t == fitz.PDF_ANNOT_LINE:
        new = page.add_line_annot(vertices[0], vertices[1])
    elif t == fitz.PDF_ANNOT_POLYGON:
        new = page.add_polygon_annot(vertices)
    else:
        new = page.add_polyline_annot(vertices)
    _copy_style(annot, new)
    page.delete_annot(annot)
    new.update()
    return new


def move(page: fitz.Page, annot, dx: float, dy: float):
    t = annot.type[0]
    if t in VERTEX_TYPES:
        v = annot.vertices
        if t == fitz.PDF_ANNOT_INK:
            nv = [[(x + dx, y + dy) for x, y in stroke] for stroke in v]
        else:
            nv = [(x + dx, y + dy) for x, y in v]
        return _recreate(page, annot, nv)
    if t in MARKUP_TYPES:
        return annot  # markup follows the text it marks
    annot.set_rect(annot.rect + (dx, dy, dx, dy))
    annot.update()
    return annot


def resize(page: fitz.Page, annot, new_rect):
    new_rect = fitz.Rect(new_rect).normalize()
    t = annot.type[0]
    if t in MARKUP_TYPES or t == fitz.PDF_ANNOT_TEXT:
        return annot
    if t in VERTEX_TYPES:
        old = annot.rect
        sx = new_rect.width / max(old.width, 1e-6)
        sy = new_rect.height / max(old.height, 1e-6)

        def tr(x, y):
            return (new_rect.x0 + (x - old.x0) * sx, new_rect.y0 + (y - old.y0) * sy)
        v = annot.vertices
        nv = [[tr(x, y) for x, y in s] for s in v] if t == fitz.PDF_ANNOT_INK else [tr(x, y) for x, y in v]
        return _recreate(page, annot, nv)
    annot.set_rect(new_rect)
    annot.update()
    return annot


def textbox_style(annot) -> tuple[float, tuple]:
    """(font size, text colour) of a FreeText annotation: rich-text boxes keep them in the /DS
    style string, plain ones in /DA."""
    import re
    doc = annot.parent.parent
    ds = doc.xref_get_key(annot.xref, "DS")[1] or ""
    da = doc.xref_get_key(annot.xref, "DA")[1] or ""
    fs, color = 12.0, (0.0, 0.0, 0.0)
    m = re.search(r"font-size\s*:\s*([\d.]+)", ds) or re.search(r"([\d.]+)\s+Tf", da)
    if m:
        fs = float(m.group(1))
    c = re.search(r"(?<![-\w])color\s*:\s*#([0-9a-fA-F]{6})", ds)
    if c:
        h = c.group(1)
        color = tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    else:
        c = re.search(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg", da)
        if c:
            color = tuple(float(x) for x in c.groups())
    return fs, color


def _recreate_textbox(page: fitz.Page, annot, text: str | None = None, fontsize: float | None = None,
                      color=None, opacity: float | None = None):
    fs, col = textbox_style(annot)
    info = annot.info
    colors = annot.colors or {}
    border = annot.border or {}
    rect = fitz.Rect(annot.rect)
    op = annot.opacity if annot.opacity is not None and annot.opacity >= 0 else 1.0
    new_text = info.get("content", "") if text is None else text
    page.delete_annot(annot)
    new = add_textbox(page, rect, new_text, info.get("title", ""), fontsize or fs, color or col,
                      colors.get("fill"), colors.get("stroke"), border.get("width", 0) or 0,
                      op if opacity is None else opacity)
    return new


def restyle(annot, stroke=None, fill=None, opacity=None, width=None, fontsize=None):
    """Change colours/opacity/width (text boxes: text colour and font size). Returns the annotation
    (text boxes are recreated, so use the returned object)."""
    t = annot.type[0]
    if t == fitz.PDF_ANNOT_FREE_TEXT:
        return _recreate_textbox(annot.parent, annot, fontsize=fontsize, color=stroke, opacity=opacity)
    if stroke is not None or fill is not None:
        cur = annot.colors or {}
        annot.set_colors(stroke=stroke if stroke is not None else cur.get("stroke"),
                         fill=fill if fill is not None else cur.get("fill"))
    if width is not None and t not in MARKUP_TYPES and t != fitz.PDF_ANNOT_STAMP:
        annot.set_border(width=width)
    if opacity is not None:
        annot.set_opacity(opacity)
    annot.update()
    return annot


def set_content(annot, text: str):
    """Change the text of a note or text box. Returns the (possibly recreated) annotation."""
    if annot.type[0] == fitz.PDF_ANNOT_FREE_TEXT:
        return _recreate_textbox(annot.parent, annot, text=text)
    info = annot.info
    info["content"] = text
    annot.set_info(info)
    annot.update()
    return annot
