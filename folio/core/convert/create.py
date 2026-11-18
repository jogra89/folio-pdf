"""Create PDFs from images, Office documents, web pages / HTML, text, e-books (XPS, EPUB...)."""
from __future__ import annotations

import os
import shutil
import tempfile
import textwrap
from pathlib import Path
from typing import Callable

import pymupdf as fitz

from folio.core.convert import tools
from folio.util import HTML_EXTS, IMAGE_EXTS, MUPDF_DOC_EXTS, OFFICE_EXTS, TEXT_EXTS

Progress = Callable[[int, int, str], None]
PAPER = {"A4": (595, 842), "Letter": (612, 792), "A3": (842, 1191), "A5": (420, 595), "Legal": (612, 1008)}
WORD_EXTS = {".doc", ".docx", ".docm", ".rtf", ".odt", ".wpd", ".dot", ".dotx"}
EXCEL_EXTS = {".xls", ".xlsx", ".xlsm", ".ods", ".csv", ".xlsb"}
POWERPOINT_EXTS = {".ppt", ".pptx", ".pptm", ".odp", ".pps", ".ppsx"}


def _noop(*_a) -> None:
    pass


def creatable(path: str) -> bool:
    ext = Path(path).suffix.lower()
    return ext in IMAGE_EXTS | MUPDF_DOC_EXTS | OFFICE_EXTS | TEXT_EXTS | HTML_EXTS | WORD_EXTS | EXCEL_EXTS | \
        POWERPOINT_EXTS or path.lower().startswith(("http://", "https://"))


# ------------------------------------------------------------------ images
def _image_bytes(path: str) -> tuple[bytes | None, str]:
    """Bytes MuPDF can embed. JPEG/PNG pass through untouched; other formats via Pillow -> PNG."""
    ext = Path(path).suffix.lower()
    if ext in (".jpg", ".jpeg", ".jpe", ".jfif", ".png"):
        return None, path
    from PIL import Image, ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "L", "RGBA", "LA"):
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        import io
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=False)
        return buf.getvalue(), path


def images_to_pdf(paths: list[str], output: str, paper: str = "fit", orientation: str = "auto",
                  margin_mm: float = 0.0, progress: Progress | None = None) -> dict:
    """One page per image (multi-page TIFF/GIF: one page per frame).

    paper: "fit" (page = image size at its resolution, capped to a sensible size) or A4/Letter/A3/A5/Legal.
    """
    progress = progress or _noop
    out = fitz.open()
    margin = margin_mm / 25.4 * 72
    for i, path in enumerate(paths):
        progress(i, len(paths), f"Adding {os.path.basename(path)}")
        data, src = _image_bytes(path)
        img_doc = fitz.open(stream=data, filetype="png") if data else fitz.open(src)
        for f in range(img_doc.page_count):
            r = img_doc[f].rect  # image size in points at its DPI (MuPDF assumes 96 dpi if unknown)
            iw, ih = r.width, r.height
            if paper == "fit":
                k = min(1.0, 1190 / max(iw, ih))  # cap at ~A3 for camera photos without DPI
                pw, ph = iw * k, ih * k
            else:
                pw, ph = PAPER.get(paper, PAPER["A4"])
                if orientation == "landscape" or (orientation == "auto" and iw > ih):
                    pw, ph = max(pw, ph), min(pw, ph)
            page = out.new_page(width=pw, height=ph)
            box = fitz.Rect(margin, margin, pw - margin, ph - margin) if paper != "fit" else page.rect
            if img_doc.page_count == 1 and not data:
                page.insert_image(box, filename=src, keep_proportion=True)
            elif img_doc.page_count == 1:
                page.insert_image(box, stream=data, keep_proportion=True)
            else:
                page.insert_image(box, pixmap=img_doc[f].get_pixmap(alpha=False), keep_proportion=True)
        img_doc.close()
    _save(out, output)
    return {"output": os.path.abspath(output), "pages": out.page_count}


# ------------------------------------------------------------------ Office
_PS = {
    "Word": r"""param([string]$In, [string]$Out)
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject Word.Application
$app.Visible = $false; $app.DisplayAlerts = 0
try {
  $d = $app.Documents.Open($In, $false, $true, $false)
  $d.ExportAsFixedFormat($Out, 17)
  $d.Close([ref]0)
} finally { $app.Quit(); [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) }
""",
    "Excel": r"""param([string]$In, [string]$Out)
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject Excel.Application
$app.Visible = $false; $app.DisplayAlerts = $false
try {
  $wb = $app.Workbooks.Open($In, 0, $true)
  $wb.ExportAsFixedFormat(0, $Out)
  $wb.Close($false)
} finally { $app.Quit(); [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) }
""",
    "PowerPoint": r"""param([string]$In, [string]$Out)
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject PowerPoint.Application
try {
  $p = $app.Presentations.Open($In, $true, $false, $false)
  $p.SaveAs($Out, 32)
  $p.Close()
} finally { $app.Quit(); [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) }
""",
}


