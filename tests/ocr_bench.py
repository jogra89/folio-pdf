"""Hard OCR benchmark with exact ground truth (text *and* word positions).

Documents (English, Greek with every accent form, mixed Greek/English, two columns, 8 pt text, a
table, bold/italic headings) are rendered at 300 dpi and degraded (noise, 150 dpi, heavy JPEG, blur,
shadows, skew, phone-photo perspective). Every degradation is a known geometric transform, so the
true word boxes are known in the degraded image too.

Metrics per page
  CER        edits / reference characters. Every recognised word is mapped back to the undistorted
             page and put in the reference line it sits on (so reading order, table rows read as one
             line and skew don't matter); words that sit on no line count as errors in full
  word acc.  share of reference words found with the same text at the right place (IoU >= 0.4):
             what an invisible text layer needs for search and selection to land on the right word

Usage:  python tests/ocr_bench.py tesseract windows ...     (engines: see ENGINES below)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
DPI = 300

EN_LETTER = (
    "Dear Ms. Papadopoulou,\nThank you for your order of 14 November 2026 (reference PO-55821). We confirm "
    "delivery of 120 units of model XR-7 to your warehouse in Thessaloniki by Friday, 4 December. The unit "
    "price is €48.90 excluding VAT; the total, including 24% VAT, comes to €7,276.32. Invoices are payable "
    "within 30 days by bank transfer to IBAN GR16 0110 1250 0000 0001 2300 695. For any questions, please "
    "contact support@example.com or call +30 2310 555 019.\nKind regards,\nAndrew Collins, Sales Manager")
EL_DECISION = (
    "ΑΠΟΦΑΣΗ ΔΗΜΑΡΧΟΥ\nΘέμα: Έγκριση δαπάνης για την προμήθεια ηλεκτρονικών υπολογιστών. Ο Δήμαρχος, "
    "έχοντας υπόψη τις διατάξεις του άρθρου 58 του Ν. 3852/2010, όπως ισχύει, και την αριθμ. 1542/12-03-2026 "
    "πρόταση της Διεύθυνσης Οικονομικών Υπηρεσιών, αποφασίζει: Εγκρίνει τη δαπάνη ύψους 18.450,00 € "
    "(συμπεριλαμβανομένου ΦΠΑ 24%) σε βάρος του Κ.Α. 10.7134.0001 του προϋπολογισμού οικονομικού έτους "
    "2026. Η παρούσα απόφαση να αναρτηθεί στο πρόγραμμα «Διαύγεια».\nΑθήνα, Τρίτη 17 Μαρτίου 2026")
EL_ACCENTS = (
    "Η αϋπνία και η προϋπόθεση της ευημερίας συζητήθηκαν στο συνέδριο. Οι Ευρωπαίοι ερευνητές, οι "
    "πρωτοπόροι της τεχνολογίας και οι ηθοποιοί του θεάτρου «Ολύμπια» συμφώνησαν ότι η πρόοδος απαιτεί "
    "διάλογο. Άνοιξη, Έλεγχος, Ήλιος, Ίδρυμα, Όρος, Ύψος, Ώρα. Παΐσιος, πραΰνω, Μαΐου, ρολόι, "
    "Ευριπίδης, εξάψεις, ψυχή, ζωή. Σήμερα στις 9:45 π.μ. η θερμοκρασία ήταν 23,5 °C και η υγρασία 61%. "
    "ΤΟ ΚΕΙΜΕΝΟ ΜΕ ΚΕΦΑΛΑΙΑ ΔΕΝ ΕΧΕΙ ΤΟΝΟΥΣ.")
MIXED = (
    "Το λογισμικό Folio PDF υποστηρίζει OCR για Ελληνικά και English. Επισκεφθείτε το "
    "https://www.example.gr/support ή στείλτε email στο info@example.gr. Κωδικός παραγγελίας: "
    "ORD-2026-0047, ποσό 1.250,75 €. Λειτουργικό σύστημα: Windows 11 Pro, έκδοση 24H2, με Microsoft "
    "Office 365 και Adobe Acrobat. Τηλέφωνο υποστήριξης: 210 123 4567 (Δευτέρα–Παρασκευή, 09:00–17:00).")
ARTICLE = (
    "Optical character recognition has improved dramatically over the past decade. Early systems relied on "
    "template matching and hand-crafted features, which worked well for clean, typewritten pages but failed "
    "on noisy scans, unusual fonts or complex layouts. Modern recognisers use deep neural networks trained on "
    "millions of text lines. They read whole lines at once, which lets them use context to resolve ambiguous "
    "characters such as the digit one and the lowercase letter l, or the letter O and the digit zero. "
    "Document layout analysis has advanced in parallel: today's systems detect columns, tables, headers and "
    "footnotes, and restore the natural reading order. Vision-language models now combine both steps, "
    "producing structured text directly from the page image. Their accuracy on standard benchmarks exceeds "
    "ninety-five percent, although they can occasionally produce fluent text that is not actually on the "
    "page. For archives and legal documents, faithful transcription matters more than fluency, so careful "
    "systems check the output of one engine against another before trusting it.")
SMALL = (
    "1. Ο Πελάτης δηλώνει ότι έλαβε γνώση των όρων χρήσης. 2. The Supplier shall not be liable for "
    "indirect or consequential damages, including loss of profit, data or goodwill. 3. Η παρούσα σύμβαση "
    "διέπεται από το ελληνικό δίκαιο· αρμόδια είναι τα δικαστήρια της Αθήνας. 4. Any notice must be given "
    "in writing to the addresses stated above, at least fourteen (14) days in advance. 5. Τυχόν "
    "τροποποιήσεις ισχύουν μόνο εφόσον γίνουν εγγράφως και υπογραφούν από αμφότερα τα μέρη.")
TABLE = [
    ["Κωδικός", "Περιγραφή", "Ποσ.", "Τιμή", "Σύνολο"],
    ["A-1001", "Χαρτί εκτύπωσης A4", "10", "4,50", "45,00"],
    ["B-2040", "Toner HP 26X", "2", "89,90", "179,80"],
    ["C-0315", "Στυλό μπλε (κουτί)", "5", "3,20", "16,00"],
    ["D-7788", "USB stick 64GB", "3", "12,99", "38,97"],
    ["", "", "", "ΦΠΑ 24%", "67,15"],
    ["", "", "", "ΣΥΝΟΛΟ", "346,92"],
]


def _font(name: str) -> dict:
    p = FONTS / name
    return {"fontname": "F" + re.sub(r"\W", "", p.stem), "fontfile": str(p)} if p.exists() else {"fontname": "helv"}


def build_sources() -> fitz.Document:
    doc = fitz.open()

    def page():
        return doc.new_page(width=595, height=842)

    p = page()  # 1 English letter, Calibri 11
    p.insert_textbox(fitz.Rect(70, 80, 525, 760), EN_LETTER, fontsize=11, lineheight=1.4, **_font("calibri.ttf"))
    p = page()  # 2 Greek decision, Times 12, bold title
    p.insert_text((70, 90), "ΑΠΟΦΑΣΗ ΔΗΜΑΡΧΟΥ", fontsize=16, **_font("timesbd.ttf"))
    p.insert_textbox(fitz.Rect(70, 110, 525, 760), EL_DECISION.split("\n", 1)[1], fontsize=12, lineheight=1.4,
                     **_font("times.ttf"))
    p = page()  # 3 Greek accents, Arial 12 + Georgia italic line
    p.insert_textbox(fitz.Rect(70, 80, 525, 600), EL_ACCENTS, fontsize=12, lineheight=1.4, **_font("arial.ttf"))
    p.insert_textbox(fitz.Rect(70, 610, 525, 760), "Σημείωση: Το παρόν κείμενο είναι ενδεικτικό και "
                     "δεν δεσμεύει τον εκδότη.", fontsize=12, lineheight=1.4, **_font("georgiai.ttf"))
    p = page()  # 4 mixed Greek/English, Segoe UI 11
    p.insert_textbox(fitz.Rect(70, 80, 525, 760), MIXED, fontsize=11, lineheight=1.45, **_font("segoeui.ttf"))
    p = page()  # 5 two columns, Times 10
    words = ARTICLE.split()
    half = len(words) // 2
    p.insert_text((50, 70), "Reading machines: a short history", fontsize=18, **_font("timesbd.ttf"))
    p.insert_textbox(fitz.Rect(50, 95, 290, 800), " ".join(words[:half]), fontsize=10, lineheight=1.35,
                     **_font("times.ttf"))
    p.insert_textbox(fitz.Rect(305, 95, 545, 800), " ".join(words[half:]), fontsize=10, lineheight=1.35,
                     **_font("times.ttf"))
    p = page()  # 6 small print 8 pt, Arial
    p.insert_textbox(fitz.Rect(60, 70, 535, 780), SMALL, fontsize=8, lineheight=1.3, **_font("arial.ttf"))
    p = page()  # 7 table with grid, Tahoma 10 + monospace total line
    x = [60, 140, 330, 380, 450, 535]
    y0 = 90
    for r, row in enumerate(TABLE):
        y = y0 + r * 26
        for c, cell in enumerate(row):
            if cell:
                p.insert_text((x[c] + 5, y + 17), cell, fontsize=10,
                              **_font("tahomabd.ttf" if r == 0 or cell.startswith("ΣΥΝ") else "tahoma.ttf"))
        p.draw_line((x[0], y), (x[-1], y), width=0.6)
    p.draw_line((x[0], y0 + len(TABLE) * 26), (x[-1], y0 + len(TABLE) * 26), width=0.6)
    for xx in x:
        p.draw_line((xx, y0), (xx, y0 + len(TABLE) * 26), width=0.6)
    p.insert_text((60, 330), "Αρ. τιμολογίου: 2026/00873   Ημερομηνία: 01/12/2026", fontsize=10, **_font("cour.ttf"))
    return doc


@dataclass
class Item:
    name: str
    doc_no: int
    cond: str
    image: np.ndarray            # degraded grayscale image
    dpi: int
    lines: list                  # [(text, (x0, y0, x1, y1))] in image pixels
    words: list                  # [(text, (x0, y0, x1, y1))]
    inv: np.ndarray              # degraded pixels -> original pixels (300 dpi)
    flat_lines: list             # reference lines in original pixels


def _truth(page: fitz.Page) -> tuple[list, list]:
    words = page.get_text("words", sort=True)
    lines: dict = {}
    for x0, y0, x1, y1, w, b, ln, _wn in words:
        lines.setdefault((b, ln), []).append((w, (x0, y0, x1, y1)))
    out_lines = []
    for ws in lines.values():
        xs0 = min(b[0] for _w, b in ws)
        ys0 = min(b[1] for _w, b in ws)
        xs1 = max(b[2] for _w, b in ws)
        ys1 = max(b[3] for _w, b in ws)
        out_lines.append((" ".join(w for w, _b in ws), (xs0, ys0, xs1, ys1)))
    return out_lines, [(w[4], tuple(w[:4])) for w in words]


def _render(page: fitz.Page) -> np.ndarray:
    pix = page.get_pixmap(matrix=fitz.Matrix(DPI / 72, DPI / 72), colorspace=fitz.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width].copy()


def degrade(img: np.ndarray, cond: str, seed: int = 7) -> tuple[np.ndarray, np.ndarray, int]:
    """Degraded image, 3x3 matrix mapping original pixels -> degraded pixels, effective dpi."""
    import cv2
    rng = np.random.default_rng(seed)
    h, w = img.shape
    M = np.eye(3)
    dpi = DPI
    out = img.astype(np.float32)
    if cond == "noisy":
        out += rng.normal(0, 30, out.shape)
        s = rng.random(out.shape)
        out[s < 0.005] = 0
        out[s > 0.995] = 255
    elif cond == "lowres":
        out = cv2.resize(img, (w // 2, h // 2), interpolation=cv2.INTER_AREA).astype(np.float32)
        out = cv2.GaussianBlur(out, (3, 3), 0.7)
        M = np.diag([0.5, 0.5, 1.0])
        dpi = DPI // 2
    elif cond == "jpeg":
        small = cv2.resize(img, (int(w * 0.6), int(h * 0.6)), interpolation=cv2.INTER_AREA)
        ok, enc = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 18])
        out = cv2.imdecode(enc, cv2.IMREAD_GRAYSCALE).astype(np.float32)
        M = np.diag([0.6, 0.6, 1.0])
        dpi = int(DPI * 0.6)
    elif cond == "blur":
        out = cv2.GaussianBlur(out, (0, 0), 1.6)
    elif cond == "shaded":
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        light = 0.38 + 0.62 * (xx / w * 0.65 + yy / h * 0.35)
        out = out * light * 0.9 + 22
    elif cond == "skewed":
        R = cv2.getRotationMatrix2D((w / 2, h / 2), 2.2, 1.0)
        out = cv2.warpAffine(img, R, (w, h), borderValue=255).astype(np.float32)
        M = np.vstack([R, [0, 0, 1]])
    elif cond == "photo":
        src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        dst = np.float32([[w * 0.04, h * 0.03], [w * 0.95, h * 0.0], [w * 0.99, h * 0.97], [w * 0.0, h * 0.99]])
        H = cv2.getPerspectiveTransform(src, dst)
        out = cv2.warpPerspective(img, H, (w, h), borderValue=200).astype(np.float32)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        vign = 1.0 - 0.35 * (((xx - w * 0.6) / w) ** 2 + ((yy - h * 0.4) / h) ** 2) * 2.2
        out = cv2.GaussianBlur(out * vign * 0.92 + 12, (0, 0), 0.9) + rng.normal(0, 7, out.shape)
        M = H
    return np.clip(out, 0, 255).astype(np.uint8), M, dpi


def _map_box(box, M) -> tuple:
    x0, y0, x1, y1 = (v * DPI / 72 for v in box)
    pts = np.array([[x0, y0, 1], [x1, y0, 1], [x1, y1, 1], [x0, y1, 1]], float).T
    q = M @ pts
    q = q[:2] / q[2]
    return (float(q[0].min()), float(q[1].min()), float(q[0].max()), float(q[1].max()))


CONDITIONS = ["clean", "noisy", "lowres", "jpeg", "blur", "shaded", "skewed", "photo"]
DOC_NAMES = ["en_letter", "el_decision", "el_accents", "mixed", "two_columns", "small_8pt", "table"]


def build(conditions=None, docs=None) -> list[Item]:
    src = build_sources()
    items = []
    for i in range(src.page_count):
        if docs and DOC_NAMES[i] not in docs:
            continue
        page = src[i]
        lines, words = _truth(page)
        base = _render(page)
        for cond in conditions or CONDITIONS:
            img, M, dpi = degrade(base, cond, seed=i * 13 + len(cond))
            items.append(Item(f"{DOC_NAMES[i]}/{cond}", i, cond, img, dpi,
                              [(t, _map_box(b, M)) for t, b in lines], [(t, _map_box(b, M)) for t, b in words],
                              np.linalg.inv(M), [(t, _map_box(b, np.eye(3))) for t, b in lines]))
    return items


# ------------------------------------------------------------------ scoring
def norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s).replace("\u00a0", " ")
    return re.sub(r"\s+", " ", s).strip()


try:
    from rapidfuzz.distance import Levenshtein as _Lev

    def lev(a: str, b: str) -> int:
        return _Lev.distance(a, b)
except ImportError:  # pragma: no cover
    def lev(a: str, b: str) -> int:
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            cur = [i]
            for j, cb in enumerate(b, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            prev = cur
        return prev[-1]


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def score(item: Item, hyp_lines: list) -> dict:
    """hyp_lines: [[(word, (x0, y0, x1, y1)), ...], ...] in image pixels."""
    ref = [(norm(t), b) for t, b in item.flat_lines if norm(t)]
    got: dict[int, list] = {}
    hw = []
    edits = 0
    for ln in hyp_lines:
        for w, b in ln:
            w = norm(w)
            if not w:
                continue
            hw.append((w, b))
            q = item.inv @ np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2, 1.0])
            cx, cy = q[0] / q[2], q[1] / q[2]
            best, bd = None, 1e9
            for k, (_t, rb) in enumerate(ref):
                h = rb[3] - rb[1]
                if rb[0] - h <= cx <= rb[2] + h and rb[1] - 0.25 * h <= cy <= rb[3] + 0.25 * h:
                    d = abs(cy - (rb[1] + rb[3]) / 2) / h + max(0, rb[0] - cx, cx - rb[2]) / h
                    if d < bd:
                        best, bd = k, d
            if best is None:
                edits += len(w)
            else:
                got.setdefault(best, []).append((cx, w))
    total = 0
    for k, (t, _b) in enumerate(ref):
        total += len(t)
        # spaces are ignored here: engines split "18.450,00 €" differently; word_acc checks words
        edits += lev(t.replace(" ", ""), "".join(x for _c, x in sorted(got.get(k, []))).replace(" ", ""))
    found = 0
    for t, b in item.words:
        t = norm(t)
        if any(w == t and _iou(b, hb) >= 0.4 for w, hb in hw if abs(hb[1] - b[1]) < (b[3] - b[1]) * 2):
            found += 1
    return {"cer": edits / max(1, total), "word_acc": found / max(1, len(item.words)), "chars": total}


# ------------------------------------------------------------------ engines
LANGS = ["ell", "eng"]


def engine_folio(engine_id: str, **opts):
    from folio.core.ocr.engines import make_engine

    eng = make_engine(engine_id, **opts)

    def run(img: np.ndarray, dpi: int):
        lines = eng.recognize(img, LANGS, dpi)
        return [[(w.text, (w.x0, w.y0, w.x1, w.y1)) for w in ln.words] for ln in lines]
    return run


def engine_pipeline(engine_id: str, **opts):
    """The full Folio pipeline for one image (clean-up, deskew, engine, script fixes)."""
    from folio.core.ocr import pipeline

    def run(img: np.ndarray, dpi: int):
        return pipeline.recognize_image(img, dpi, {"engine": engine_id, "langs": LANGS, **opts})
    return run


def engine_neural():
    import cv2
    from folio.core.ocr import neural

    def run(img: np.ndarray, dpi: int):
        res = neural.read_lines(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR), LANGS)
        return [[(t, (q[:, 0].min(), q[:, 1].min(), q[:, 0].max(), q[:, 1].max())) for t, _c, q in ln] for ln in res]
    return run


ENGINES = {
    "neural": engine_neural,
    "tesseract": lambda: engine_pipeline("tesseract"),
    "mupdf": lambda: engine_pipeline("mupdf"),
    "windows": lambda: engine_pipeline("windows"),
}


def main(argv: list[str]) -> int:
    names = [a for a in argv if not a.startswith("--")] or ["tesseract"]
    conds = next((a.split("=", 1)[1].split(",") for a in argv if a.startswith("--cond=")), None)
    docs = next((a.split("=", 1)[1].split(",") for a in argv if a.startswith("--docs=")), None)
    items = build(conds, docs)
    out = Path(__file__).parent / "_out" / "ocr_bench"
    out.mkdir(parents=True, exist_ok=True)
    report = {}
    for name in names:
        run = ENGINES[name]()
        rows = {}
        t0 = time.perf_counter()
        for it in items:
            t = time.perf_counter()
            try:
                res = score(it, run(it.image, it.dpi))
            except Exception as e:  # keep going: one failure is a data point too
                res = {"cer": 1.0, "word_acc": 0.0, "chars": 1, "error": f"{type(e).__name__}: {e}"}
            res["sec"] = round(time.perf_counter() - t, 2)
            rows[it.name] = res
            print(f"{name:10s} {it.name:26s} CER {res['cer'] * 100:6.2f}%  words {res['word_acc'] * 100:5.1f}%"
                  f"  {res['sec']:5.1f}s {res.get('error', '')}", flush=True)
        n = len(rows)
        report[name] = {"rows": rows, "cer": sum(r["cer"] for r in rows.values()) / n,
                        "word_acc": sum(r["word_acc"] for r in rows.values()) / n,
                        "sec_per_page": (time.perf_counter() - t0) / n}
    print("\nengine      mean CER   word acc.   s/page")
    for name, r in report.items():
        print(f"{name:10s} {r['cer'] * 100:8.2f}%  {r['word_acc'] * 100:8.1f}%  {r['sec_per_page']:7.2f}")
    print("\nper condition (mean CER %):")
    conds_all = sorted({it.cond for it in items}, key=CONDITIONS.index)
    print("engine    " + "".join(f"{c:>9s}" for c in conds_all))
    for name, r in report.items():
        cells = []
        for c in conds_all:
            vals = [v["cer"] for k, v in r["rows"].items() if k.endswith("/" + c)]
            cells.append(f"{100 * sum(vals) / len(vals):9.2f}")
        print(f"{name:10s}" + "".join(cells))
    (out / f"report_{'_'.join(names)}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False),
                                                        encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
