"""Command-line interface: `folio <command> ...` (also `python -m folio <command>`).

Every heavy operation available in the GUI is also scriptable here, which makes batch work fast.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from folio import __version__

COMMANDS = {"info", "text", "merge", "split", "rotate", "delete", "extract", "ocr", "convert", "create", "compress",
            "protect", "unprotect", "redact", "watermark", "number", "compare"}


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
    if a.lang:
        langs = a.lang.split("+")
    else:
        from folio.core.ocr.engines import make_engine
        from folio.core.ocr.languages import default_languages
        langs = default_languages(make_engine("auto").languages()) or ["eng"]
    opts = {"engine": a.engine, "langs": langs, "dpi": a.dpi, "mode": a.mode, "model": a.model,
            "deskew": not a.no_deskew, "autorotate": not a.no_rotate, "clean": not a.no_clean}
    res = ocr_document(a.file, a.output or a.file, opts, pages=pages, workers=a.jobs, password=a.password,
                       progress=_progress)
    print()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _progress(cur: int, total: int, msg: str = "") -> None:
    if total:
        print(f"\r[{cur}/{total}] {msg[:60]:<60}", end="", file=sys.stderr, flush=True)


def _save(doc, path: str, encryption: dict | None = None) -> None:
    """Save; a password-protected input keeps its protection unless `encryption` says otherwise."""
    import pymupdf as fitz
    from folio.core.pages import save_pdf
    if encryption is None and (doc.metadata or {}).get("encryption"):
        encryption = {"encryption": fitz.PDF_ENCRYPT_KEEP}
    save_pdf(doc, path, encryption=encryption)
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
    from folio.util import parse_page_ranges
    doc = _open_doc(a)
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


def _open_doc(a):
    """Open a.file for editing. Read into memory so the result can overwrite the same file
    (Windows cannot replace a file that is still open)."""
    import pymupdf as fitz
    with open(a.file, "rb") as f:
        doc = fitz.open(stream=f.read(), filetype="pdf")
    if doc.needs_pass and not doc.authenticate(getattr(a, "password", None) or ""):
        raise PermissionError("Password required (--password)")
    if getattr(a, "password", None):
        doc.authenticate(a.password)  # unlock restrictions too when it is the permissions password
    return doc


def cmd_protect(a) -> int:
    from folio.core import protect as P
    doc = _open_doc(a)
    if (doc.metadata or {}).get("encryption") and (doc.permissions & P.ALL_PERMS) != P.ALL_PERMS:
        raise PermissionError("This file restricts changes to its security: give its permissions password "
                              "with --password")
    allowed = None if a.allow is None else {x.strip() for x in a.allow.split(",") if x.strip()}
    unknown = (allowed or set()) - {k for k, _l, _b in P.PERMISSIONS}
    if unknown:
        raise ValueError(f"Unknown permission(s): {', '.join(sorted(unknown))}. "
                         f"Use: {', '.join(k for k, _l, _b in P.PERMISSIONS)}")
    if a.permissions_password and allowed is None:
        allowed = {"print", "print_hq", "accessibility"}
    _save(doc, a.output or a.file, P.security_settings(a.open_password or "", a.permissions_password or "", allowed))
    return 0


def cmd_unprotect(a) -> int:
    from folio.core import protect as P
    doc = _open_doc(a)
    if (doc.metadata or {}).get("encryption") and (doc.permissions & P.ALL_PERMS) != P.ALL_PERMS:
        raise PermissionError("Removing the restrictions needs the permissions password (--password)")
    _save(doc, a.output or a.file, P.remove_security())
    return 0


REDACT_PATTERNS = {"email": "Email addresses", "phone": "Phone numbers", "card": "Credit card numbers",
                   "iban": "IBAN", "date": "Dates", "afm": "Greek VAT number (ΑΦΜ)", "adt": "Greek ID card (ΑΔΤ)",
                   "url": "Web addresses"}


def cmd_redact(a) -> int:
    from folio.core import protect as P
    from folio.util import parse_page_ranges
    doc = _open_doc(a)
    names = []
    for p in a.pattern or []:
        name = REDACT_PATTERNS.get(p.lower())
        if name is None:
            raise ValueError(f"Unknown pattern {p!r}. Patterns: {', '.join(REDACT_PATTERNS)}")
        names.append(name)
    if not a.text and not names:
        raise ValueError("Give --text and/or --pattern")
    hits = P.search_matches(doc, a.text or "", names, parse_page_ranges(a.pages, doc.page_count),
                            case_sensitive=a.case, regex=a.regex)
    for pno, text, rects, _ctx in hits:
        P.mark(doc[pno], rects)
    P.apply(doc)
    if a.sanitize:
        P.sanitize(doc)
    print(f"redacted {len(hits)} match(es)", file=sys.stderr)
    _save(doc, a.output or a.file)
    return 0


def cmd_watermark(a) -> int:
    from folio.core import stamping as S
    from folio.util import parse_page_ranges
    doc = _open_doc(a)
    if not a.text and not a.image:
        raise ValueError("Give --text or --image")
    color = tuple(int(a.color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
    S.add_watermark(doc, a.text or "", a.image, parse_page_ranges(a.pages, doc.page_count), size=a.size,
                    color=color, opacity=a.opacity, angle=a.angle, behind=a.behind, position=a.position)
    _save(doc, a.output or a.file)
    return 0


def cmd_number(a) -> int:
    from folio.core import stamping as S
    from folio.util import parse_page_ranges
    doc = _open_doc(a)
    text = a.format or ("<<bates>>" if a.bates_prefix is not None else "Page <<page>> of <<pages>>")
    S.add_header_footer(doc, {a.position: text}, parse_page_ranges(a.pages, doc.page_count), size=a.size,
                        filename=os.path.basename(a.file), bates_prefix=a.bates_prefix or "",
                        bates_start=a.bates_start, bates_digits=a.bates_digits, skip_first=a.skip_first)
    _save(doc, a.output or a.file)
    return 0


def cmd_compare(a) -> int:
    from folio.core import compare as C
    res = C.compare(a.old, a.new, progress=_progress)
    print(file=sys.stderr)
    report = C.report_text(res, a.old, a.new, limit=100000)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write(report)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(report)
    if a.marked and res["changes"]:
        os.makedirs(a.marked, exist_ok=True)
        from pathlib import Path
        out_a = os.path.join(a.marked, f"{Path(a.old).stem} (older, marked).pdf")
        out_b = os.path.join(a.marked, f"{Path(a.new).stem} (newer, marked).pdf")
        C.mark_differences(a.old, a.new, out_a, out_b, res["changes"])
        print(out_a, out_b, sep="\n", file=sys.stderr)
    return 0 if not res["changes"] else 1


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
    s.add_argument("-l", "--lang", default="", help='languages, e.g. "ell+eng" (default: English and the languages of this PC)')
    s.add_argument("--engine", default="auto", choices=["auto", "folio", "tesseract", "mupdf", "windows"])
    s.add_argument("--model", default="auto", choices=["auto", "system", "best", "fast"])
    s.add_argument("--mode", default="skip", choices=["skip", "redo", "force"],
                   help="skip pages with text / redo old OCR / OCR all pages")
    s.add_argument("--dpi", default="auto")
    s.add_argument("--pages", help='e.g. "1-10"')
    s.add_argument("--jobs", type=int, help="pages read at the same time (default: chosen from cores and free memory)")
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

    s = sub.add_parser("protect", help="encrypt (AES-256) with a password to open and/or restrictions")
    s.add_argument("file")
    s.add_argument("-o", "--output", help="output file (default: overwrite)")
    s.add_argument("--open-password", help="password needed to open the file")
    s.add_argument("--permissions-password", help="password that guards the restrictions")
    s.add_argument("--allow", help="allowed actions with --permissions-password, e.g. print,print_hq,copy,"
                                   "annotate,form,modify,assemble,accessibility (default: print,accessibility)")
    s.add_argument("--password", help="current password of an already protected file")
    s.set_defaults(func=cmd_protect)

    s = sub.add_parser("unprotect", help="remove passwords and restrictions")
    s.add_argument("file")
    s.add_argument("-o", "--output", help="output file (default: overwrite)")
    s.add_argument("--password", help="the permissions (owner) password")
    s.set_defaults(func=cmd_unprotect)

    s = sub.add_parser("redact", help="permanently remove text matching words, a regex or patterns")
    s.add_argument("file")
    s.add_argument("-o", "--output", help="output file (default: overwrite)")
    s.add_argument("--text", help="words or phrase to remove (a regex with --regex)")
    s.add_argument("--regex", action="store_true")
    s.add_argument("--case", action="store_true", help="match case")
    s.add_argument("--pattern", action="append", help="built-in pattern, repeatable: email, phone, card, iban, "
                                                      "date, afm (Greek VAT no.), adt (Greek ID card), url")
    s.add_argument("--pages", default="all")
    s.add_argument("--sanitize", action="store_true", help="also remove metadata, attachments, scripts")
    s.add_argument("--password")
    s.set_defaults(func=cmd_redact)

    s = sub.add_parser("watermark", help="add a text or image watermark")
    s.add_argument("file")
    s.add_argument("-o", "--output", help="output file (default: overwrite)")
    s.add_argument("--text")
    s.add_argument("--image")
    s.add_argument("--size", type=float, default=60)
    s.add_argument("--color", default="#c01c1c")
    s.add_argument("--opacity", type=float, default=0.3)
    s.add_argument("--angle", type=float, default=45)
    s.add_argument("--position", default="center", choices=["center", "top", "bottom", "tile"])
    s.add_argument("--behind", action="store_true", help="behind the page content")
    s.add_argument("--pages", default="all")
    s.add_argument("--password")
    s.set_defaults(func=cmd_watermark)

    s = sub.add_parser("number", help="add page numbers, Bates numbers or a header/footer line")
    s.add_argument("file")
    s.add_argument("-o", "--output", help="output file (default: overwrite)")
    s.add_argument("--format", help='text with tokens <<page>> <<pages>> <<label>> <<date>> <<file>> <<bates>> '
                                    '(default: "Page <<page>> of <<pages>>")')
    s.add_argument("--position", default="bottom-center",
                   choices=[f"{v}-{h}" for v in ("top", "bottom") for h in ("left", "center", "right")])
    s.add_argument("--size", type=float, default=10)
    s.add_argument("--bates-prefix", help="Bates numbering prefix (implies <<bates>>)")
    s.add_argument("--bates-start", type=int, default=1)
    s.add_argument("--bates-digits", type=int, default=6)
    s.add_argument("--skip-first", action="store_true")
    s.add_argument("--pages", default="all")
    s.add_argument("--password")
    s.set_defaults(func=cmd_number)

    s = sub.add_parser("compare", help="list text differences between two PDFs (exit code 1 if any)")
    s.add_argument("old")
    s.add_argument("new")
    s.add_argument("--report", help="write the report to this text file")
    s.add_argument("--marked", metavar="FOLDER", help="write copies with the differences highlighted")
    s.set_defaults(func=cmd_compare)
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
