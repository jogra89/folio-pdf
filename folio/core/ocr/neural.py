"""Folio's own neural OCR ("Folio AI"): several recognisers check each other, word by word.

1. A text detector (PP-OCRv6) finds every line, also on skewed, dark, blurred or low-resolution scans.
2. Every line is read by one recogniser per alphabet that the chosen languages need: PP-OCRv5 Greek
   (all accents) and PP-OCRv6 (Latin alphabets, digits, symbols).
3. The readings are lined up by position and each *word* is taken from the reader whose alphabet it
   belongs to. Greek Α/Ε/Ο/ν and Latin A/E/O/v look the same, so one reader alone mixes them up.

Models are ONNX files run on the CPU (or any GPU through DirectML when available); nothing leaves the PC.
"""
from __future__ import annotations

import math
import os
import sys
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from folio.util import app_data_dir

DET = "PP-OCRv6_det_medium.onnx"
REC_GREEK = "el_PP-OCRv5_rec_mobile.onnx"
REC_MULTI = "PP-OCRv6_rec_medium.onnx"
BASE_URL = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/"
URLS = {DET: BASE_URL + "PP-OCRv6/det/" + DET,
        REC_GREEK: BASE_URL + "PP-OCRv5/rec/" + REC_GREEK,
        REC_MULTI: BASE_URL + "PP-OCRv6/rec/" + REC_MULTI}
GREEK_LANGS = {"ell", "grc"}


def model_dirs() -> list[Path]:
    dirs = []
    if getattr(sys, "_MEIPASS", None):
        dirs.append(Path(sys._MEIPASS) / "ocr_models")
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).parent / "ocr_models")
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
    """Fetch the models into Folio's data folder (the Windows installer already contains them)."""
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


def _threads() -> int:
    if os.environ.get("OMP_THREAD_LIMIT") == "1" and not os.environ.get("FOLIO_OCR_THREADS"):
        return 2   # one of many parallel page workers
    try:
        return int(os.environ.get("FOLIO_OCR_THREADS", "0")) or max(1, min(16, (os.cpu_count() or 4) // 2))
    except ValueError:
        return 4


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
            s = ort.InferenceSession(str(path), o, providers=["CPUExecutionProvider"])
            _sessions[name] = s
        return s


# --------------------------------------------------------------- detection
@dataclass
class Box:
    quad: np.ndarray   # 4 points (tl, tr, br, bl) in image pixels
    score: float


def detect(bgr: np.ndarray, max_side: int = 2560, min_side: int = 960) -> list[Box]:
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
    return boxes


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
            y = self.s.run(None, {self._input: x})[0]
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


def _overlap(a: Piece, b: Piece) -> float:
    return max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))


def fuse(greek: list[Piece], latin: list[Piece], h: float, plain_latin: bool = True) -> list[Piece]:
    """Word-by-word choice between the Greek and the Latin reading of one line.

    plain_latin: the chosen Latin languages have no accents (English), so an accented Latin letter
    in a word is really a Greek one.
    """
    if not greek:
        return latin
    if not latin:
        return greek
    pad = 0.22 * h   # recognisers place the same letter up to a few pixels apart
    items = sorted([("g", w) for w in greek] + [("l", w) for w in latin], key=lambda t: t[1].x0 + t[1].x1)
    groups: list[dict] = []
    for kind, w in items:
        other = "l" if kind == "g" else "g"
        hit = None
        for grp in groups[-4:]:
            if any(_same_place(w, o, pad) for o in grp[other]):
                hit = grp
                break
        if hit is None:
            groups.append({"g": [], "l": [], kind: [w]})
        else:
            hit[kind].append(w)
    # line-level evidence decides words that could be either alphabet
    ge = sum(script_evidence(w.text)[0] for w in greek)
    le = sum(script_evidence(w.text)[1] for w in latin)
    bias = (ge - le) / max(1, ge + le)
    out: list[Piece] = []
    for grp in groups:
        g, la = grp["g"], grp["l"]
        if g and la:
            out.extend(_choose(g, la, bias, plain_latin))
        else:
            # seen by one reader only: keep it unless it is an unsure speck
            out.extend(w for w in (g or la) if w.p > 0.75 or len(w.text) > 2)
    out.sort(key=lambda w: w.x0)
    return out


def _same_place(a: Piece, b: Piece, pad: float) -> bool:
    ov = min(a.x1, b.x1) - max(a.x0, b.x0)
    if ov > 0.4 * min(a.x1 - a.x0, b.x1 - b.x0):
        return True
    ca, cb = (a.x0 + a.x1) / 2, (b.x0 + b.x1) / 2
    return len(a.text) <= 2 and len(b.text) <= 2 and abs(ca - cb) < pad * 1.6


def _mean(ws: list[Piece]) -> float:
    n = sum(len(w.text) for w in ws)
    return sum(w.p * len(w.text) for w in ws) / max(1, n)


_OPEN, _CLOSE = "«\u201c\"([{<", "»\u201d\")]}>.,;:!?·%"


