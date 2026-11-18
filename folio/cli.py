"""Command-line interface: `folio <command> ...` (also `python -m folio <command>`).

Every heavy operation available in the GUI is also scriptable here, which makes batch work fast.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from folio import __version__

COMMANDS = {"info", "text", "merge", "split", "rotate", "delete", "extract", "ocr", "convert", "create", "compress"}


def cmd_convert(a) -> int:
    import pymupdf as fitz
    from folio.core.convert.export import export_document
    from folio.util import parse_page_ranges
    fmt = a.to or os.path.splitext(a.output)[1].lstrip(".")
    pages = parse_page_ranges(a.pages, fitz.open(a.file).page_count) if a.pages else None
    opts = {}
    if a.dpi and fmt in ("png", "jpg", "jpeg", "tiff", "webp"):
        opts["dpi"] = a.dpi
    res = export_document(a.file, a.output, fmt, pages=pages, password=a.password, options=opts, progress=_progress)
    print()
    for f in res.get("files") or [res["output"]]:
        print(f)
    return 0


def cmd_create(a) -> int:
    from folio.core.convert.create import create_pdf
    res = create_pdf(a.files, a.output, combine=not a.separate, options={"paper": a.paper}, progress=_progress)
    print()
    for f in res["files"]:
        print(f)
    for e in res["errors"]:
        print("error:", e, file=sys.stderr)
    return 1 if res["errors"] else 0


def cmd_compress(a) -> int:
    from folio.core.optimize import compress
    from folio.util import human_size
    res = compress(a.file, a.output or a.file, preset=a.preset, engine=a.engine, gray=a.gray,
                   strip_metadata=a.strip_metadata, password=a.password, progress=_progress)
    print(f"\n{res['output']}: {human_size(res['before'])} -> {human_size(res['after'])} "
          f"({res['saved_pct']}% smaller, {res['engine']})")
    return 0


def cmd_ocr(a) -> int:
    from folio.core.ocr.engines import available_engines
    if a.list_engines:
        for e in available_engines():
            langs = e.languages()
            print(f"{e.id:10} {e.name}  ({len(langs)} languages: {', '.join(langs[:12])}{'…' if len(langs) > 12 else ''})")
        return 0
    if not a.file:
        raise ValueError("input file required")
    import pymupdf as fitz
    from folio.core.ocr.pipeline import ocr_document
    from folio.util import parse_page_ranges
    n = fitz.open(a.file).page_count
    pages = parse_page_ranges(a.pages, n) if a.pages else None
    opts = {"engine": a.engine, "langs": a.lang.split("+"), "dpi": a.dpi, "mode": a.mode, "model": a.model,
            "deskew": not a.no_deskew, "autorotate": not a.no_rotate, "clean": not a.no_clean}
    res = ocr_document(a.file, a.output or a.file, opts, pages=pages, workers=a.jobs, password=a.password,
                       progress=_progress)
    print()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _progress(cur: int, total: int, msg: str = "") -> None:
    if total:
        print(f"\r[{cur}/{total}] {msg[:60]:<60}", end="", file=sys.stderr, flush=True)


def _save(doc, path: str) -> None:
    from folio.core.pages import save_pdf
    save_pdf(doc, path)
    print(os.path.abspath(path))


def cmd_merge(a) -> int:
    from folio.core.merge import merge_files
    items = []
    for spec in a.files:
        path, _, pages = spec.partition("::")  # file.pdf::1-3,7
        items.append({"path": path, "pages": pages or None})
    res = merge_files(items, a.output, bookmarks=a.bookmarks, blank_between=a.blank, start_odd=a.odd,
                      progress=_progress)
    print(f"\n{res['output']}  ({res['pages']} pages)")
    return 0


def cmd_split(a) -> int:
    from folio.core.split import split_document
    mode = ("every" if a.every else "ranges" if a.ranges else "bookmarks" if a.bookmarks
            else "size" if a.max_size else "blank" if a.blank else "oddeven" if a.odd_even else "single")
    res = split_document(a.file, a.output or os.path.dirname(os.path.abspath(a.file)), mode,
                         every=a.every or 1, ranges=(a.ranges or "").replace(",;", ";"), level=a.bookmarks or 1,
                         max_mb=a.max_size or 10, pattern=a.pattern, password=a.password, progress=_progress)
    print()
    for f in res["files"]:
        print(f["path"])
    return 0


def _edit_and_save(a, fn) -> int:
    import pymupdf as fitz
    from folio.util import parse_page_ranges
    doc = fitz.open(a.file)
    if doc.needs_pass and not doc.authenticate(a.password or ""):
        raise PermissionError("Password required (--password)")
    pages = parse_page_ranges(a.pages, doc.page_count)
    fn(doc, pages)
    _save(doc, a.output or a.file)
    return 0


def cmd_rotate(a) -> int:
    from folio.core.pages import rotate_pages
    return _edit_and_save(a, lambda doc, pages: rotate_pages(doc, pages, a.angle))


def cmd_delete(a) -> int:
    from folio.core.pages import delete_pages
    return _edit_and_save(a, lambda doc, pages: delete_pages(doc, pages))


def cmd_extract(a) -> int:
    import pymupdf as fitz
    from folio.core.pages import extract_pages
    from folio.util import parse_page_ranges
    doc = fitz.open(a.file)
    if doc.needs_pass and not doc.authenticate(a.password or ""):
        raise PermissionError("Password required (--password)")
    for p in extract_pages(doc, parse_page_ranges(a.pages, doc.page_count), a.output, separate=a.separate):
        print(p)
    return 0


def _open(path: str, password: str | None):
    from folio.core.document import PdfDocument
    return PdfDocument.open(path, password)


def cmd_info(a) -> int:
    pd = _open(a.file, a.password)
    doc = pd.doc
    meta = doc.metadata or {}
    info = {
        "file": pd.path, "pages": doc.page_count, "format": meta.get("format"),
        "title": meta.get("title"), "author": meta.get("author"), "producer": meta.get("producer"),
        "encrypted": bool(meta.get("encryption")), "bookmarks": len(doc.get_toc()),
        "has_forms": bool(doc.is_pdf and doc.is_form_pdf),
        "first_page_size_pt": [round(doc[0].rect.width, 1), round(doc[0].rect.height, 1)] if doc.page_count else None,
    }
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_text(a) -> int:
    from folio.util import parse_page_ranges
    pd = _open(a.file, a.password)
    pages = parse_page_ranges(a.pages, pd.page_count)
    out = []
    for p in pages:
        out.append(pd.doc[p].get_text("text", sort=a.sort))
    text = "\f".join(out)
    if a.output:
        with open(a.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="folio", description="Folio PDF toolkit (run without a command to start the app)")
    p.add_argument("--version", action="version", version=f"Folio {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    s = sub.add_parser("info", help="show document information as JSON")
    s.add_argument("file")
    s.add_argument("--password")
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("text", help="extract text")
    s.add_argument("file")
    s.add_argument("-o", "--output")
    s.add_argument("--pages", default="all", help='page ranges, e.g. "1-3,7,10-"')
    s.add_argument("--sort", action="store_true", help="sort blocks in natural reading order")
    s.add_argument("--password")
    s.set_defaults(func=cmd_text)

    s = sub.add_parser("merge", help="combine files into one PDF (file.pdf::1-3 picks pages)")
    s.add_argument("files", nargs="+")
    s.add_argument("-o", "--output", required=True)
    s.add_argument("--bookmarks", choices=["both", "files", "keep", "none"], default="both")
    s.add_argument("--blank", action="store_true", help="blank page between files")
    s.add_argument("--odd", action="store_true", help="start each file on an odd page")
    s.set_defaults(func=cmd_merge)

    s = sub.add_parser("split", help="split a PDF into several files")
    s.add_argument("file")
    s.add_argument("-o", "--output", help="output folder (default: next to the file)")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--every", type=int, metavar="N", help="every N pages")
    g.add_argument("--ranges", help='groups separated by ";", e.g. "1-3;4-10;11-"')
    g.add_argument("--bookmarks", type=int, metavar="LEVEL", help="one file per bookmark of this level")
    g.add_argument("--max-size", type=float, metavar="MB", help="maximum size per file")
    g.add_argument("--blank", action="store_true", help="split at blank separator pages")
    g.add_argument("--odd-even", action="store_true", help="odd pages and even pages")
    g.add_argument("--single", action="store_true", help="one file per page")
    s.add_argument("--pattern", help="file name pattern, tokens {name} {n} {label} {start} {end}")
    s.add_argument("--password")
    s.set_defaults(func=cmd_split)

    for name, helptext, fn in (("rotate", "rotate pages", cmd_rotate), ("delete", "delete pages", cmd_delete)):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("file")
        if name == "rotate":
            s.add_argument("angle", type=int, choices=[90, 180, 270, -90])
        s.add_argument("--pages", default="all")
        s.add_argument("-o", "--output", help="output file (default: overwrite)")
        s.add_argument("--password")
        s.set_defaults(func=fn)

    s = sub.add_parser("ocr", help="recognize text: make scanned PDFs searchable")
    s.add_argument("file", nargs="?")
    s.add_argument("-o", "--output", help="output file (default: overwrite the input)")
    s.add_argument("-l", "--lang", default="eng", help='languages, e.g. "ell+eng"')
    s.add_argument("--engine", default="auto", choices=["auto", "tesseract", "mupdf", "windows"])
    s.add_argument("--model", default="auto", choices=["auto", "system", "best", "fast"])
    s.add_argument("--mode", default="skip", choices=["skip", "redo", "force"],
                   help="skip pages with text / redo old OCR / OCR all pages")
    s.add_argument("--dpi", default="auto")
    s.add_argument("--pages", help='e.g. "1-10"')
    s.add_argument("--jobs", type=int, help="parallel worker processes (default: cores - 1)")
    s.add_argument("--no-deskew", action="store_true")
    s.add_argument("--no-rotate", action="store_true")
    s.add_argument("--no-clean", action="store_true")
    s.add_argument("--list-engines", action="store_true", help="show available engines and languages")
    s.add_argument("--password")
    s.set_defaults(func=cmd_ocr)

    s = sub.add_parser("convert", help="export a PDF to docx, xlsx, pptx, png, jpg, tiff, txt, html, md, json, pdfa")
    s.add_argument("file")
    s.add_argument("-o", "--output", required=True, help="output file (format taken from the extension)")
    s.add_argument("--to", help="format when it differs from the extension (e.g. pdfa, images)")
    s.add_argument("--pages")
    s.add_argument("--dpi", type=int, help="image resolution")
    s.add_argument("--password")
    s.set_defaults(func=cmd_convert)

    s = sub.add_parser("create", help="create PDF from Office files, images, web pages, text, e-books")
    s.add_argument("files", nargs="+", help="files or http(s) URLs")
    s.add_argument("-o", "--output", required=True)
    s.add_argument("--separate", action="store_true", help="one PDF per input (next to --output)")
    s.add_argument("--paper", default="fit", choices=["fit", "A4", "Letter", "A3", "A5", "Legal"],
                   help="page size for images")
    s.set_defaults(func=cmd_create)

    s = sub.add_parser("compress", help="make a PDF smaller")
    s.add_argument("file")
    s.add_argument("-o", "--output", help="output file (default: overwrite)")
    s.add_argument("--preset", default="ebook", choices=["screen", "ebook", "printer", "lossless"])
    s.add_argument("--engine", default="auto", choices=["auto", "folio", "ghostscript"])
    s.add_argument("--gray", action="store_true")
    s.add_argument("--strip-metadata", action="store_true")
    s.add_argument("--password")
    s.set_defaults(func=cmd_compress)

    s = sub.add_parser("extract", help="extract pages into a new PDF")
    s.add_argument("file")
    s.add_argument("--pages", required=True)
    s.add_argument("-o", "--output", required=True)
    s.add_argument("--separate", action="store_true", help="one file per page")
    s.add_argument("--password")
    s.set_defaults(func=cmd_extract)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # concise errors for scripts
        print(f"folio: error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
