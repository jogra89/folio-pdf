"""Folio's own neural OCR ("Folio AI"): several recognisers check each other, word by word.

1. A text detector (PP-OCRv6) finds every line, also on skewed, dark, blurred or low-resolution scans.
2. The main reader (Greek OCR v0.11, trained on real scans) reads whole lines of modern and polytonic
   Greek, English and mixed text, so the words around it tell a Greek Α from a Latin A.
3. A second reader (PP-OCRv6: Latin alphabets, digits, symbols) checks the words where it can help:
   Latin words, e-mail and web addresses, symbols the main reader does not know (@ # _ ...), unsure words.

The models are part of the Windows installer. They run on the CPU and nothing leaves the PC.
"""
from __future__ import annotations

import json
import math
import os
import sys
import threading
import unicodedata
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from folio.util import app_data_dir, real_cores

DET = "PP-OCRv6_det_medium.onnx"
REC_GREEK = "greek-ocr-v0.11-x2.onnx"      # made by packaging/convert_greek_ocr.py
REC_MULTI = "PP-OCRv6_rec_medium.onnx"
BASE_URL = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/"
URLS = {DET: BASE_URL + "PP-OCRv6/det/" + DET,
        REC_MULTI: BASE_URL + "PP-OCRv6/rec/" + REC_MULTI}
GREEK_LANGS = {"ell", "grc"}


def model_dirs() -> list[Path]:
    dirs = []
    if getattr(sys, "_MEIPASS", None):
        dirs.append(Path(sys._MEIPASS) / "ocr_models")
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).parent / "ocr_models")
    else:                          # running from source: the models collected for the installer
        dirs.append(Path(__file__).resolve().parents[3] / "packaging" / "build" / "ocr_models")
    if os.environ.get("FOLIO_OCR_MODELS"):
        dirs.append(Path(os.environ["FOLIO_OCR_MODELS"]))
    dirs.append(app_data_dir() / "ocr_models")
    return dirs


def model_path(name: str) -> Path | None:
    for d in model_dirs():
        if (d / name).is_file():
            return d / name
    return None


# Latin-alphabet languages PP-OCRv6 covers (Tesseract codes), plus Greek and the CJK scripts it was trained on
LANGS = ["eng", "ell", "deu", "fra", "spa", "ita", "por", "nld", "dan", "swe", "nor", "fin", "isl", "est", "lav", "lit",
         "pol", "ces", "slk", "slv", "hrv", "bos", "hun", "ron", "tur", "sqi", "cat", "eus", "glg", "gle", "cym", "mlt",
         "afr", "ind", "msa", "swa", "tgl", "lat", "oci", "aze", "uzb", "vie", "chi_sim", "chi_tra", "jpn"]


def supports(langs) -> bool:
    return bool(langs) and all(x in LANGS for x in langs)


def download(progress=None) -> dict:
    """Developers only: fetch the PP-OCRv6 models into Folio's data folder. The Windows installer contains all
    models; the Greek one is made by packaging/convert_greek_ocr.py."""
    import urllib.request
    dest = app_data_dir() / "ocr_models"
    dest.mkdir(parents=True, exist_ok=True)
    todo = [n for n in URLS if model_path(n) is None]
    for i, name in enumerate(todo):
        part = dest / (name + ".part")
        with urllib.request.urlopen(urllib.request.Request(URLS[name], headers={"User-Agent": "Folio-PDF"}),
                                    timeout=60) as r, open(part, "wb") as f:
            total, got = int(r.headers.get("Content-Length") or 0), 0
            while chunk := r.read(256 * 1024):
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(i * 100 + (int(100 * got / total) if total else 0), len(todo) * 100,
                             f"Downloading OCR models ({got // 1048576} MB)")
        if total and got != total:
            raise OSError(f"Download of {name} was cut off")
        os.replace(part, dest / name)
    return {"downloaded": todo, "dir": str(dest)}


def installed() -> bool:
    return all(model_path(n) for n in (DET, REC_GREEK, REC_MULTI))


# ---------------------------------------------------------------- sessions
_sessions: dict[str, object] = {}
_lock = threading.Lock()
_wanted_threads = 0


def use_threads(n: int) -> None:
    """Threads for the next pages (a short document gets more per page than a long one)."""
    global _wanted_threads
    if n and n != _wanted_threads:
        with _lock:
            if _sessions and n != _threads():
                _sessions.clear()
            _wanted_threads = n


