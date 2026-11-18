"""Export PDF pages to Word, Excel, PowerPoint, images, text, HTML, Markdown, JSON and PDF/A."""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Callable

import pymupdf as fitz

from folio.core.convert import tools
from folio.core.textmodel import SPACE_TABLE

Progress = Callable[[int, int, str], None]


def clean_text(s: str) -> str:
    """Many PDFs encode spaces as NO-BREAK SPACE etc.: exported text gets ordinary spaces."""
    return s.translate(SPACE_TABLE)


def _clean_docx(path: str) -> None:
    """Normalise exotic spaces in every XML part of a .docx (body, tables, text boxes, headers...)."""
    import zipfile
    tmp = path + ".clean"
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.startswith("word/") and item.filename.endswith(".xml"):
                text = data.decode("utf-8")
                cleaned = clean_text(text).replace("&#160;", " ").replace("&#xa0;", " ")
                data = cleaned.encode("utf-8")
            zout.writestr(item, data)
    os.replace(tmp, path)

FORMATS = {
    "docx": "Word document", "xlsx": "Excel workbook", "pptx": "PowerPoint presentation",
    "png": "PNG images", "jpg": "JPEG images", "tiff": "TIFF image", "webp": "WebP images",
    "txt": "Plain text", "html": "HTML web page", "md": "Markdown", "json": "Structured text (JSON)",
    "pdfa": "PDF/A (archival)", "images": "Embedded images (original quality)",
}


def _noop(*_a) -> None:
    pass


def _open(path: str, password: str | None) -> fitz.Document:
    doc = fitz.open(path)
    if doc.needs_pass and not doc.authenticate(password or ""):
        raise PermissionError("Password required")
    return doc


def _pages(doc: fitz.Document, pages) -> list[int]:
    return list(range(doc.page_count)) if not pages else [p for p in pages if 0 <= p < doc.page_count]


def _atomic(path: str):
    """Write to a temp file next to the target, then replace (never leaves half-written files)."""
    tmp = f"{path}.folio-tmp{Path(path).suffix}"
    return tmp


def _commit(tmp: str, path: str) -> str:
    from folio.core.pages import replace_file
    replace_file(tmp, path)
    return os.path.abspath(path)


# ------------------------------------------------------------------ Word
def to_docx(input_path: str, output_path: str, pages=None, password: str | None = None,
            progress: Progress | None = None) -> dict:
    from pdf2docx import Converter
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    doc.close()
    total = len(sel)
    state = {"phase": 0}

    class _Hook(logging.Handler):
        def emit(self, rec):
            msg = rec.getMessage()
            if msg.startswith("[3/4]"):
                state["phase"] = 1
            elif msg.startswith("[4/4]"):
                state["phase"] = 2
            m = re.match(r"\((\d+)/(\d+)\)", msg)
            if m and state["phase"]:
                done = int(m.group(1)) + (total if state["phase"] == 2 else 0)
                progress(done, 2 * total, ("Analysing" if state["phase"] == 1 else "Writing") + f" page {m.group(1)}")

    hook = _Hook()
    root = logging.getLogger()
    root.addHandler(hook)
    old = root.level
    root.setLevel(logging.INFO)
    tmp = _atomic(output_path)
    try:
        cv = Converter(input_path, password=password)
        try:
            cv.convert(tmp, pages=sel)
        finally:
            cv.close()
    finally:
        root.removeHandler(hook)
        root.setLevel(old)
    try:
        _clean_docx(tmp)
    except Exception:
        pass
    return {"output": _commit(tmp, output_path), "pages": total}


# ----------------------------------------------------------------- Excel
_NUM_US = re.compile(r"^[-+]?\d{1,3}(,\d{3})+(\.\d+)?$|^[-+]?\d+\.\d+$|^[-+]?\d+$")
_NUM_EU = re.compile(r"^[-+]?\d{1,3}(\.\d{3})+(,\d+)?$|^[-+]?\d+,\d+$")


