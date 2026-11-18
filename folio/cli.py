"""Command-line interface: `folio <command> ...` (also `python -m folio <command>`).

Every heavy operation available in the GUI is also scriptable here, which makes batch work fast.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from folio import __version__

COMMANDS = {"info", "text"}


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