def _office_app(ext: str) -> str | None:
    if ext in WORD_EXTS:
        return "Word"
    if ext in EXCEL_EXTS:
        return "Excel"
    if ext in POWERPOINT_EXTS:
        return "PowerPoint"
    return None


def office_to_pdf(path: str, output: str, engine: str = "auto", progress: Progress | None = None) -> dict:
    """Convert Word/Excel/PowerPoint/OpenDocument files. Microsoft Office gives the best fidelity;
    LibreOffice is used when Office isn't installed (or engine="libreoffice")."""
    progress = progress or _noop
    path = os.path.abspath(path)
    output = os.path.abspath(output)
    ext = Path(path).suffix.lower()
    app = _office_app(ext)
    errors = []
    if engine in ("auto", "msoffice") and app and tools.ms_office(app):
        progress(0, 1, f"Converting with Microsoft {app}…")
        tmpdir = tempfile.mkdtemp(prefix="folio-office-")
        script = os.path.join(tmpdir, "convert.ps1")
        Path(script).write_text(_PS[app], encoding="utf-8")
        tmp_out = os.path.join(tmpdir, "out.pdf")
        try:
            r = tools.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-File", script, "-In", path, "-Out", tmp_out], timeout=300)
            if r.returncode == 0 and os.path.exists(tmp_out):
                shutil.move(tmp_out, output)
                return {"output": output, "engine": f"Microsoft {app}"}
            errors.append((r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()[-300:])
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
    soffice = tools.libreoffice()
    if engine in ("auto", "libreoffice") and soffice:
        progress(0, 1, "Converting with LibreOffice…")
        tmpdir = tempfile.mkdtemp(prefix="folio-lo-")
        profile = Path(tmpdir, "profile").as_uri()
        try:
            r = tools.run([soffice, f"-env:UserInstallation={profile}", "--headless", "--norestore",
                           "--convert-to", "pdf", "--outdir", tmpdir, path], timeout=300)
            produced = os.path.join(tmpdir, Path(path).stem + ".pdf")
            if os.path.exists(produced):
                shutil.move(produced, output)
                return {"output": output, "engine": "LibreOffice"}
            errors.append((r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()[-300:])
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
    raise RuntimeError("Could not convert this Office file. Install Microsoft Office or LibreOffice."
                       + (f"\n{errors[-1]}" if errors and errors[-1] else ""))


# --------------------------------------------------------------- web/HTML
def html_to_pdf(src: str, output: str, progress: Progress | None = None) -> dict:
    """A local .html file or an http(s) URL, rendered by Microsoft Edge (Chromium) in headless mode."""
    progress = progress or _noop
    edge = tools.edge()
    url = src if src.lower().startswith(("http://", "https://", "file:")) else Path(os.path.abspath(src)).as_uri()
    output = os.path.abspath(output)
    if edge:
        progress(0, 1, "Rendering with Microsoft Edge…")
        profile = tempfile.mkdtemp(prefix="folio-edge-")
        try:
            r = tools.run([edge, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                           f"--user-data-dir={profile}", "--no-pdf-header-footer", f"--print-to-pdf={output}", url],
                          timeout=180)
        finally:
            shutil.rmtree(profile, ignore_errors=True)
        if os.path.exists(output) and os.path.getsize(output) > 0:
            return {"output": output, "engine": "Microsoft Edge"}
    if not src.lower().startswith(("http://", "https://")):  # fallback: MuPDF's HTML engine
        html = Path(src).read_text(encoding="utf-8", errors="replace")
        _save(_story_to_pdf(html), output)
        return {"output": output, "engine": "MuPDF"}
    raise RuntimeError("Web pages need Microsoft Edge to be converted.")


# ----------------------------------------------------------------- text
def text_to_pdf(path: str, output: str, fontsize: float = 10.0, progress: Progress | None = None) -> dict:
    """Plain text -> A4 pages in a monospace font. Uses MuPDF's HTML engine (Story): it falls back to
    built-in fonts per character (Greek, Cyrillic...) and keeps real spaces (copy/paste stays clean)."""
    import html as _html
    text = Path(path).read_text(encoding="utf-8", errors="replace").replace("\t", "    ")
    width, height = PAPER["A4"]
    margin = 56
    cols = max(20, int((width - 2 * margin) / (0.6 * fontsize)))  # monospace advance = 0.6 em
    lines = []
    for raw in text.splitlines() or [""]:
        lines.extend(textwrap.wrap(raw, cols, replace_whitespace=False, drop_whitespace=False) or [""])
    body = _html.escape("\n".join(lines))
    html = (f'<pre style="font-family: monospace; font-size: {fontsize}pt; line-height: 1.3; margin: 0">'
            f'{body}</pre>')
    doc = _story_to_pdf(html, margin)
    pages = doc.page_count
    _save(doc, output)
    return {"output": os.path.abspath(output), "pages": pages}


def _story_to_pdf(html: str, margin: float = 50) -> fitz.Document:
    """Lay out HTML on A4 pages with MuPDF's Story engine (in memory: no file handles left open)."""
    import io
    buf = io.BytesIO()
    writer = fitz.DocumentWriter(buf)
    story = fitz.Story(html=html)
    page_rect = fitz.Rect(0, 0, *PAPER["A4"])
    where = page_rect + (margin, margin, -margin, -margin)
    more = True
    while more:
        dev = writer.begin_page(page_rect)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return fitz.open("pdf", buf.getvalue())


# --------------------------------------------------------------- dispatch
def any_to_pdf(path: str, output: str, options: dict | None = None, progress: Progress | None = None) -> dict:
    options = options or {}
    ext = Path(path).suffix.lower()
    if path.lower().startswith(("http://", "https://")) or ext in HTML_EXTS:
        return html_to_pdf(path, output, progress)
    if ext in IMAGE_EXTS:
        return images_to_pdf([path], output, options.get("paper", "fit"), options.get("orientation", "auto"),
                             options.get("margin_mm", 0.0), progress)
    if _office_app(ext):
        return office_to_pdf(path, output, options.get("office_engine", "auto"), progress)
    if ext == ".pdf":
        shutil.copyfile(path, output)
        return {"output": os.path.abspath(output)}
    if ext in TEXT_EXTS:
        return text_to_pdf(path, output, progress=progress)
    if ext in MUPDF_DOC_EXTS:
        doc = fitz.open(path)
        toc = doc.get_toc()
        pdf = fitz.open("pdf", doc.convert_to_pdf())
        if toc:
            try:
                pdf.set_toc(toc)
            except Exception:
                pass
        _save(pdf, output)
        return {"output": os.path.abspath(output), "pages": pdf.page_count}
    raise ValueError(f"Don't know how to convert {Path(path).name} to PDF")


def create_pdf(paths: list[str], output: str, combine: bool = True, options: dict | None = None,
               progress: Progress | None = None) -> dict:
    """Convert files (any supported type) to PDF; combine into `output` or write one PDF per file
    into the folder of `output`."""
    progress = progress or _noop
    options = options or {}
    tmpdir = tempfile.mkdtemp(prefix="folio-create-")
    pdfs, errors, written = [], [], []
    try:
        images = [p for p in paths if Path(p).suffix.lower() in IMAGE_EXTS]
        for i, path in enumerate(paths):
            progress(i, len(paths), f"Converting {os.path.basename(path)}")
            if combine and path in images:
                pdfs.append(path)  # merged directly below (keeps JPEGs untouched)
                continue
            target = os.path.join(tmpdir, f"{i:04d}.pdf") if combine else \
                os.path.join(os.path.dirname(os.path.abspath(output)), Path(path).stem + ".pdf")
            try:
                any_to_pdf(path, target, options)
                pdfs.append(target)
                if not combine:
                    written.append(target)
            except Exception as e:
                errors.append(f"{os.path.basename(path)}: {e}")
        if combine:
            from folio.core.merge import merge_files
            items = []
            for p in pdfs:
                if Path(p).suffix.lower() in IMAGE_EXTS:
                    tmp = os.path.join(tmpdir, f"img{len(items):04d}.pdf")
                    images_to_pdf([p], tmp, options.get("paper", "fit"), options.get("orientation", "auto"),
                                  options.get("margin_mm", 0.0))
                    items.append({"path": tmp})
                else:
                    items.append({"path": p})
            if not items:
                raise RuntimeError("Nothing could be converted:\n" + "\n".join(errors))
            res = merge_files(items, output, bookmarks="none" if len(items) == 1 else "files")
            written = [res["output"]]
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return {"output": written[0] if written else "", "files": written, "errors": errors}


def _save(doc: fitz.Document, output: str) -> None:
    from folio.core.pages import save_pdf
    save_pdf(doc, output)