def _cell_value(text):
    if text is None:
        return None
    s = clean_text(str(text)).strip().replace("\n", " ")
    if not s:
        return None
    t = s.replace("\u2212", "-").replace(" ", "")
    pct = t.endswith("%")
    if pct:
        t = t[:-1]
    for currency in ("€", "$", "£", "EUR", "USD"):
        t = t.replace(currency, "")
    try:
        if _NUM_US.match(t):
            v = float(t.replace(",", ""))
        elif _NUM_EU.match(t):
            v = float(t.replace(".", "").replace(",", "."))
        else:
            return s
    except ValueError:
        return s
    if pct:
        v /= 100.0
    return int(v) if v.is_integer() and not pct and "." not in t and "," not in t else v


def _table_data(page: fitz.Page, table) -> list[list]:
    """Cell texts read by cell rectangle in reading order (Table.extract() can scramble punctuation,
    e.g. "1,250.50" -> "1 250 50 , .", because glyph boxes of , and . sit lower than digits)."""
    try:
        rows = []
        for row in table.rows:
            rows.append([None if cell is None else page.get_textbox(fitz.Rect(cell)).strip()
                         for cell in row.cells])
        if rows:
            return rows
    except Exception:
        pass
    return table.extract()


def _text_rows(page: fitz.Page, gap: float = 14.0) -> list[list[str]]:
    """Plain text as rows; a horizontal gap larger than `gap` points starts a new cell."""
    rows = {}
    for x0, y0, x1, y1, w, b, ln, _n in page.get_text("words", sort=True):
        rows.setdefault((b, ln), []).append((x0, x1, w))
    out = []
    for key in sorted(rows, key=lambda k: (k[0], k[1])):
        words = sorted(rows[key])
        cells, cur, last_x1 = [], [], None
        for x0, x1, w in words:
            if last_x1 is not None and x0 - last_x1 > gap:
                cells.append(" ".join(cur))
                cur = []
            cur.append(w)
            last_x1 = x1
        if cur:
            cells.append(" ".join(cur))
        out.append(cells)
    return out


def to_xlsx(input_path: str, output_path: str, pages=None, password: str | None = None,
            include_text: bool = False, progress: Progress | None = None) -> dict:
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    tables = 0
    text_sheet = None
    for i, p in enumerate(sel):
        progress(i, len(sel), f"Reading tables on page {p + 1}")
        page = doc[p]
        found = page.find_tables().tables
        for k, t in enumerate(found):
            data = _table_data(page, t)
            if not data or not any(any(c for c in row) for row in data):
                continue
            ws = wb.create_sheet(f"Page {p + 1} table {k + 1}"[:31])
            for r, row in enumerate(data, 1):
                for c, val in enumerate(row, 1):
                    cell = ws.cell(row=r, column=c, value=_cell_value(val))
                    if r == 1:
                        cell.font = Font(bold=True)
            tables += 1
        if include_text or not found:
            if text_sheet is None:
                text_sheet = wb.create_sheet("Text")
            ws = text_sheet
            ws.append([f"— Page {p + 1} —"])
            ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
            for cells in _text_rows(page):
                ws.append([_cell_value(c) for c in cells])
    if not wb.worksheets:
        wb.create_sheet("Empty")
    for ws in wb.worksheets:
        widths = {}
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is not None:
                    widths[cell.column] = max(widths.get(cell.column, 0), min(60, len(str(cell.value))))
        for col, w in widths.items():
            ws.column_dimensions[get_column_letter(col)].width = max(8, w + 2)
    if tables and text_sheet is not None:
        wb.move_sheet(text_sheet, offset=len(wb.worksheets))
    tmp = _atomic(output_path)
    wb.save(tmp)
    doc.close()
    return {"output": _commit(tmp, output_path), "pages": len(sel), "tables": tables}


# ------------------------------------------------------------ PowerPoint
def _page_without_text(doc: fitz.Document, pno: int) -> fitz.Page:
    tmp = fitz.open()
    tmp.insert_pdf(doc, from_page=pno, to_page=pno, annots=False)
    page = tmp[0]
    page.add_redact_annot(page.rect)
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                          text=fitz.PDF_REDACT_TEXT_REMOVE)
    return page


