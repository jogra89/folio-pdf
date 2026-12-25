"""OCR pipeline: per-page recognition (runs in worker processes) + assembly of the text layer.

Per page: classify -> render at the scan's native resolution -> fix orientation (90/180/270) ->
clean background -> deskew -> recognise -> map every word back to exact PDF coordinates.
The visible page content is never modified (except the page rotation when auto-rotating).
"""
from __future__ import annotations

import os
import statistics
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Callable

import numpy as np
import pymupdf as fitz

from folio.core.ocr import preprocess as pp
from folio.core.ocr import textlayer as tl
from folio.core.ocr.engines import EngineError, make_engine
from folio.core.ocr.scripts import fix_lines

DEFAULTS = {
    "engine": "auto",      # auto | folio | tesseract | mupdf | windows
    "langs": ["eng"],
    "dpi": "auto",         # auto | 200 | 300 | 400 | 600
    "mode": "skip",        # skip pages with text | redo (replace old OCR) | force (all pages)
    "deskew": True,
    "autorotate": True,
    "clean": True,
    "model": "auto",       # tesseract models: auto | system | best | fast
    "tesseract": None,     # path to tesseract.exe (auto-detected when None)
}

def _open(path: str, password: str | None = None) -> fitz.Document:
    # Opened per task and closed afterwards: idle worker processes must not keep the file locked
    # (Windows), e.g. when batch OCR overwrites the originals.
    doc = fitz.open(path)
    if doc.needs_pass:
        doc.authenticate(password or "")
    return doc


def classify(page: fitz.Page) -> tuple[str, int]:
    """('text' | 'ocr' | 'image' | 'blank', number of visible characters)."""
    trace = page.get_texttrace()
    visible = sum(len(s["chars"]) for s in trace if s["type"] != 3 and s.get("opacity", 1) > 0.01)
    invisible = sum(len(s["chars"]) for s in trace if s["type"] == 3 or s.get("opacity", 1) <= 0.01)
    if visible >= 20:
        return "text", visible
    if invisible and not visible:
        return "ocr", 0
    if not page.get_bboxlog():
        return "blank", visible
    return "image", visible


def choose_dpi(page: fitz.Page, setting) -> int:
    if setting not in (None, "auto"):
        return int(setting)
    best_dpi, best_area = None, 0.0
    page_area = max(1.0, page.rect.width * page.rect.height)
    for info in page.get_image_info():
        r = fitz.Rect(info["bbox"])
        if r.is_empty or r.width < 1:
            continue
        area = r.width * r.height
        if area > best_area:
            best_area = area
            best_dpi = max(info["width"] / (r.width / 72), info["height"] / (r.height / 72))
    if best_dpi and best_area / page_area > 0.3:
        return int(min(400, max(250, best_dpi)))
    return 300


def _recognize(engine, img: np.ndarray, langs: list[str], dpi: int) -> list:
    lines = engine.recognize(img, langs, dpi)
    if not engine.settled:
        fix_lines(lines)  # µ -> μ, Latin H -> Greek Η inside Greek words, etc.
    return lines


def uses_folio_ai(options: dict) -> bool:
    """Will these options be read by Folio AI (few workers, several threads each)?"""
    from folio.core.ocr import neural
    if options.get("engine", "auto") not in ("auto", "folio") or not neural.supports(options.get("langs") or ["eng"]):
        return False
    try:
        return make_engine(options.get("engine", "auto")).id == "folio"
    except EngineError:
        return False


def _keep(word) -> bool:
    if not word.text.strip():
        return False
    if 0 <= word.conf < 35 and not any(ch.isalnum() for ch in word.text):
        return False
    return True


def ocr_page(path: str, pno: int, options: dict | None = None, password: str | None = None,
             progress: Callable | None = None) -> dict:
    o = {**DEFAULTS, **(options or {})}
    doc = _open(path, password)
    try:
        return _ocr_page(doc, pno, o)
    finally:
        doc.close()


