"""Split a document into several PDFs.

Modes
-----
every      – every N pages
ranges     – explicit groups: "1-3; 4-10; 11-" (';' or new lines separate output files)
bookmarks  – one file per bookmark at a given outline level (title becomes the file name)
size       – parts no larger than a given size
blank      – blank pages (e.g. scanner separator sheets) start a new file; blanks are dropped
oddeven    – odd pages and even pages
single     – one file per page
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

import pymupdf as fitz

from folio.core.pages import extract_to_document, is_blank_page, replace_file
from folio.util import parse_page_ranges, sanitize_filename

Progress = Callable[[int, int, str], None]
MODES = ("every", "ranges", "bookmarks", "size", "blank", "oddeven", "single")


def _noop(*_a) -> None:
    pass


def plan_split(doc: fitz.Document, mode: str, *, every: int = 1, ranges: str = "", level: int = 1,
               max_bytes: int = 10 * 1024 * 1024, progress: Progress | None = None) -> list[tuple[str, list[int]]]:
    """Return [(label, [pages...]), ...] describing the output files."""
    progress = progress or _noop
    n = doc.page_count
    if mode == "every":
        k = max(1, int(every))
        return [(f"{i + 1}-{min(i + k, n)}", list(range(i, min(i + k, n)))) for i in range(0, n, k)]
    if mode == "single":
        return [(str(i + 1), [i]) for i in range(n)]
    if mode == "oddeven":
        parts = [("odd", list(range(0, n, 2))), ("even", list(range(1, n, 2)))]
        return [p for p in parts if p[1]]
    if mode == "ranges":
        groups = [g.strip() for g in re.split(r"[;\n]+", ranges or "") if g.strip()]
        if not groups:
            raise ValueError("Enter at least one page range")
        return [(g.replace(" ", ""), parse_page_ranges(g, n)) for g in groups]
    if mode == "bookmarks":
        # bookmarks at or above the chosen level start a new file; same-page entries collapse
        # (the deepest title wins, e.g. "Chapter 2" + "2.1 Intro" on one page -> "2.1 Intro")
        by_page: dict[int, tuple[int, str]] = {}
        for lvl, title, page in doc.get_toc(simple=True):
            if lvl <= level and 1 <= page <= n:
                prev = by_page.get(page - 1)
                if prev is None or lvl > prev[0]:
                    by_page[page - 1] = (lvl, title)
        starts = [(p, t) for p, (_l, t) in sorted(by_page.items())]
        if not starts:
            raise ValueError("This document has no bookmarks at that level")
        parts = []
        if starts[0][0] > 0:
            parts.append(("Front matter", list(range(0, starts[0][0]))))
        for i, (p, title) in enumerate(starts):
            end = starts[i + 1][0] if i + 1 < len(starts) else n
            if end > p:
                parts.append((title, list(range(p, end))))
        return parts
    if mode == "blank":
        parts, cur = [], []
        for i in range(n):
            if i % 10 == 0:
                progress(i, n, "Looking for blank pages…")
            if is_blank_page(doc[i]):
                if cur:
                    parts.append(cur)
                cur = []
            else:
                cur.append(i)
        if cur:
            parts.append(cur)
        return [(f"{p[0] + 1}-{p[-1] + 1}", p) for p in parts]
    if mode == "size":
        return _plan_by_size(doc, max_bytes, progress)
    raise ValueError(f"Unknown split mode: {mode}")


def _part_size(doc: fitz.Document, pages: list[int]) -> int:
    part = extract_to_document(doc, pages)
    try:
        return len(part.tobytes(garbage=3, deflate=True, use_objstms=1))
    finally:
        part.close()


def _plan_by_size(doc: fitz.Document, max_bytes: int, progress: Progress) -> list[tuple[str, list[int]]]:
    n = doc.page_count
    # Estimate each page's size on its own (over-estimates shared fonts/images: conservative).
    sizes = []
    for i in range(n):
        if i % 5 == 0:
            progress(i, n, "Measuring pages…")
        sizes.append(_part_size(doc, [i]))
    parts, cur, acc = [], [], 0
    for i, s in enumerate(sizes):
        if cur and acc + s > max_bytes:
            parts.append(cur)
            cur, acc = [], 0
        cur.append(i)
        acc += s
    if cur:
        parts.append(cur)
    # Shared resources make real parts smaller than the estimate: try merging neighbours back.
    merged: list[list[int]] = []
    for p in parts:
        if merged and _part_size(doc, merged[-1] + p) <= max_bytes:
            merged[-1] = merged[-1] + p
        else:
            merged.append(p)
    return [(f"{p[0] + 1}-{p[-1] + 1}", p) for p in merged]


def output_name(pattern: str, stem: str, index: int, count: int, label: str, pages: list[int]) -> str:
    width = len(str(count))
    name = pattern.format(name=stem, n=str(index + 1).zfill(width), label=label,
                          start=pages[0] + 1, end=pages[-1] + 1)
    return sanitize_filename(name)


def split_document(input_path: str, output_dir: str, mode: str, *, every: int = 1, ranges: str = "",
                   level: int = 1, max_mb: float = 10.0, pattern: str | None = None,
                   password: str | None = None, progress: Progress | None = None) -> dict:
    progress = progress or _noop
    doc = fitz.open(input_path)
    if doc.needs_pass and not doc.authenticate(password or ""):
        raise PermissionError("Password required")
    stem = Path(input_path).stem
    if pattern is None:
        pattern = "{name} - {label}" if mode == "bookmarks" else "{name}_part{n}"
    parts = plan_split(doc, mode, every=every, ranges=ranges, level=level,
                       max_bytes=int(max_mb * 1024 * 1024), progress=progress)
    if not parts:
        raise ValueError("Nothing to split")
    os.makedirs(output_dir, exist_ok=True)
    written = []
    used = set()
    for i, (label, pages) in enumerate(parts):
        progress(i, len(parts), f"Writing part {i + 1} of {len(parts)}")
        name = output_name(pattern, stem, i, len(parts), label, pages)
        base, k = name, 2
        while name.lower() in used:
            name = f"{base} ({k})"
            k += 1
        used.add(name.lower())
        out = extract_to_document(doc, pages)
        path = os.path.join(output_dir, name + ".pdf")
        tmp = path + ".folio-tmp"
        out.save(tmp, garbage=3, deflate=True, use_objstms=1)
        out.close()
        replace_file(tmp, path)
        written.append({"path": path, "pages": len(pages), "label": label})
    doc.close()
    progress(len(parts), len(parts), "Done")
    return {"files": written, "output_dir": os.path.abspath(output_dir)}