def to_pptx(input_path: str, output_path: str, pages=None, password: str | None = None, editable: bool = True,
            dpi: int = 150, progress: Progress | None = None) -> dict:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Emu, Pt
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    prs = Presentation()
    first = doc[sel[0]].rect
    prs.slide_width, prs.slide_height = Emu(int(first.width * 12700)), Emu(int(first.height * 12700))
    blank = prs.slide_layouts[6]
    for i, p in enumerate(sel):
        progress(i, len(sel), f"Slide {i + 1} of {len(sel)}")
        page = doc[p]
        has_text = editable and bool(page.get_text("text").strip())
        bg_page = _page_without_text(doc, p) if has_text else page
        pix = bg_page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), alpha=False)
        slide = prs.slides.add_slide(blank)
        k = min(prs.slide_width / (page.rect.width * 12700), prs.slide_height / (page.rect.height * 12700))
        w, h = int(page.rect.width * 12700 * k), int(page.rect.height * 12700 * k)
        slide.shapes.add_picture(io.BytesIO(pix.tobytes("png")), 0, 0, width=w, height=h)
        if not has_text:
            continue
        m = page.rotation_matrix
        for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans or abs(line["dir"][1]) > 0.01:
                    continue
                r = fitz.Rect(line["bbox"]) * m
                box = slide.shapes.add_textbox(int(r.x0 * 12700 * k), int(r.y0 * 12700 * k),
                                               int(max(r.width, 4) * 12700 * k * 1.06), int(r.height * 12700 * k))
                tf = box.text_frame
                tf.word_wrap = False
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                para = tf.paragraphs[0]
                for s in line["spans"]:
                    run = para.add_run()
                    run.text = clean_text(s["text"])
                    f = run.font
                    f.size = Pt(max(1.0, s["size"] * k))
                    f.bold = bool(s["flags"] & 16)
                    f.italic = bool(s["flags"] & 2)
                    name = s["font"].split("+", 1)[-1].split(",")[0].split("-")[0]
                    if name:
                        f.name = name
                    c = s.get("color", 0)
                    f.color.rgb = RGBColor((c >> 16) & 255, (c >> 8) & 255, c & 255)
    tmp = _atomic(output_path)
    prs.save(tmp)
    doc.close()
    return {"output": _commit(tmp, output_path), "pages": len(sel)}


# ---------------------------------------------------------------- images
def to_images(input_path: str, output_path: str, pages=None, password: str | None = None, fmt: str = "png",
              dpi: int = 150, quality: int = 90, gray: bool = False, progress: Progress | None = None) -> dict:
    """output_path: a file name pattern base (e.g. C:/out/report.png -> report_p001.png ...).
    For "tiff" all pages go into one multi-page TIFF."""
    from PIL import Image
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    base = Path(output_path)
    folder = base.parent
    folder.mkdir(parents=True, exist_ok=True)
    stem = base.stem
    width = max(3, len(str(len(sel))))
    cs = fitz.csGRAY if gray else fitz.csRGB
    written = []
    frames = []
    for i, p in enumerate(sel):
        progress(i, len(sel), f"Rendering page {p + 1}")
        pix = doc[p].get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=cs, alpha=False)
        pix.set_dpi(dpi, dpi)
        if fmt == "tiff":
            mode = "L" if gray else "RGB"
            frames.append(Image.frombytes(mode, (pix.width, pix.height), pix.samples))
            continue
        name = folder / (f"{stem}.{fmt}" if len(sel) == 1 else f"{stem}_p{str(p + 1).zfill(width)}.{fmt}")
        if fmt == "png":
            pix.save(str(name))
        elif fmt in ("jpg", "jpeg"):
            pix.save(str(name), jpg_quality=quality)
        else:
            mode = "L" if gray else "RGB"
            Image.frombytes(mode, (pix.width, pix.height), pix.samples).save(str(name), quality=quality,
                                                                              dpi=(dpi, dpi))
        written.append(str(name))
    if fmt == "tiff" and frames:
        name = folder / f"{stem}.tiff"
        frames[0].save(str(name), save_all=True, append_images=frames[1:], compression="tiff_lzw", dpi=(dpi, dpi))
        written.append(str(name))
    doc.close()
    return {"output": written[0] if written else "", "files": written, "pages": len(sel)}