def _threads() -> int:
    if _wanted_threads:
        return _wanted_threads
    try:
        n = int(os.environ.get("FOLIO_OCR_THREADS", "0"))
    except ValueError:
        n = 0
    if n > 0:
        return n
    return 2 if os.environ.get("OMP_THREAD_LIMIT") == "1" else max(1, min(8, real_cores()))


def session(name: str):
    with _lock:
        s = _sessions.get(name)
        if s is None:
            import onnxruntime as ort
            path = model_path(name)
            if path is None:
                raise FileNotFoundError(f"OCR model {name} is not installed")
            o = ort.SessionOptions()
            o.intra_op_num_threads = _threads()
            o.log_severity_level = 3
            o.enable_cpu_mem_arena = name != DET    # one big page image: an arena would keep 2-4 GB for it
            s = ort.InferenceSession(str(path), o, providers=["CPUExecutionProvider"])
            _sessions[name] = s
        return s


def _infer(s, inputs: dict) -> np.ndarray:
    """Run a reader and give its working memory back afterwards (as fast as keeping it, a third of the memory)."""
    import onnxruntime as ort
    ro = ort.RunOptions()
    ro.add_run_config_entry("memory.enable_memory_arena_shrinkage", "cpu:0")
    return s.run(None, inputs, ro)[0]


# --------------------------------------------------------------- detection
@dataclass
class Box:
    quad: np.ndarray   # 4 points (tl, tr, br, bl) in image pixels
    score: float


NORMAL, LARGE, TINY = 1600, 2560, 13.0
_found: tuple | None = None          # (key, boxes) of the last page: orientation and reading look at the same image


def detect(bgr: np.ndarray, max_side: int | None = None) -> list[Box]:
    """Text lines of a page, top to bottom. 1600 pixels is the most accurate size for normal pages (and
    three times faster than 2560); only pages full of tiny print or very large sheets are searched again at 2560."""
    global _found
    key = (bgr.shape, zlib.crc32(np.ascontiguousarray(bgr)), max_side)
    if _found is not None and _found[0] == key:
        return list(_found[1])
    boxes, k = _find_lines(bgr, max_side or NORMAL)
    if max_side is None and boxes and max(bgr.shape[:2]) > 1.15 * NORMAL:
        heights = [min(np.linalg.norm(b.quad[0] - b.quad[3]), np.linalg.norm(b.quad[0] - b.quad[1])) for b in boxes]
        if float(np.median(heights)) * k < TINY:
            boxes, _k = _find_lines(bgr, LARGE)
    _found = (key, boxes)
    return list(boxes)


