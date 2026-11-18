"""Combine several files (PDF, images, XPS, EPUB...) into one PDF."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import pymupdf as fitz

from folio.core.pages import insert_page_list, open_any, replace_file, sanitize_toc
from folio.util import parse_page_ranges

Progress = Callable[[int, int, str], None]


def _noop(*_a) -> None:
    pass


def merge_files(items: list[dict], output: str, *, bookmarks: str = "both", blank_between: bool = False,
                start_odd: bool = False, title: str | None = None, progress: Progress | None = None) -> dict:
    """Merge `items` into `output`.

    items: [{"path": str, "pages": "1-3,7" | None, "rotate": 0|90|180|270, "password": str | None}, ...]
    bookmarks: "files" (one per file), "keep" (original outlines), "both" (originals nested under
               a bookmark per file) or "none".
    blank_between: insert a blank page between files.
    start_odd: make every file start on an odd page (for duplex printing).
    """
    progress = progress or _noop
    if not items:
        raise ValueError("Nothing to merge")
    out = fitz.open()
    toc: list[list] = []
    total = len(items)
    for i, item in enumerate(items):
        path = item["path"]
        name = Path(path).stem
        progress(i, total, f"Adding {Path(path).name}")
        src = open_any(path, item.get("password"))
        try:
            pages = parse_page_ranges(item.get("pages"), src.page_count)
            start = out.page_count
            if start_odd and start % 2 == 1:
                ref = out[-1].rect
                out.new_page(width=ref.width, height=ref.height)
                start += 1
            insert_page_list(out, src, pages, rotate=int(item.get("rotate", 0)) % 360)
            nested = 0
            if bookmarks in ("files", "both"):
                toc.append([1, name, start + 1])
                nested = 1
            if bookmarks in ("keep", "both"):
                first_new = {}
                for k, old in enumerate(pages):
                    first_new.setdefault(old + 1, start + k + 1)
                for entry in src.get_toc(simple=True):
                    lvl, ttl, pg = entry[0], entry[1], entry[2]
                    if pg in first_new:
                        toc.append([lvl + nested, ttl, first_new[pg]])
        finally:
            src.close()
        if blank_between and i < total - 1:
            ref = out[-1].rect
            out.new_page(width=ref.width, height=ref.height)
    if toc:
        out.set_toc(sanitize_toc(toc))
    meta = {"title": title or Path(output).stem, "producer": "Folio", "creator": "Folio"}
    out.set_metadata(meta)
    progress(total, total, "Saving…")
    os.makedirs(os.path.dirname(os.path.abspath(output)) or ".", exist_ok=True)
    tmp = output + ".folio-tmp"
    out.save(tmp, garbage=3, deflate=True, use_objstms=1)
    pages = out.page_count
    out.close()
    replace_file(tmp, output)
    return {"output": os.path.abspath(output), "pages": pages, "size": os.path.getsize(output)}