def extract_images(input_path: str, output_path: str, pages=None, password: str | None = None,
                   min_size: int = 24, progress: Progress | None = None) -> dict:
    """Save embedded images in their original format and resolution (duplicates once)."""
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    folder = Path(output_path).parent
    stem = Path(output_path).stem
    folder.mkdir(parents=True, exist_ok=True)
    seen, written = set(), []
    for i, p in enumerate(sel):
        progress(i, len(sel), f"Page {p + 1}")
        for info in doc[p].get_images(full=True):
            xref, smask = info[0], info[1]
            if xref in seen:
                continue
            seen.add(xref)
            try:
                img = doc.extract_image(xref)
            except Exception:
                continue
            if not img or img.get("width", 0) < min_size or img.get("height", 0) < min_size:
                continue
            name = folder / f"{stem}_p{p + 1}_img{xref}"
            if smask:
                try:
                    pix = fitz.Pixmap(fitz.Pixmap(doc, xref), fitz.Pixmap(doc, smask))
                    path = str(name) + ".png"
                    pix.save(path)
                    written.append(path)
                    continue
                except Exception:
                    pass
            path = f"{name}.{img['ext']}"
            Path(path).write_bytes(img["image"])
            written.append(path)
    doc.close()
    return {"output": str(folder), "files": written, "pages": len(sel)}


# ------------------------------------------------------------ text-likes
def to_text(input_path: str, output_path: str, pages=None, password: str | None = None, layout: bool = False,
            progress: Progress | None = None) -> dict:
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    parts = []
    for i, p in enumerate(sel):
        progress(i, len(sel), f"Page {p + 1}")
        parts.append(clean_text(doc[p].get_text("text", sort=layout)).rstrip())
    tmp = _atomic(output_path)
    Path(tmp).write_text("\n\n\f".join(parts) + "\n", encoding="utf-8")
    doc.close()
    return {"output": _commit(tmp, output_path), "pages": len(sel)}


def to_html(input_path: str, output_path: str, pages=None, password: str | None = None,
            progress: Progress | None = None) -> dict:
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    title = (doc.metadata or {}).get("title") or Path(input_path).stem
    out = ["<!doctype html><html><head><meta charset='utf-8'>",
           f"<title>{title}</title><style>body{{font-family:Segoe UI,Arial,sans-serif;max-width:900px;"
           "margin:2em auto;line-height:1.5;padding:0 1em}} .page{{border-bottom:1px solid #ddd;"
           "padding:1em 0}} img{{max-width:100%}}</style></head><body>"]
    for i, p in enumerate(sel):
        progress(i, len(sel), f"Page {p + 1}")
        xhtml = clean_text(doc[p].get_text("xhtml")).replace("&#xa0;", " ").replace("&nbsp;", " ")
        out.append(f"<section class='page' id='page{p + 1}'>{xhtml}</section>")
    out.append("</body></html>")
    tmp = _atomic(output_path)
    Path(tmp).write_text("\n".join(out), encoding="utf-8")
    doc.close()
    return {"output": _commit(tmp, output_path), "pages": len(sel)}


def to_markdown(input_path: str, output_path: str, pages=None, password: str | None = None,
                progress: Progress | None = None) -> dict:
    import pymupdf4llm
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    progress(0, 1, "Analysing layout…")
    md = clean_text(pymupdf4llm.to_markdown(doc, pages=sel))
    tmp = _atomic(output_path)
    Path(tmp).write_text(md, encoding="utf-8")
    doc.close()
    return {"output": _commit(tmp, output_path), "pages": len(sel)}


def to_json(input_path: str, output_path: str, pages=None, password: str | None = None,
            progress: Progress | None = None) -> dict:
    progress = progress or _noop
    doc = _open(input_path, password)
    sel = _pages(doc, pages)
    data = {"file": os.path.basename(input_path), "metadata": doc.metadata, "pages": []}
    for i, p in enumerate(sel):
        progress(i, len(sel), f"Page {p + 1}")
        d = doc[p].get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
        blocks = []
        for b in d["blocks"]:
            if b.get("type") != 0:
                continue
            blocks.append({"bbox": [round(v, 2) for v in b["bbox"]], "lines": [
                {"bbox": [round(v, 2) for v in ln["bbox"]],
                 "spans": [{"text": clean_text(s["text"]), "font": s["font"], "size": round(s["size"], 2),
                            "color": f"#{s['color']:06x}", "bbox": [round(v, 2) for v in s["bbox"]]}
                           for s in ln["spans"]]} for ln in b["lines"]]})
        data["pages"].append({"number": p + 1, "width": d["width"], "height": d["height"], "blocks": blocks})
    tmp = _atomic(output_path)
    Path(tmp).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    doc.close()
    return {"output": _commit(tmp, output_path), "pages": len(sel)}