def _find_lines(bgr: np.ndarray, max_side: int, min_side: int = 960) -> tuple[list[Box], float]:
    import cv2
    h, w = bgr.shape[:2]
    k = 1.0
    if max(h, w) > max_side:
        k = max_side / max(h, w)
    elif min(h, w) < min_side:
        k = min(min_side / min(h, w), max_side / max(h, w))
    nh, nw = max(32, round(h * k / 32) * 32), max(32, round(w * k / 32) * 32)
    img = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    x = ((img.astype(np.float32) / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None]
    s = session(DET)
    prob = s.run(None, {s.get_inputs()[0].name: x})[0][0, 0]
    mask = (prob > 0.3).astype(np.uint8)
    mask = cv2.dilate(mask, np.ones((2, 2), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    sx, sy = w / nw, h / nh
    boxes = []
    for c in contours[:4000]:
        (cx, cy), (bw, bh), ang = cv2.minAreaRect(c)
        if min(bw, bh) < 3:
            continue
        x0, y0, cw, ch = cv2.boundingRect(c)
        m = np.zeros((ch, cw), np.uint8)
        cv2.drawContours(m, [c - np.array([[x0, y0]])], -1, 1, -1)
        score = float(prob[y0:y0 + ch, x0:x0 + cw][m > 0].mean()) if m.any() else 0.0
        if score < 0.5:
            continue
        d = bw * bh * 1.6 / (2 * (bw + bh))  # DB "unclip": grow the shrunken text kernel back
        pts = cv2.boxPoints(((cx, cy), (bw + 2 * d, bh + 2 * d), ang))
        pts[:, 0] = np.clip(pts[:, 0] * sx, 0, w - 1)
        pts[:, 1] = np.clip(pts[:, 1] * sy, 0, h - 1)
        boxes.append(Box(_order(pts), score))
    boxes.sort(key=lambda b: (float(b.quad[:, 1].mean()), float(b.quad[:, 0].min())))
    return boxes, k


def _order(pts: np.ndarray) -> np.ndarray:
    """tl, tr, br, bl"""
    idx = np.argsort(pts[:, 0])
    left, right = pts[idx[:2]], pts[idx[2:]]
    left = left[np.argsort(left[:, 1])]
    right = right[np.argsort(right[:, 1])]
    return np.array([left[0], right[0], right[1], left[1]], np.float32)


def crop(bgr: np.ndarray, quad: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Straightened line image and the 3x3 matrix mapping its pixels back to the page image."""
    import cv2
    w = max(2, int(round(max(np.linalg.norm(quad[0] - quad[1]), np.linalg.norm(quad[3] - quad[2])))))
    h = max(2, int(round(max(np.linalg.norm(quad[0] - quad[3]), np.linalg.norm(quad[1] - quad[2])))))
    dst = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32)
    m = cv2.getPerspectiveTransform(quad, dst)
    img = cv2.warpPerspective(bgr, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    inv = cv2.getPerspectiveTransform(dst, quad)
    return img, inv


# ------------------------------------------------------------- recognition
@dataclass
class Char:
    c: str
    p: float
    x0: float   # in line-image pixels
    x1: float


class Recognizer:
    def __init__(self, name: str):
        self.name = name
        self.s = session(name)
        chars = self.s.get_modelmeta().custom_metadata_map["character"].split("\n")
        n = self.s.get_outputs()[0].shape[-1]
        self.chars = ["", *chars]
        if isinstance(n, int):
            if n == len(self.chars) + 1:
                self.chars.append(" ")
        self._input = self.s.get_inputs()[0].name

    def __call__(self, images: list[np.ndarray], batch: int = 8) -> list[list[Char]]:
        import cv2
        order = sorted(range(len(images)), key=lambda i: images[i].shape[1] / images[i].shape[0])
        out: list[list[Char]] = [[] for _ in images]
        for a in range(0, len(order), batch):
            idx = order[a:a + batch]
            widths = [max(16, int(math.ceil(48 * images[i].shape[1] / images[i].shape[0]))) for i in idx]
            tw = max(320, int(math.ceil(max(widths) / 8) * 8))
            x = np.zeros((len(idx), 3, 48, tw), np.float32)
            for k, i in enumerate(idx):
                im = images[i]
                r = cv2.resize(im, (widths[k], 48), interpolation=cv2.INTER_AREA if im.shape[0] > 48 else cv2.INTER_CUBIC)
                x[k, :, :, :widths[k]] = ((r.astype(np.float32) / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)
            y = _infer(self.s, {self._input: x})
            for k, i in enumerate(idx):
                out[i] = self._decode(y[k], tw, widths[k], images[i].shape[1])
        return out

    def _decode(self, y: np.ndarray, tw: int, rw: int, w: int) -> list[Char]:
        ids, ps = y.argmax(1), y.max(1)
        t = len(ids)
        step = tw / t * (w / rw)            # line-image pixels per time step
        chars: list[Char] = []
        prev = 0
        for i in range(t):
            c = int(ids[i])
            if c != 0 and c != prev:
                chars.append(Char(self.chars[c] if c < len(self.chars) else "", float(ps[i]), i * step, (i + 1) * step))
            elif c != 0 and chars:
                chars[-1].x1 = (i + 1) * step
                chars[-1].p = max(chars[-1].p, float(ps[i]))
            prev = c
        return chars


class GreekReader:
    """Greek OCR v0.11 (fffoivos/greek-ocr, Apache-2.0): reads one whole line, modern or polytonic Greek,
    Latin letters or both. It writes accents as separate marks, which are joined to their letter here."""
    HEIGHT, MAX_WIDTH, HALO = 48, 2560, 128

    def __init__(self):
        self.s = session(REC_GREEK)
        self.chars = ["", *json.loads(self.s.get_modelmeta().custom_metadata_map["character"])]

    def _strip(self, im: np.ndarray) -> np.ndarray:
        """Line image -> gray 48-pixel strip, 0..1, dark text on a light background."""
        import cv2
        from PIL import Image
        g = im if im.ndim == 2 else cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        w = min(self.MAX_WIDTH, max(8, round(g.shape[1] * self.HEIGHT / g.shape[0])))
        a = np.asarray(Image.fromarray(g).resize((w, self.HEIGHT), Image.LANCZOS), np.float32) / 255.0
        return 1.0 - a if float(np.median(a)) < (float(a.min()) + float(a.max())) / 2 else a

    def __call__(self, images: list[np.ndarray], batch: int = 6) -> list[list[Char]]:
        strips = [self._strip(im) for im in images]
        order = sorted(range(len(strips)), key=lambda i: strips[i].shape[1])
        out: list[list[Char]] = [[] for _ in images]
        a = 0
        while a < len(order):
            first = strips[order[a]].shape[1]        # lines of about the same length together: little padding
            z = a + 1
            while z < len(order) and z - a < batch and strips[order[z]].shape[1] <= 1.12 * first + 32:
                z += 1
            idx, a = order[a:z], z
            width = math.ceil((max(64, strips[idx[-1]].shape[1]) + self.HALO) / 4) * 4
            x = np.empty((len(idx), 1, self.HEIGHT, width), np.float32)
            n = np.empty(len(idx), np.int64)
            for k, i in enumerate(idx):
                st = strips[i]
                x[k] = np.median(st[:, -2:])         # the line's own background to the right of the text
                x[k, 0, :, :st.shape[1]] = st
                n[k] = math.ceil(max(64, st.shape[1]) / 4)
            y = _infer(self.s, {"x": (x - 0.5) / 0.5, "frames": n})
            for k, i in enumerate(idx):
                out[i] = self._decode(y[k, :n[k]], 4 * images[i].shape[1] / strips[i].shape[1])
        return out

    def _decode(self, y: np.ndarray, step: float) -> list[Char]:
        ids, ps = y.argmax(1), y.max(1)
        chars: list[Char] = []
        prev = 0
        for t, c in enumerate(ids):
            if c and c != prev:
                ch, p = self.chars[c], float(ps[t])
                if unicodedata.combining(ch):
                    if chars and chars[-1].c.strip():
                        o = chars[-1]
                        o.c, o.p, o.x1 = unicodedata.normalize("NFC", o.c + ch), min(o.p, p), (t + 1) * step
                else:
                    chars.append(Char(ch, p, t * step, (t + 1) * step))
            elif c and chars:
                chars[-1].x1 = (t + 1) * step
            prev = c
        return chars


def split_long(img: np.ndarray, max_ratio: float = 18.0) -> list[tuple[int, int, bool]]:
    """Cut very long lines at wide gaps: recognisers are most accurate on medium-length pieces."""
    import cv2
    h, w = img.shape[:2]
    if w <= max_ratio * h:
        return [(0, w, False)]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    lo, hi = np.percentile(g, 2), np.percentile(g, 90)
    ink = (g < (lo + hi) / 2).sum(0)
    parts, a, hard = [], 0, False
    while w - a > max_ratio * h:
        s0, s1 = int(a + max_ratio * h * 0.55), int(a + max_ratio * h * 0.98)
        seg = ink[s0:s1]
        empty = seg <= max(1, 0.02 * h)
        best, best_len, run = None, 0, 0
        for i, e in enumerate([*empty, False]):
            if e:
                run += 1
            else:
                if run > best_len:
                    best, best_len = s0 + i - run // 2, run
                run = 0
        parts.append((a, 0, hard))
        hard = best is None or best_len < 0.2 * h     # no clear space here: this cut may split a word
        if best is None:
            best = s0 + int(np.argmin(np.convolve(seg, np.ones(5) / 5, mode="same")))
        parts[-1] = (a, best, parts[-1][2])
        a = best
    parts.append((a, w, hard))
    return parts


# -------------------------------------------------------- alphabets & words
GREEK_TO_LATIN = dict(zip("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧαονικρτυχγηωςίόύ", "ABEZHIKMNOPTYXaovikptuxynwsiou"))
LATIN_LOOKALIKE = set("ABEZHIKMNOPTYXaovikptuxynws")      # Latin letters a Greek word may be misread as
GREEK_LOOKALIKE = set("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧαονικρτυχγηως")    # Greek letters a Latin word may be misread as
_LATIN_TO_GREEK = {"A": "Α", "B": "Β", "E": "Ε", "Z": "Ζ", "H": "Η", "I": "Ι", "K": "Κ", "M": "Μ", "N": "Ν",
                   "O": "Ο", "P": "Ρ", "T": "Τ", "Y": "Υ", "X": "Χ", "a": "α", "o": "ο", "v": "ν", "i": "ι",
                   "k": "κ", "p": "ρ", "t": "τ", "u": "υ", "x": "χ", "n": "η", "w": "ω", "y": "γ", "s": "ς"}


# short, very common Greek words made only of letters that also look Latin
GREEK_WORDS = set("""ο η το οι τα του της των τον την τη τους τις και κι να ναι αν ως από στο στα στη στην στον
στις στους σε με για που πως μη μην δεν θα ή είναι έχει ήταν αυτό αυτή αυτός αυτά τι ποιο όπως όταν ότι αλλά
κατά μετά χωρίς προς παρά επί υπό υπέρ ένα ένας μια μία άρα ήτοι νόμος άρθρο τυχόν ανά""".split())


def is_greek(c: str) -> bool:
    return "Ͱ" <= c <= "Ͽ" or "ἀ" <= c <= "῿"


def is_latin(c: str) -> bool:
    return c.isalpha() and unicodedata.name(c, "").startswith("LATIN")


def script_evidence(text: str) -> tuple[int, int]:
    """(letters that can only be Greek, letters that can only be Latin)"""
    g = sum(1 for c in text if is_greek(c) and c.isalpha() and c not in GREEK_LOOKALIKE)
    la = sum(1 for c in text if is_latin(c) and c not in LATIN_LOOKALIKE)
    return g, la


@dataclass
class Piece:
    text: str
    p: float
    x0: float
    x1: float


def to_words(chars: list[Char], h: float) -> list[Piece]:
    words: list[Piece] = []
    cur: list[Char] = []

    def flush() -> None:
        if cur:
            words.append(Piece("".join(c.c for c in cur), float(np.mean([c.p for c in cur])), cur[0].x0, cur[-1].x1))
            cur.clear()
    for c in chars:
        if not c.c.strip():
            flush()
            continue
        if cur and c.x0 - cur[-1].x1 > 1.6 * h:  # a gap this wide is always a word break
            flush()
        cur.append(c)
    flush()
    return words


# The main reader also knows Cyrillic; in Greek and Latin text those letters are really Latin look-alikes
_CYRILLIC = dict(zip("АВСЕНІЈКМОРЅТХУасеіјорѕхуү", "ABCEHIJKMOPSTXYaceijopsxyy"))
# signs only the second reader knows
_SECOND_ONLY = set("@#_<>\\{}~^©®™±÷½¼¾³µ№")
SURE = 0.85          # above this the main reader's Greek words need no second look
_USUAL = set(".,;:!?·'\"’‘“”«»()[]/–—…%€")      # any other sign may be one the main reader does not know (# read as +)


def needs_check(words: list[Piece]) -> bool:
    """Can the second reader help on this line? Clear Greek text is left to the main reader."""
    def clear(w: Piece) -> bool:
        if "-" in w.text and any(c.isdigit() for c in w.text):      # a code: C-0315 or 0-0315?
            return False
        return w.p >= SURE and all(is_greek(c) or c.isdigit() or c in _USUAL or c == "-" for c in w.text)
    return not words or not all(map(clear, words))


def combine(main: list[Piece], second: list[Piece], h: float, plain_latin: bool = True) -> list[Piece]:
    """Word-by-word choice between the main (Greek) reader and the second (Latin) reader of one line.

    plain_latin: the chosen Latin languages have no accents (English), so an accented Latin letter
    in a word is really a Greek one.
    """
    main = [Piece("".join(_CYRILLIC.get(c, c) for c in w.text), w.p, w.x0, w.x1) for w in main]
    if not main:
        return [w for w in second if w.p > 0.9 and script_evidence(w.text)[0] == 0]
    pad = 0.22 * h   # readers place the same letter up to a few pixels apart
    items = sorted([(0, w) for w in main] + [(1, w) for w in second], key=lambda t: t[1].x0 + t[1].x1)
    groups: list[tuple[list[Piece], list[Piece]]] = []
    for kind, w in items:
        hit = next((g for g in groups[-4:] if any(_same_place(w, o, pad) for o in g[1 - kind])), None)
        if hit is None:
            hit = ([], [])
            groups.append(hit)
        hit[kind].append(w)
    out: list[Piece] = []
    for m, o in groups:
        if m and o:
            out.extend(o if _prefer_second(m, o, plain_latin) else m)
        elif m:
            out.extend(w for w in m if w.p > 0.3)
        else:        # seen by the second reader only: keep it unless it is an unsure speck
            out.extend(w for w in o if w.p > 0.9 and len(w.text) > 1 and (w.text.isascii() or not plain_latin))
    out.sort(key=lambda w: w.x0)
    return out


def _prefer_second(main: list[Piece], second: list[Piece], plain_latin: bool) -> bool:
    mt, st = "".join(w.text for w in main), "".join(w.text for w in second)
    if mt == st or any(is_greek(c) and c.isalpha() for c in mt):
        return False
    pm, ps = _mean(main), _mean(second)
    if ps > 0.6 and any(c in _SECOND_ONLY for c in st):
        return True
    if any(is_greek(c) and c.isalpha() for c in st):
        return False
    accented = any(is_latin(c) and unicodedata.decomposition(c) for c in st)
    if accented:                             # é, ü, ñ ... : not English, but normal in other languages
        return not plain_latin and ps > 0.5
    return ps > pm


def _same_place(a: Piece, b: Piece, pad: float) -> bool:
    ov = min(a.x1, b.x1) - max(a.x0, b.x0)
    if ov > 0.4 * min(a.x1 - a.x0, b.x1 - b.x0):
        return True
    ca, cb = (a.x0 + a.x1) / 2, (b.x0 + b.x1) / 2
    return len(a.text) <= 2 and len(b.text) <= 2 and abs(ca - cb) < pad * 1.6


def _mean(ws: list[Piece]) -> float:
    n = sum(len(w.text) for w in ws)
    return sum(w.p * len(w.text) for w in ws) / max(1, n)


def purify(text: str, greek_line: bool) -> str:
    """Replace look-alike letters of the wrong alphabet inside one word."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return text
    g, la = script_evidence(text)
    mapped = "".join(_LATIN_TO_GREEK.get(c, c) if is_latin(c) else c for c in letters).lower()
    if mapped in GREEK_WORDS and any(is_greek(c) for c in letters):
        greek = True
    elif g > la:
        greek = True
    elif la > g:
        greek = False
    else:                 # only look-alikes: the line decides; short codes with digits are Latin
        greek = greek_line and not any(c.isdigit() for c in text)
    if greek:
        out = [_LATIN_TO_GREEK.get(c, c) if is_latin(c) else c for c in text]
        low = sum(1 for c in letters if c.islower())
        if len(letters) > 3 and low >= 0.7 * len(letters):   # Greek words have no capitals inside
            seen = False
            for i, c in enumerate(out):
                if seen and c.isupper():
                    out[i] = c.lower()
                seen = c.isalpha()      # a capital may follow a hyphen or a dot
        return "".join(out)
    return "".join(GREEK_TO_LATIN.get(c, c) if is_greek(c) else c for c in text)


def settle(text: str, greek_line: bool) -> str:
    """Final alphabet check of one word. The main reader saw the whole line, so a word in one alphabet is
    trusted; mixed words, codes (A4, B-2040) and web or e-mail addresses are cleaned of look-alike letters."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return text
    if "@" in text or "://" in text or "www." in text.lower():
        return "".join(GREEK_TO_LATIN.get(c, c) if is_greek(c) else c for c in text)
    if len({is_greek(c) for c in letters}) == 1 and not any(c.isdigit() for c in text):
        return text
    return purify(text, greek_line)


def line_scripts(words: list[Piece]) -> list[bool]:
    """For every word: would a word made only of look-alike letters be Greek here? (nearest words
    with a clear alphabet decide; words in the same letter case - all capitals or not - count more)"""
    clear = []
    for i, w in enumerate(words):
        g, la = script_evidence(w.text)
        if g != la:
            clear.append((i, 1 if g > la else -1, w.text.isupper()))
    signs = {i: s for i, s, _up in clear}
    for _pass in range(2):      # the second pass also learns from words settled in the first
        new = dict(signs)
        for i, w in enumerate(words):
            if any(c[0] == i for c in clear):
                continue
            caps = w.text.isupper()
            score = sum(sign * (4.0 if words[k].text.isupper() == caps else 1.0) / abs(i - k)
                        for k, sign in signs.items() if k != i)
            if score:
                new[i] = 1 if score > 0 else -1
        signs = new
    return [signs.get(i, -1) > 0 for i in range(len(words))]


def join_cut(words: list[Piece], cuts: list[float], h: float) -> list[Piece]:
    """Rejoin a word that split_long() cut in two."""
    out: list[Piece] = []
    for w in sorted(words, key=lambda w: w.x0):
        if out and w.x0 - out[-1].x1 < 0.32 * h and any(out[-1].x1 - 0.3 * h <= c <= w.x0 + 0.3 * h for c in cuts):
            o = out[-1]
            n = len(o.text) + len(w.text)
            out[-1] = Piece(o.text + w.text, (o.p * len(o.text) + w.p * len(w.text)) / n, o.x0, w.x1)
        else:
            out.append(w)
    return out


def snap_to_ink(words: list[Piece], gray: np.ndarray, dark_text: bool) -> None:
    """Widen every word to the edges of its ink. Readers report where they recognised a letter, which is
    somewhere inside it; selecting and highlighting text needs the real start and end of the word."""
    if not words:
        return
    h, w = gray.shape
    lo, hi = np.percentile(gray, 2), np.percentile(gray, 95)
    if hi - lo < 25:
        return
    ink = (gray < (lo + hi) / 2) if dark_text else (gray > (lo + hi) / 2)
    empty = ink[int(0.08 * h):max(1, int(0.92 * h))].sum(0) <= max(1, 0.03 * h)

    def runs(a: int, z: int) -> list[tuple[int, int]]:
        """Empty column ranges inside [a, z)."""
        e = np.flatnonzero(np.diff(np.concatenate(([0], empty[a:z].astype(np.int8), [0]))))
        return [(a + int(p), a + int(q)) for p, q in zip(e[::2], e[1::2])]

    clear = max(2, 0.2 * h)      # this much empty space ends a word
    first, last = words[0], words[-1]
    a = max(0, min(w, int(first.x0)))
    gaps = [r for r in runs(0, a) if r[1] - r[0] >= clear or r[0] == 0]
    first.x0 = float(gaps[-1][1] if gaps else 0) if a else first.x0
    z = max(0, min(w, int(math.ceil(last.x1))))
    gaps = [r for r in runs(z, w) if r[1] - r[0] >= clear or r[1] == w]
    last.x1 = float(gaps[0][0] if gaps else w) if z < w else last.x1
    for left, right in zip(words, words[1:]):
        a, z = max(0, int(left.x1)), min(w, int(math.ceil(right.x0)))
        gaps = runs(a, z) if z - a > 1 else []
        if gaps:
            r = max(gaps, key=lambda r: r[1] - r[0])
            left.x1, right.x0 = float(max(left.x1, r[0])), float(min(right.x0, r[1]))


def _ink_rows(gray: np.ndarray, x0: float, x1: float, dark_text: bool) -> tuple[float, float]:
    """Top and bottom of the ink of one word inside a straightened line image."""
    h = gray.shape[0]
    part = gray[:, max(0, int(x0)):max(int(x0) + 1, int(math.ceil(x1)))]
    lo, hi = np.percentile(part, 3), np.percentile(part, 92)
    if hi - lo < 25:
        return 0.08 * h, 0.92 * h
    ink = (part < (lo + hi) / 2) if dark_text else (part > (lo + hi) / 2)
    rows = np.flatnonzero(ink.sum(1) > 0)
    if not len(rows):
        return 0.08 * h, 0.92 * h
    return float(rows[0]), float(rows[-1] + 1)


def orientation(bgr: np.ndarray, langs: list[str]) -> tuple[int, float] | None:
    """(clockwise turn that makes the page upright, confidence) - by reading a few lines each way."""
    import cv2
    boxes = detect(bgr)
    if len(boxes) < 2:
        return None
    def size(b):
        q = b.quad
        return np.linalg.norm(q[0] - q[1]), np.linalg.norm(q[0] - q[3])
    sized = [(b, *size(b)) for b in boxes]
    wide = sum(w for _b, w, h in sized if w > 1.5 * h)
    tall = sum(h for _b, w, h in sized if h > 1.5 * w)
    vertical = tall > wide
    pick = sorted(sized, key=lambda t: -max(t[1], t[2]))[:10]
    rec = GreekReader() if any(x in GREEK_LANGS for x in langs) else Recognizer(REC_MULTI)
    crops = [crop(bgr, b.quad)[0] for b, _w, _h in pick]
    crops = [c for c in crops if (c.shape[0] > 1.5 * c.shape[1]) == vertical][:8]
    if not crops:
        return None
    if vertical:
        turned = {90: [cv2.rotate(c, cv2.ROTATE_90_CLOCKWISE) for c in crops],
                  270: [cv2.rotate(c, cv2.ROTATE_90_COUNTERCLOCKWISE) for c in crops]}
    else:
        turned = {0: crops, 180: [cv2.rotate(c, cv2.ROTATE_180) for c in crops]}
    conf = {}
    for a, imgs in turned.items():
        ps = [c.p for chars in rec(imgs) for c in chars if c.c.strip()]
        conf[a] = float(np.mean(ps)) if ps else 0.0
    best = max(conf, key=conf.get)
    other = min(conf.values())
    return best, max(0.0, (conf[best] - other) * 40)


_ANCIENT = {"\u0300", "\u0313", "\u0314", "\u0342", "\u0345"}      # grave, breathings, circumflex, iota subscript
_VOWELS = set("αεηιουωΑΕΗΙΟΥΩ")


def is_polytonic(text: str) -> bool:
    return any(c in _ANCIENT for c in unicodedata.normalize("NFD", text))


def to_modern(text: str) -> str:
    """Ἀρ. -> Αρ., κατὰ -> κατά, τὸν -> τον: modern spelling has one accent, and none on one-syllable words."""
    marks = unicodedata.normalize("NFD", text)
    bare = [c for c in marks if not unicodedata.combining(c)]
    syllables = sum(c in _VOWELS and (i == 0 or bare[i - 1] not in _VOWELS) for i, c in enumerate(bare))
    accent = "\u0301" if syllables > 1 else ""
    out = "".join(accent if c in ("\u0300", "\u0342") else "" if c in _ANCIENT else c for c in marks)
    return unicodedata.normalize("NFC", out)


def settle_accents(rows: list[list[str]]) -> list[list[str]]:
    """Ancient accents stay where the text around them is polytonic (a whole page or a quotation of a few words).
    A single breathing in modern text is a misread accent, which would keep a search from finding the word."""
    ancient = [sum(map(is_polytonic, r)) for r in rows]
    greek = [sum(sum(map(is_greek, w)) > 1 for w in r) for r in rows]
    if not any(ancient) or sum(ancient) >= 0.2 * sum(greek):
        return rows
    out = []
    for i, r in enumerate(rows):
        a, z = max(0, i - 1), i + 2
        quoted = sum(ancient[a:z]) >= 3 and ancient[i] and sum(ancient[a:z]) >= 0.2 * sum(greek[a:z])
        out.append(r if quoted or not ancient[i] else [to_modern(w) if is_polytonic(w) else w for w in r])
    return out


# ------------------------------------------------------------------ engine
def _read(reader, images: list[np.ndarray], max_ratio: float) -> list[list[Piece]]:
    """Words of every line image; lines longer than the reader likes are read in pieces."""
    crops, index, cuts = [], [], []
    for n, img in enumerate(images):
        parts = split_long(img, max_ratio)
        cuts.append([a for a, _z, hard in parts if hard])
        for a, z, _hard in parts:
            index.append((n, a))
            crops.append(img[:, a:z])
    out: list[list[Piece]] = [[] for _ in images]
    for (n, a), chars in zip(index, reader(crops) if crops else []):
        out[n].extend(Piece(w.text, w.p, w.x0 + a, w.x1 + a) for w in to_words(chars, images[n].shape[0]))
    return [join_cut(words, cut, img.shape[0]) for words, cut, img in zip(out, cuts, images)]


def read_lines(bgr: np.ndarray, langs: list[str]) -> list[list[tuple[str, float, np.ndarray]]]:
    """[[(word, confidence 0-1, quad in image pixels)]] for a page image."""
    lines = []
    for b in detect(bgr):
        img, inv = crop(bgr, b.quad)
        if img.shape[0] > 1.8 * img.shape[1] and img.shape[0] > 40:   # text running up or down the page
            continue
        lines.append((img, inv))
    if not lines:
        return []
    images = [img for img, _inv in lines]
    greek = any(x in GREEK_LANGS for x in langs)
    if greek:
        plain_latin = all(x in GREEK_LANGS or x == "eng" for x in langs)
        read = _read(GreekReader(), images, 45.0)
        check = [n for n, words in enumerate(read) if not plain_latin or needs_check(words)]
        for n, second in zip(check, _read(Recognizer(REC_MULTI), [images[n] for n in check], 18.0)):
            read[n] = combine(read[n], second, images[n].shape[0], plain_latin)
    else:
        read = _read(Recognizer(REC_MULTI), images, 18.0)
    if greek:
        read = [[Piece(settle(w.text, here), w.p, w.x0, w.x1) for w, here in zip(words, line_scripts(words))]
                for words in ([w for w in words if w.text.strip()] for words in read)]
        if "grc" not in langs:
            texts = settle_accents([[w.text for w in words] for words in read])
            read = [[Piece(t, w.p, w.x0, w.x1) for w, t in zip(words, r)] for words, r in zip(read, texts)]
    out = []
    for (img, inv), words in zip(lines, read):
        words = [w for w in words if w.text.strip()]
        gray = img.mean(2)
        dark = float(np.median(gray)) >= (float(gray.min()) + float(gray.max())) / 2
        snap_to_ink(words, gray, dark)
        row = []
        for w in words:
            top, bot = _ink_rows(gray, w.x0, w.x1, dark)
            pts = np.array([[w.x0, top, 1], [w.x1, top, 1], [w.x1, bot, 1], [w.x0, bot, 1]], float).T
            q = inv @ pts
            row.append((unicodedata.normalize("NFC", w.text), w.p, (q[:2] / q[2]).T))
        if row and np.mean([c for _t, c, _q in row]) >= 0.45:
            out.append(row)
    return out
