"""Compare two documents word by word and mark the differences."""
from __future__ import annotations

import difflib
import os
import unicodedata
from dataclasses import dataclass, field

import pymupdf as fitz


@dataclass
class Change:
    kind: str                  # "removed" | "added" | "changed"
    old_text: str
    new_text: str
    old_page: int | None
    new_page: int | None
    old_rects: list = field(default_factory=list)
    new_rects: list = field(default_factory=list)


def _words(doc: fitz.Document, progress=None, offset: int = 0, total: int = 0) -> list[tuple[str, int, fitz.Rect]]:
    from folio.core.textmodel import SPACE_TABLE
    out = []
    for pno in range(doc.page_count):
        if progress is not None and pno % 10 == 0:
            progress(offset + pno, total, "Reading text")
        for x0, y0, x1, y1, w, *_ in doc[pno].get_text("words", sort=True):
            w = unicodedata.normalize("NFC", w.translate(SPACE_TABLE)).strip()
            if w:
                out.append((w, pno, fitz.Rect(x0, y0, x1, y1)))
    return out


def compare(path_a: str, path_b: str, progress=None) -> dict:
    a, b = fitz.open(path_a), fitz.open(path_b)
    total = a.page_count + b.page_count
    wa = _words(a, progress, 0, total)
    wb = _words(b, progress, a.page_count, total)
    if progress is not None:
        progress(total, total, "Comparing")
    sm = difflib.SequenceMatcher(None, [w[0] for w in wa], [w[0] for w in wb], autojunk=len(wa) > 40000)
    changes = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        old, new = wa[i1:i2], wb[j1:j2]
        kind = {"delete": "removed", "insert": "added", "replace": "changed"}[tag]
        changes.append(Change(kind, " ".join(w[0] for w in old), " ".join(w[0] for w in new),
                              old[0][1] if old else None, new[0][1] if new else None,
                              [(w[1], w[2]) for w in old], [(w[1], w[2]) for w in new]))
    same = sm.ratio()
    result = {"changes": changes, "similarity": round(100 * same, 1), "pages_a": a.page_count,
              "pages_b": b.page_count, "words_a": len(wa), "words_b": len(wb)}
    a.close()
    b.close()
    return result


def mark_differences(path_a: str, path_b: str, out_a: str, out_b: str, changes: list[Change]) -> None:
    """Copies of both documents with removed words highlighted red (old) and added words green (new)."""
    for src, dst, attr, color in ((path_a, out_a, "old_rects", (1, 0.35, 0.35)), (path_b, out_b, "new_rects", (0.3, 0.85, 0.4))):
        doc = fitz.open(src)
        by_page: dict[int, list] = {}
        for ch in changes:
            for pno, r in getattr(ch, attr):
                by_page.setdefault(pno, []).append(r)
        for pno, rects in by_page.items():
            page = doc[pno]
            annot = page.add_highlight_annot([r.quad for r in rects])
            annot.set_colors(stroke=color)
            annot.set_info({"title": "Folio compare", "content": "removed" if attr == "old_rects" else "added"})
            annot.update()
        doc.save(dst, garbage=1, deflate=True)
        doc.close()


def compare_job(path_a: str, path_b: str, out_a: str, out_b: str, progress=None) -> dict:
    """Background job: compare, write marked copies, and return plain (picklable) results."""
    res = compare(path_a, path_b, progress)
    if res["changes"]:
        mark_differences(path_a, path_b, out_a, out_b, res["changes"])
    res["changes"] = [(c.kind, c.old_text, c.new_text, c.old_page, c.new_page,
                       [(p, tuple(r)) for p, r in c.old_rects], [(p, tuple(r)) for p, r in c.new_rects])
                      for c in res["changes"]]
    res["marked"] = (out_a, out_b) if res["changes"] else None
    return res


def changes_from_job(rows: list) -> list[Change]:
    return [Change(k, o, n, op, np_, [(p, fitz.Rect(r)) for p, r in orr], [(p, fitz.Rect(r)) for p, r in nr])
            for k, o, n, op, np_, orr, nr in rows]


def report_text(result: dict, name_a: str, name_b: str, limit: int = 500) -> str:
    lines = [f"Comparing “{os.path.basename(name_a)}” with “{os.path.basename(name_b)}”",
             f"Text similarity {result['similarity']}% · {len(result['changes'])} differences", ""]
    for ch in result["changes"][:limit]:
        where = f"p.{(ch.old_page if ch.old_page is not None else ch.new_page) + 1}"
        if ch.kind == "removed":
            lines.append(f"{where}  − {ch.old_text}")
        elif ch.kind == "added":
            lines.append(f"{where}  + {ch.new_text}")
        else:
            lines.append(f"{where}  “{ch.old_text}” → “{ch.new_text}”")
    return "\n".join(lines)