# ------------------------------------------------------------------ PDF/A
def to_pdfa(input_path: str, output_path: str, pages=None, password: str | None = None, level: int = 2,
            progress: Progress | None = None) -> dict:
    gs = tools.ghostscript()
    if not gs:
        raise RuntimeError("PDF/A conversion needs Ghostscript (https://ghostscript.com) - it is not installed.")
    progress = progress or _noop
    progress(0, 1, "Converting with Ghostscript…")
    src = input_path
    tmpdir = tempfile.mkdtemp(prefix="folio-pdfa-")
    if pages or password:
        doc = _open(input_path, password)
        sub = fitz.open()
        for p in _pages(doc, pages):
            sub.insert_pdf(doc, from_page=p, to_page=p)
        src = os.path.join(tmpdir, "in.pdf")
        sub.save(src)
    icc = Path(gs).parent.parent / "iccprofiles" / "srgb.icc"
    defs = os.path.join(tmpdir, "PDFA_def.ps")
    icc_ps = str(icc).replace("\\", "/")
    Path(defs).write_text(
        "%!\n"
        f"/ICCProfile ({icc_ps}) def\n"
        "[/_objdef {icc_PDFA} /type /stream /OBJ pdfmark\n"
        "[{icc_PDFA} << /N 3 >> /PUT pdfmark\n"
        "[{icc_PDFA} ICCProfile (r) file /PUT pdfmark\n"
        "[/_objdef {OutputIntent_PDFA} /type /dict /OBJ pdfmark\n"
        "[{OutputIntent_PDFA} << /Type /OutputIntent /S /GTS_PDFA1 /DestOutputProfile {icc_PDFA}"
        " /OutputConditionIdentifier (sRGB) >> /PUT pdfmark\n"
        "[{Catalog} << /OutputIntents [ {OutputIntent_PDFA} ] >> /PUT pdfmark\n", encoding="ascii")
    tmp = _atomic(output_path)
    cmd = [gs, f"-dPDFA={level}", "-dBATCH", "-dNOPAUSE", "-dQUIET", "-dNOOUTERSAVE",
           "-sColorConversionStrategy=RGB", "-sDEVICE=pdfwrite", "-dPDFACompatibilityPolicy=1",
           f"--permit-file-read={icc_ps}", f"-sOutputFile={tmp}", defs, src]
    r = tools.run(cmd, timeout=900)
    if r.returncode != 0 or not os.path.exists(tmp):
        raise RuntimeError("Ghostscript failed: " + (r.stderr or r.stdout or b"").decode("utf-8", "replace")[-400:])
    return {"output": _commit(tmp, output_path)}


EXPORTERS = {"docx": to_docx, "xlsx": to_xlsx, "pptx": to_pptx, "txt": to_text, "html": to_html,
             "md": to_markdown, "json": to_json, "pdfa": to_pdfa, "images": extract_images}


def export_document(input_path: str, output_path: str, fmt: str, pages=None, password: str | None = None,
                    options: dict | None = None, progress: Progress | None = None) -> dict:
    options = dict(options or {})
    fmt = fmt.lower().lstrip(".")
    if fmt in ("png", "jpg", "jpeg", "tiff", "tif", "webp", "bmp"):
        return to_images(input_path, output_path, pages, password, fmt={"tif": "tiff", "jpeg": "jpg"}.get(fmt, fmt),
                         progress=progress, **options)
    fn = EXPORTERS.get(fmt)
    if fn is None:
        raise ValueError(f"Unsupported export format: {fmt}")
    return fn(input_path, output_path, pages, password, progress=progress, **options)
