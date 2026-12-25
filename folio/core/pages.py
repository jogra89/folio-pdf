"""Page-level operations on a fitz.Document (call them inside PdfDocument.edit()).

All page numbers are 0-based. Functions return useful follow-up information (e.g. the new
positions of moved pages) so the UI can keep the user's selection.
"""
from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path

import pymupdf as fitz

from folio.util import IMAGE_EXTS

PAPER_SIZES = {  # points
    "A3": (842, 1191), "A4": (595, 842), "A5": (420, 595), "Letter": (612, 792),
    "Legal": (612, 1008), "Tabloid": (792, 1224),
}


# ------------------------------------------------------------------ helpers
def runs(pages: list[int]) -> list[tuple[int, int]]:
    """Split a page list into maximal ascending consecutive runs: [3,4,5,9,1] -> [(3,5),(9,9),(1,1)]."""
    out: list[tuple[int, int]] = []
    for p in pages:
        if out and p == out[-1][1] + 1:
            out[-1] = (out[-1][0], p)
        else:
            out.append((p, p))
    return out


def insert_page_list(dst: fitz.Document, src: fitz.Document, pages: list[int], start_at: int = -1,
                     rotate: int = 0) -> int:
    """Insert src pages (any order, duplicates allowed) into dst at start_at (-1 = append)."""
    pos = dst.page_count if start_at < 0 else start_at
    count = 0
    for a, b in runs(pages):
        dst.insert_pdf(src, from_page=a, to_page=b, start_at=pos, rotate=rotate, links=True, annots=True)
        pos += b - a + 1
        count += b - a + 1
    return count


def sanitize_toc(toc: list[list]) -> list[list]:
    """Drop entries without a valid page and fix level jumps so set_toc() accepts the outline."""
    out = []
    prev = 0
    for entry in toc:
        lvl, title, page = entry[0], entry[1], entry[2]
        if page is None or page < 1:
            continue
        lvl = max(1, min(lvl, prev + 1))
        out.append([lvl, title, page] + list(entry[3:4]))
        prev = lvl
    return out


def open_any(path: str, password: str | None = None) -> fitz.Document:
    """Open any supported file as a PDF document (images, XPS, EPUB, Office, HTML, text are converted)."""
    from folio.util import HTML_EXTS, OFFICE_EXTS, TEXT_EXTS
    ext = Path(path).suffix.lower()
    if ext in OFFICE_EXTS | HTML_EXTS | TEXT_EXTS or ext in (".csv", ".odt", ".ods", ".odp"):
        import tempfile
        from folio.core.convert.create import any_to_pdf
        fd, tmp = tempfile.mkstemp(suffix=".pdf", prefix="folio-conv-")
        os.close(fd)
        try:
            any_to_pdf(path, tmp)
            return fitz.open(stream=Path(tmp).read_bytes(), filetype="pdf")
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    doc = fitz.open(path)
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            doc.close()
            raise PermissionError(f"{os.path.basename(path)} is password protected")
    if doc.is_pdf:
        return doc
    if ext in IMAGE_EXTS:
        pdf = fitz.open()
        for i in range(doc.page_count):  # multi-page TIFF/GIF
            img_page = doc[i]
            rect = img_page.rect
            page = pdf.new_page(width=rect.width, height=rect.height)
            if doc.page_count == 1:
                page.insert_image(rect, filename=path)
            else:
                pix = img_page.get_pixmap(alpha=False)
                page.insert_image(rect, pixmap=pix)
        doc.close()
        return pdf
    toc = doc.get_toc()
    pdf = fitz.open("pdf", doc.convert_to_pdf())
    if toc:
        try:
            pdf.set_toc(toc)
        except Exception:
            pass
    doc.close()
    return pdf


# ------------------------------------------------------------- operations
def rotate_pages(doc: fitz.Document, pages: list[int], delta: int) -> None:
    for p in sorted(set(pages)):
        page = doc[p]
        page.set_rotation((page.rotation + delta) % 360)


def delete_pages(doc: fitz.Document, pages: list[int]) -> None:
    pages = sorted(set(pages))
    if len(pages) >= doc.page_count:
        raise ValueError("A document must keep at least one page")
    toc = doc.get_toc(simple=False)
    doc.delete_pages(pages)
    if toc:
        doc.set_toc(sanitize_toc(doc.get_toc(simple=False)))


def move_pages(doc: fitz.Document, pages: list[int], target: int) -> list[int]:
    """Move pages so they appear (in their current order) before the page currently at `target`
    (target == page_count appends). Returns their new positions."""
    pages = sorted(set(pages))
    sel = set(pages)
    n = doc.page_count
    target = max(0, min(target, n))
    before = [i for i in range(target) if i not in sel]
    after = [i for i in range(target, n) if i not in sel]
    order = before + pages + after
    if order != list(range(n)):
        doc.select(order)
    k = len(before)
    return list(range(k, k + len(pages)))


def reorder(doc: fitz.Document, order: list[int]) -> None:
    if sorted(order) != list(range(doc.page_count)):
        raise ValueError("order must be a permutation of all pages")
    doc.select(order)


def reverse_pages(doc: fitz.Document, pages: list[int] | None = None) -> None:
    n = doc.page_count
    pages = sorted(set(pages)) if pages else list(range(n))
    order = list(range(n))
    for slot, src in zip(pages, reversed(pages)):
        order[slot] = src
    doc.select(order)


