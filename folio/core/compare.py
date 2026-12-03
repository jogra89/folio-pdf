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


def pair_pages(a: fitz.Document, b: fitz.Document) -> list[tuple]:
    """[(page of a, page of b)] with None for an added / removed page, so one new page does not shift the rest."""
    import numpy as np

    def key(doc, pno):
        pix = doc[pno].get_pixmap(matrix=fitz.Matrix(24 / doc[pno].rect.width, 32 / doc[pno].rect.height),
                                  colorspace=fitz.csGRAY, alpha=False)
        return set(doc[pno].get_text().split()), np.frombuffer(pix.samples, np.uint8).astype(np.int16)[:24 * 32]
    ka, kb = [key(a, i) for i in range(a.page_count)], [key(b, i) for i in range(b.page_count)]

    def like(x, y) -> float:
        if x[0] or y[0]:
            return len(x[0] & y[0]) / len(x[0] | y[0])
        if x[1].shape != y[1].shape:
            return 0.0
        return max(0.0, 1 - float(np.abs(x[1] - y[1]).mean()) / 24)

    def equal(x, y) -> bool:
        return x[0] == y[0] and x[1].shape == y[1].shape and int(np.abs(x[1] - y[1]).max(initial=0)) < 12
    n, m = len(ka), len(kb)
    head = 0
    while head < min(n, m) and equal(ka[head], kb[head]):
        head += 1
    tail = 0
    while tail < min(n, m) - head and equal(ka[n - 1 - tail], kb[m - 1 - tail]):
        tail += 1
    na, nb = n - head - tail, m - head - tail
    middle: list[tuple] = []
    if na * nb > 250_000 or na == nb == 1:
        middle = [(i if i < na else None, i if i < nb else None) for i in range(max(na, nb))]
    else:
        sim = [[like(ka[head + i], kb[head + j]) for j in range(nb)] for i in range(na)]
        best = [[0.0] * (nb + 1) for _ in range(na + 1)]
        for i in range(na - 1, -1, -1):
            for j in range(nb - 1, -1, -1):
                s = sim[i][j]
                best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + s if s > 0.3 else 0.0)
        i = j = 0
        gone, new = [], []

        def flush():        # pages with nothing alike at the same place: show them next to each other
            for k in range(max(len(gone), len(new))):
                middle.append((gone[k] if k < len(gone) else None, new[k] if k < len(new) else None))
            gone.clear()
            new.clear()
        while i < na or j < nb:
            if i < na and j < nb and sim[i][j] > 0.3 and best[i][j] == best[i + 1][j + 1] + sim[i][j]:
                flush()
                middle.append((i, j))
                i, j = i + 1, j + 1
            elif j >= nb or (i < na and best[i + 1][j] >= best[i][j + 1]):
                gone.append(i)
                i += 1
            else:
                new.append(j)
                j += 1
        flush()
    out = [(i, i) for i in range(head)]
    out += [(None if x is None else x + head, None if y is None else y + head) for x, y in middle]
    return out + [(n - tail + i, m - tail + i) for i in range(tail)]


def visual_compare(path_a: str, path_b: str, output: str, dpi: int = 100, progress=None) -> dict:
    """PDF with both versions side by side; everything that looks different has a red frame
    (text, images, lines, layout). Added and removed pages are recognised."""
    import cv2
    import numpy as np

    def image(doc, pno):
        if pno is None:
            return None
        pix = doc[pno].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
        return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy()
    a, b = fitz.open(path_a), fitz.open(path_b)
    for d, path in ((a, path_a), (b, path_b)):
        if d.needs_pass:
            raise ValueError(f"{os.path.basename(path)} is protected with a password. Save a copy without it first.")
        if d.is_pdf:
            d.bake()         # comments and form fields become part of the (in-memory) page, so they show too
    pairs = pair_pages(a, b)
    n = len(pairs)
    out = fitz.open()
    font = r"C:\Windows\Fonts\arial.ttf"
    label_font = {"fontname": "lab", "fontfile": font} if os.path.exists(font) else {"fontname": "helv"}
    different = []
    for pno, (na, nb) in enumerate(pairs):
        if progress:
            progress(pno, n, f"Page {pno + 1}")
        ia, ib = image(a, na), image(b, nb)
        h = max(x.shape[0] for x in (ia, ib) if x is not None)
        w = max(x.shape[1] for x in (ia, ib) if x is not None)

        def canvas(x):
            c = np.full((h, w, 3), 255, np.uint8)
            if x is not None:
                c[: x.shape[0], : x.shape[1]] = x
            return c
        ca, cb = canvas(ia), canvas(ib)
        rects = []
        if ia is None or ib is None:
            rects = [(0, 0, w, h)]
        else:
            ga = cv2.GaussianBlur(cv2.cvtColor(ca, cv2.COLOR_RGB2GRAY), (0, 0), 1.1)
            gb = cv2.GaussianBlur(cv2.cvtColor(cb, cv2.COLOR_RGB2GRAY), (0, 0), 1.1)
            diff = np.maximum(cv2.absdiff(ga, gb), (cv2.absdiff(ca, cb).max(2) // 2))
            mask = (diff > 34).astype(np.uint8)
            mask = cv2.dilate(mask, np.ones((max(3, dpi // 12), max(3, dpi // 8)), np.uint8))
            for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
                x, y, cw, ch = cv2.boundingRect(c)
                if cw * ch > 40:
                    rects.append((x, y, x + cw, y + ch))
        if rects:
            different.append(pno)
        k = 72 / dpi
        gap = 14
        pw, ph = w * k, h * k
        page = out.new_page(width=2 * pw + gap, height=ph + 22)
        for j, (src_no, doc, label) in enumerate(((na, a, "A"), (nb, b, "B"))):
            x0 = j * (pw + gap)
            r = fitz.Rect(x0, 22, x0 + pw, 22 + ph)
            if src_no is not None:
                src = doc[src_no].rect
                page.show_pdf_page(fitz.Rect(x0, 22, x0 + src.width, 22 + src.height), doc, src_no)
            page.draw_rect(r, color=(0.75, 0.75, 0.78), width=0.6)
            where = f"p. {src_no + 1}" if src_no is not None else "-"
            page.insert_text((x0 + 4, 15), f"{label}   {os.path.basename(path_a if j == 0 else path_b)[:40]}   {where}",
                             fontsize=9, color=(0.35, 0.35, 0.4), **label_font)
            for (rx0, ry0, rx1, ry1) in rects[:400]:
                page.draw_rect(fitz.Rect(x0 + rx0 * k, 22 + ry0 * k, x0 + rx1 * k, 22 + ry1 * k), color=(0.88, 0.1, 0.1),
                               width=1.1, fill=(1, 0.2, 0.2), fill_opacity=0.10)
    kinds = {p: "added" if pairs[p][0] is None else "removed" if pairs[p][1] is None else "changed" for p in different}
    out.set_toc([[1, f"Page {p + 1}: {kinds[p]}", p + 1] for p in different])
    out.subset_fonts()
    out.save(output, garbage=3, deflate=True)
    res = {"output": output, "pages": n, "different": different}
    for d in (a, b, out):
        d.close()
    return res