def _ocr_page(doc: fitz.Document, pno: int, o: dict) -> dict:
    import cv2
    t0 = time.perf_counter()
    page = doc[pno]
    kind, visible = classify(page)
    mode = o["mode"]
    if kind == "blank" or (kind == "text" and mode != "force") or (kind == "ocr" and mode == "skip"):
        return {"pno": pno, "status": "skipped", "kind": kind}
    try:
        engine = make_engine(o["engine"], o.get("tesseract"), o.get("model", "auto"))
    except EngineError as e:
        return {"pno": pno, "status": "error", "error": str(e)}
    if engine.id == "folio":
        from folio.core.ocr import neural
        engine._langs = list(o["langs"])
        neural.use_threads(int(o.get("threads") or 0))
    dpi = choose_dpi(page, o["dpi"])
    orig_rot = page.rotation
    rotation = None

    def render() -> np.ndarray:
        pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False,
                              annots=False)
        return pp.pixmap_to_gray(pix)

    try:
        gray = render()
        if o["autorotate"] and kind != "text":
            osd = engine.detect_orientation(gray, dpi)
            if osd is None and engine.id not in ("tesseract", "folio"):
                from folio.core.ocr.engines import TesseractEngine
                helper = TesseractEngine(o.get("tesseract"))
                osd = helper.detect_orientation(gray, dpi) if helper.available() else None
            if osd and osd[0] in (90, 180, 270) and osd[1] >= 2.0:
                rotation = (orig_rot + osd[0]) % 360
                page.set_rotation(rotation)
                gray = render()
        work = gray
        if o["clean"] and engine.id != "folio":   # the neural engine is trained on raw scans
            work = pp.normalize_background(work)
            # measured: median denoise helps Tesseract on noisy scans, slightly hurts Windows OCR
            if o.get("denoise", engine.id != "windows"):
                work = pp.denoise(work)
        angle = pp.estimate_skew(work) if o["deskew"] else 0.0
        inv = None
        if angle:
            work, m = pp.rotate(work, angle)
            inv = cv2.invertAffineTransform(m)
        try:
            lines = _recognize(engine, work, list(o["langs"]), dpi)
        except EngineError as e:
            return {"pno": pno, "status": "error", "error": str(e)}

        to_unrot = fitz.Matrix(72 / dpi, 72 / dpi) * ~page.rotation_matrix
        to_pdf = to_unrot * ~page.transformation_matrix

        def img_pt(x: float, y: float) -> fitz.Point:
            if inv is not None:
                x, y = (inv[0, 0] * x + inv[0, 1] * y + inv[0, 2], inv[1, 0] * x + inv[1, 1] * y + inv[1, 2])
            return fitz.Point(x, y)

        existing = []
        if visible:
            existing = [fitz.Rect(w[:4]) for w in page.get_text("words")]

        out, confs = [], []
        for line in lines:
            words = [w for w in line.words if _keep(w)]
            if not words:
                continue
            bottoms = sorted(w.y1 for w in words)
            base = bottoms[len(bottoms) // 2]
            top = min(w.y0 for w in words)
            if base - top < 2:
                continue
            for i, w in enumerate(words):
                if existing:
                    r = fitz.Rect(img_pt(w.x0, w.y0) * to_unrot, img_pt(w.x1, w.y1) * to_unrot).normalize()
                    if any((r & e).get_area() > 0.5 * max(r.get_area(), 1e-6) for e in existing):
                        continue
                if i + 1 < len(words) and words[i + 1].x0 > w.x0:
                    text, x_end = w.text + " ", words[i + 1].x0
                else:
                    text, x_end = w.text, w.x1
                ps = img_pt(w.x0, base) * to_pdf
                pe = img_pt(x_end, base) * to_pdf
                pt = img_pt(w.x0, top) * to_pdf
                place = tl.word_placement(ps, pe, pt, len(text))
                if place is None:
                    continue
                out.append((text, *place))
                if w.conf >= 0:
                    confs.append(w.conf)
    finally:
        if rotation is not None:
            page.set_rotation(orig_rot)
    return {"pno": pno, "status": "ok", "kind": kind, "words": out, "rotation": rotation, "skew": angle,
            "dpi": dpi, "conf": round(statistics.fmean(confs), 1) if confs else None, "engine": engine.id,
            "seconds": round(time.perf_counter() - t0, 2)}


def assemble(input_path: str, output_path: str, results: list[dict], password: str | None = None,
             progress: Callable | None = None) -> dict:
    doc = fitz.open(input_path)
    if doc.needs_pass:
        doc.authenticate(password or "")
    font = None
    done = words = 0
    confs, errors, rotated = [], [], 0
    ordered = sorted(results, key=lambda r: r["pno"])
    for i, r in enumerate(ordered):
        if progress and i % 20 == 0:
            progress(i, len(ordered), "Writing text layer…")
        if r.get("status") == "error":
            errors.append(f"page {r['pno'] + 1}: {r.get('error')}")
            continue
        if r.get("status") != "ok":
            continue
        page = doc[r["pno"]]
        if r.get("rotation") is not None:
            page.set_rotation(r["rotation"])
            rotated += 1
        if r.get("kind") == "ocr":
            if not tl.remove_ocr_layer(doc, page):
                tl.strip_invisible_text(page)
        else:
            tl.remove_ocr_layer(doc, page)
        if r["words"]:
            if font is None:
                font = tl.create_font(doc)
            tl.add_text_layer(doc, page, font, r["words"])
        done += 1
        words += len(r["words"])
        if r.get("conf") is not None:
            confs.append(r["conf"])
    tmp = output_path + ".folio-tmp"
    doc.save(tmp, garbage=3, deflate=True, use_objstms=1)
    doc.close()
    from folio.core.pages import replace_file
    replace_file(tmp, output_path)
    return {"output": os.path.abspath(output_path), "pages": done, "words": words, "rotated": rotated,
            "conf": round(statistics.fmean(confs), 1) if confs else None, "errors": errors,
            "skipped": sum(1 for r in results if r.get("status") == "skipped")}


def ocr_image(png: bytes, options: dict | None = None, progress: Callable | None = None) -> str:
    """OCR a small image (e.g. a selected area) and return plain text, lines separated by newlines."""
    import cv2
    o = {**DEFAULTS, **(options or {})}
    gray = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise ValueError("Unreadable image")
    engine = make_engine(o["engine"], o.get("tesseract"), o.get("model", "auto"))
    if o["clean"] and engine.id != "folio":
        gray = pp.normalize_background(gray)
    lines = _recognize(engine, gray, list(o["langs"]), int(o.get("dpi_value", 300)))
    return "\n".join(" ".join(w.text for w in ln.words) for ln in lines if ln.words)


def recognize_image(gray: np.ndarray, dpi: int, options: dict | None = None) -> list[list[tuple]]:
    """Clean, deskew and recognise one grayscale image.

    Returns lines of (text, (x0, y0, x1, y1)) words in the pixels of the image passed in.
    """
    import cv2
    o = {**DEFAULTS, **(options or {})}
    engine = make_engine(o["engine"], o.get("tesseract"), o.get("model", "auto"))
    work = gray
    if o["clean"] and engine.id != "folio":
        work = pp.normalize_background(work)
        if o.get("denoise", engine.id != "windows"):
            work = pp.denoise(work)
    inv = None
    angle = pp.estimate_skew(work) if o["deskew"] else 0.0
    if angle:
        work, m = pp.rotate(work, angle)
        inv = cv2.invertAffineTransform(m)
    lines = _recognize(engine, work, list(o["langs"]), dpi)

    def box(w) -> tuple:
        if inv is None:
            return (w.x0, w.y0, w.x1, w.y1)
        pts = np.array([[w.x0, w.y0, 1], [w.x1, w.y0, 1], [w.x1, w.y1, 1], [w.x0, w.y1, 1]], float)
        q = pts @ inv.T
        return (float(q[:, 0].min()), float(q[:, 1].min()), float(q[:, 0].max()), float(q[:, 1].max()))
    out = []
    for ln in lines:
        words = [(w.text, box(w)) for w in ln.words if _keep(w)]
        if words:
            out.append(words)
    return out


def _init_worker(threads: int = 0) -> None:
    os.environ["OMP_THREAD_LIMIT"] = "1"
    if threads:
        os.environ["FOLIO_OCR_THREADS"] = str(threads)


def ocr_document(input_path: str, output_path: str, options: dict | None = None, pages: list[int] | None = None,
                 workers: int | None = None, password: str | None = None,
                 progress: Callable | None = None) -> dict:
    """Standalone (CLI) OCR of a whole document using a process pool."""
    from folio.util import cpu_workers, plan_ocr
    doc = fitz.open(input_path)
    n = doc.page_count
    doc.close()
    pages = list(range(n)) if pages is None else pages
    threads = 0
    if uses_folio_ai({**DEFAULTS, **(options or {})}):
        planned, threads = plan_ocr(len(pages))
        if workers:
            threads = max(1, planned * threads // workers)
        workers = workers or planned
    workers = workers or cpu_workers(reserve=1, cap=61)
    results = []
    if workers <= 1 or len(pages) == 1:
        for k, p in enumerate(pages):
            results.append(ocr_page(input_path, p, options, password))
            if progress:
                progress(k + 1, len(pages), f"Page {p + 1}")
    else:
        with ProcessPoolExecutor(max_workers=min(workers, len(pages)), initializer=_init_worker,
                                 initargs=(threads,)) as ex:
            futs = [ex.submit(ocr_page, input_path, p, options, password) for p in pages]
            for k, f in enumerate(as_completed(futs)):
                results.append(f.result())
                if progress:
                    progress(k + 1, len(pages), "Recognizing text…")
    return assemble(input_path, output_path, results, password)
