"""Synthetic 'scanned' documents with known ground truth for OCR tests."""
from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
import pymupdf as fitz

ARIAL = r"C:\Windows\Fonts\arial.ttf"
TIMES = r"C:\Windows\Fonts\times.ttf"

TEXT_EN = ("Invoice number 2026-0417 was issued on 12 March 2026. The total amount due is 1,284.50 EUR, "
           "payable within thirty days. Please quote the reference FOLIO-OCR-77 with your payment. "
           "Questions about this invoice can be sent to the accounts department, which replies within "
           "two working days. Thank you for choosing our services; we look forward to working with you again.")
TEXT_EL = ("Η σύμβαση υπογράφηκε στην Αθήνα στις 5 Μαΐου 2026. Ο μισθωτής υποχρεούται να καταβάλλει το "
           "μίσθωμα έως την πέμπτη ημέρα κάθε μήνα. Η εγγύηση ανέρχεται σε δύο μηνιαία μισθώματα και "
           "επιστρέφεται μετά τη λήξη της μίσθωσης. Για κάθε απορία μπορείτε να επικοινωνήσετε με το γραφείο μας.")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def make_source_page(doc: fitz.Document, text: str, fontfile: str = ARIAL, size: float = 12) -> fitz.Page:
    page = doc.new_page(width=595, height=842)
    kw = {"fontname": "F0", "fontfile": fontfile} if os.path.exists(fontfile) else {"fontname": "helv"}
    page.insert_textbox(fitz.Rect(60, 70, 535, 760), text, fontsize=size, lineheight=1.35, **kw)
    return page


def render_gray(page: fitz.Page, dpi: int = 300) -> np.ndarray:
    pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width].copy()


def degrade(img: np.ndarray, kind: str, seed: int = 1) -> np.ndarray:
    import cv2
    rng = np.random.default_rng(seed)
    out = img.astype(np.float32)
    if kind == "noisy":
        out += rng.normal(0, 28, out.shape)
        salt = rng.random(out.shape)
        out[salt < 0.004] = 0
        out[salt > 0.996] = 255
    elif kind == "skewed":
        h, w = img.shape
        m = cv2.getRotationMatrix2D((w / 2, h / 2), 2.5, 1.0)
        out = cv2.warpAffine(img, m, (w, h), borderValue=255).astype(np.float32)
    elif kind == "shaded":
        h, w = img.shape
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        light = 0.42 + 0.58 * (xx / w * 0.6 + yy / h * 0.4)
        out = out * light * 0.92 + 18
    elif kind == "lowres":
        h, w = img.shape
        small = cv2.resize(img, (w // 2, h // 2), interpolation=cv2.INTER_AREA)  # ~150 dpi
        small = cv2.GaussianBlur(small, (3, 3), 0.8)
        return small  # stays low resolution: the pipeline must cope
    elif kind == "upside_down":
        out = np.rot90(img, 2).astype(np.float32)
    return np.clip(out, 0, 255).astype(np.uint8)


def image_pdf(images: list[np.ndarray], path: str, page_size=(595, 842)) -> str:
    doc = fitz.open()
    for img in images:
        h, w = img.shape
        pix = fitz.Pixmap(fitz.csGRAY, w, h, np.ascontiguousarray(img).tobytes(), 0)
        page = doc.new_page(width=page_size[0], height=page_size[1])
        page.insert_image(page.rect, pixmap=pix)
    doc.save(path, garbage=3, deflate=True)
    return path


def cer(ref: str, hyp: str) -> float:
    """Character error rate (Levenshtein distance / reference length)."""
    a, b = norm(ref), norm(hyp)
    if not a:
        return 0.0 if not b else 1.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(a)