def duplicate_pages(doc: fitz.Document, pages: list[int]) -> list[int]:
    """Insert a full copy of each page right after it. Returns positions of the copies."""
    pages = sorted(set(pages))
    new_positions = []
    for shift, p in enumerate(pages):
        src = p + shift
        # fullcopy_page inserts *before* `to`; -1 appends (page_count itself is rejected)
        doc.fullcopy_page(src, src + 1 if src + 1 < doc.page_count else -1)
        new_positions.append(src + 1)
    return new_positions


def insert_blank(doc: fitz.Document, at: int, count: int = 1, size: tuple[float, float] | None = None,
                 like_page: int | None = None) -> list[int]:
    if size is None:
        ref = like_page if like_page is not None else max(0, min(at - 1, doc.page_count - 1))
        if doc.page_count:
            r = doc[ref].rect
            size = (r.width, r.height)
        else:
            size = PAPER_SIZES["A4"]
    at = max(0, min(at, doc.page_count))
    for i in range(count):
        doc.new_page(at + i, width=size[0], height=size[1])
    return list(range(at, at + count))


def insert_file(doc: fitz.Document, path: str, at: int, page_spec: str | None = None,
                password: str | None = None) -> list[int]:
    from folio.util import parse_page_ranges
    src = open_any(path, password)
    try:
        pages = parse_page_ranges(page_spec, src.page_count)
        at = max(0, min(at, doc.page_count))
        n = insert_page_list(doc, src, pages, at)
    finally:
        src.close()
    return list(range(at, at + n))


def insert_from_document(doc: fitz.Document, src: fitz.Document, pages: list[int], at: int) -> list[int]:
    at = max(0, min(at, doc.page_count))
    n = insert_page_list(doc, src, pages, at)
    return list(range(at, at + n))


def replace_pages(doc: fitz.Document, first: int, path: str, page_spec: str | None = None,
                  password: str | None = None) -> list[int]:
    """Replace pages starting at `first` with pages from another file (same count)."""
    from folio.util import parse_page_ranges
    src = open_any(path, password)
    try:
        pages = parse_page_ranges(page_spec, src.page_count)
        count = min(len(pages), doc.page_count - first)
        if count <= 0:
            raise ValueError("Nothing to replace")
        insert_page_list(doc, src, pages[:count], first)
        doc.delete_pages(list(range(first + count, first + 2 * count)))
    finally:
        src.close()
    return list(range(first, first + count))


def extract_to_document(doc: fitz.Document, pages: list[int]) -> fitz.Document:
    """New document with the given pages (bookmarks pointing into them are kept)."""
    out = fitz.open()
    insert_page_list(out, doc, pages)
    toc = doc.get_toc(simple=False)
    if toc:
        mapping = {}
        for new, old in enumerate(pages):
            mapping.setdefault(old + 1, new + 1)
        sub = [[e[0], e[1], mapping.get(e[2], -1)] for e in toc]
        try:
            out.set_toc(sanitize_toc(sub))
        except Exception:
            pass
    meta = dict(doc.metadata or {})
    out.set_metadata({k: v for k, v in meta.items() if k in ("title", "author", "subject", "keywords")})
    return out


def replace_file(tmp: str, path: str) -> None:
    """os.replace with a clear message when the target is locked by another program."""
    try:
        os.replace(tmp, path)
    except PermissionError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise PermissionError(f"Cannot write {os.path.basename(path)} — it is open in another program "
                              f"or read-only. Close it or choose another name.") from e
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        near = path + ".folio-tmp"       # another drive: copy next to the target first, then swap
        shutil.copyfile(tmp, near)
        os.remove(tmp)
        replace_file(near, path)


def save_pdf(doc: fitz.Document, path: str, garbage: int = 3, encryption: dict | None = None) -> str:
    """Write doc to path (atomically). encryption: save() arguments, e.g. {"encryption":
    fitz.PDF_ENCRYPT_KEEP} to keep a file's password; default writes it unencrypted."""
    path = os.path.abspath(path)
    tmp = path + ".folio-tmp"
    doc.save(tmp, garbage=garbage, deflate=True, use_objstms=1, **(encryption or {}))
    replace_file(tmp, path)
    return path


def extract_pages(doc: fitz.Document, pages: list[int], out_path: str, separate: bool = False,
                  name_pattern: str = "{name}_page{page}") -> list[str]:
    """Write pages to one new PDF, or one PDF per page when `separate`."""
    if not separate:
        out = extract_to_document(doc, pages)
        try:
            return [save_pdf(out, out_path)]
        finally:
            out.close()
    folder = os.path.dirname(os.path.abspath(out_path))
    stem = Path(out_path).stem
    written = []
    width = len(str(max(pages) + 1))
    for p in pages:
        out = extract_to_document(doc, [p])
        name = name_pattern.format(name=stem, page=str(p + 1).zfill(width))
        written.append(save_pdf(out, os.path.join(folder, name + ".pdf")))
        out.close()
    return written


def is_blank_page(page: fitz.Page, threshold: float = 0.002, dpi: int = 24) -> bool:
    """True for (near) empty pages: no text and almost no dark pixels (scanner blank sheets too)."""
    if page.get_text("text", flags=0).strip():
        return False
    pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False)
    data = pix.samples
    if not data:
        return True
    dark = sum(1 for b in data[:: max(1, len(data) // 20000)] if b < 200)
    sampled = len(data[:: max(1, len(data) // 20000)])
    return dark / max(1, sampled) < threshold