def _choose(g: list[Piece], la: list[Piece], bias: float, plain_latin: bool) -> list[Piece]:
    gt, lt = "".join(w.text for w in g), "".join(w.text for w in la)
    letters_g = [c for c in gt if c.isalpha()]
    letters_l = [c for c in lt if c.isalpha()]
    pg, pl = _mean(g), _mean(la)
    bare = "".join(letters_g).lower()
    if not letters_g and not letters_l:          # numbers, codes, punctuation
        pick = g if pg > pl + 0.02 else la
    elif plain_latin and any(is_latin(c) and unicodedata.decomposition(c) for c in lt) and pg > 0.5:
        pick = g                                 # ó, ú, í ... do not exist in English
    elif bare in GREEK_WORDS and pg > 0.6 and (len(bare) > 2 or bias > -0.6) and script_evidence(lt)[1] == 0:
        pick = g
    else:
        gg, _ = script_evidence(gt)
        g_lat = sum(1 for c in gt if is_latin(c) and c not in LATIN_LOOKALIKE)
        _, ll = script_evidence(lt)
        l_grk = sum(1 for c in lt if is_greek(c) and c not in GREEK_LOOKALIKE)
        if plain_latin:                          # ó ú í ... in an "English" word is a Greek accent
            acc = sum(1 for c in lt if is_latin(c) and unicodedata.decomposition(c))
            ll, l_grk = max(0, ll - acc), l_grk + acc
        score = 1.2 * (gg - g_lat) / max(1, len(letters_g)) - 1.2 * (ll - l_grk) / max(1, len(letters_l))
        score += 2.0 * (pg - pl) + 0.6 * bias
        if any(c.isdigit() for c in lt) and gg == 0:
            score -= 0.3                         # codes such as A-1001 use Latin letters
        pick = g if score >= 0 else la
    other = la if pick is g else g
    # quotes and brackets that one reader missed
    if pick and other and len(pick) == len(other):
        first, o_first = pick[0], other[0]
        if o_first.text[:1] in _OPEN and o_first.text[:1] and first.text[:1].isalnum() and o_first.p > 0.6:
            pick = [Piece(o_first.text[0] + first.text, first.p, min(first.x0, o_first.x0), first.x1), *pick[1:]]
    return pick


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
    boxes = detect(bgr, max_side=1600)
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
    rec = Recognizer(REC_GREEK if any(x in GREEK_LANGS for x in langs) else REC_MULTI)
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


# ------------------------------------------------------------------ engine
def read_lines(bgr: np.ndarray, langs: list[str]) -> list[list[tuple[str, float, np.ndarray]]]:
    """[[(word, confidence 0-1, quad in image pixels)]] for a page image."""
    boxes = detect(bgr)
    if not boxes:
        return []
    want_greek = any(x in GREEK_LANGS for x in langs)
    crops, index = [], []
    lines = []
    cuts: list[list[float]] = []
    for b in boxes:
        img, inv = crop(bgr, b.quad)
        if img.shape[0] > 1.8 * img.shape[1] and img.shape[0] > 40:   # vertical text: turn it
            continue
        n = len(lines)
        lines.append((img, inv))
        parts = split_long(img)
        cuts.append([a for a, _z, hard in parts if hard])
        for a, z, _hard in parts:
            index.append((n, a))
            crops.append(img[:, a:z])
    readings: dict[str, list[list[Char]]] = {}
    if want_greek:
        readings["g"] = Recognizer(REC_GREEK)(crops)
    readings["l"] = Recognizer(REC_MULTI)(crops)   # also for names, e-mails, codes in Greek text
    per_line: list[dict[str, list[Piece]]] = [{"g": [], "l": []} for _ in lines]
    for kind, res in readings.items():
        for (n, a), chars in zip(index, res):
            h = lines[n][0].shape[0]
            for w in to_words(chars, h):
                per_line[n][kind].append(Piece(w.text, w.p, w.x0 + a, w.x1 + a))
    out = []
    plain_latin = all(x in GREEK_LANGS or x == "eng" for x in langs)
    for (img, inv), r, cut in zip(lines, per_line, cuts):
        for kind in r:
            r[kind] = join_cut(r[kind], cut, img.shape[0])
        words = fuse(r["g"], r["l"], img.shape[0], plain_latin) if want_greek else r["l"]
        words = [w for w in words if w.text.strip()]
        greek_here = line_scripts(words)
        h = img.shape[0]
        row = []
        gray = img.mean(2)
        dark = float(np.median(gray)) >= (float(gray.min()) + float(gray.max())) / 2
        for w, gh in zip(words, greek_here):
            text = purify(w.text, gh) if want_greek else w.text
            if not text.strip():
                continue
            top, bot = _ink_rows(gray, w.x0, w.x1, dark)
            pts = np.array([[w.x0, top, 1], [w.x1, top, 1], [w.x1, bot, 1], [w.x0, bot, 1]], float).T
            q = inv @ pts
            row.append((unicodedata.normalize("NFC", text), w.p, (q[:2] / q[2]).T))
        if row and np.mean([c for _t, c, _q in row]) >= 0.45:
            out.append(row)
    return out
