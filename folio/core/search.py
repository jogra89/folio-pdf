"""Text search: case/accent-insensitive by default, whole-word and regex modes.

A cheap pre-filter on ``page.get_text()`` skips pages without matches; only pages
with hits get the (slower) character-level model to compute highlight rectangles.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable

import pymupdf as fitz

from folio.core.textmodel import SPACE_TABLE, PageText


@dataclass(frozen=True)
class SearchOptions:
    query: str
    case_sensitive: bool = False
    whole_words: bool = False
    regex: bool = False
    ignore_accents: bool = True


@dataclass
class SearchHit:
    page: int
    start: int
    end: int
    rects: list = field(default_factory=list)  # fitz.Rect, page coordinates
    context: tuple = ("", "", "")  # (before, match, after)


@lru_cache(maxsize=4096)
def _fold_char(c: str, ignore_accents: bool, case_sensitive: bool) -> str:
    s = c
    if ignore_accents:
        s = "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")
    if not case_sensitive:
        s = s.casefold()
    return s


def normalize(text: str, ignore_accents: bool, case_sensitive: bool) -> tuple[str, list[int]]:
    """Fold text and return (folded, index_map) where index_map[k] = source index of folded char k."""
    if case_sensitive and not ignore_accents:
        return text, list(range(len(text)))
    out, imap = [], []
    for i, c in enumerate(text):
        f = _fold_char(c, ignore_accents, case_sensitive) if ord(c) > 127 or not case_sensitive else c
        if f:
            out.append(f)
            imap.extend([i] * len(f))
    return "".join(out), imap


def compile_query(opts: SearchOptions) -> re.Pattern:
    q = opts.query
    if not q:
        raise ValueError("Empty search")
    if opts.regex:
        pattern = q
        flags = 0 if opts.case_sensitive else re.IGNORECASE
    else:
        folded, _ = normalize(q.strip(), opts.ignore_accents, opts.case_sensitive)
        parts = [re.escape(p) for p in folded.split()]
        pattern = r"\s+".join(parts) if parts else re.escape(folded)
        flags = 0
    if opts.whole_words:
        pattern = rf"(?<!\w)(?:{pattern})(?!\w)"
    try:
        return re.compile(pattern, flags | re.UNICODE)
    except re.error as e:
        raise ValueError(f"Invalid regular expression: {e}") from e


_WS = dict(SPACE_TABLE)
_WS[0x0A] = " "  # line breaks behave like spaces so phrases match across lines


def _fold_for(opts: SearchOptions, text: str) -> tuple[str, list[int]]:
    text = text.translate(_WS)
    if opts.regex:
        return text, list(range(len(text)))
    return normalize(text, opts.ignore_accents, opts.case_sensitive)


def search_page(page: fitz.Page, opts: SearchOptions, pattern: re.Pattern | None = None,
                get_text_model: Callable[[int], PageText] | None = None,
                max_hits: int = 5000) -> list[SearchHit]:
    pattern = pattern or compile_query(opts)
    raw = page.get_text("text", flags=fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_WHITESPACE)
    folded, _ = _fold_for(opts, raw)
    if not pattern.search(folded):
        return []
    model = get_text_model(page.number) if get_text_model else PageText(page)
    folded, imap = _fold_for(opts, model.text)
    hits = []
    for m in pattern.finditer(folded):
        if m.end() <= m.start():
            continue
        a = imap[m.start()]
        b = imap[m.end() - 1] + 1
        rects = model.rects_for_range(a, b)
        if not rects:
            continue
        hits.append(SearchHit(page.number, a, b, rects, _context(model.text, a, b)))
        if len(hits) >= max_hits:
            break
    return hits


def _context(text: str, a: int, b: int, width: int = 40) -> tuple[str, str, str]:
    left = ("…" if a > width else "") + text[max(0, a - width):a].replace("\n", " ")
    mid = text[a:b].replace("\n", " ")
    right = text[b:b + width].replace("\n", " ") + ("…" if b + width < len(text) else "")
    return left, mid, right
