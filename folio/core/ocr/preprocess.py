"""Image clean-up for OCR (applied to the image sent to the engine only - the page itself is unchanged).

* skew estimation by projection-profile search (robust for text) + rotation
* background normalisation: removes shadows, yellowed paper and uneven lighting
* gentle denoising
"""
from __future__ import annotations

import numpy as np


def pixmap_to_gray(pix) -> np.ndarray:
    """fitz.Pixmap (gray or RGB, no alpha) -> uint8 2-D array."""
    import pymupdf as fitz
    if pix.n != 1 or pix.alpha:
        pix = fitz.Pixmap(fitz.csGRAY, pix)
    arr = np.frombuffer(pix.samples, dtype=np.uint8)
    return arr.reshape(pix.height, pix.stride)[:, : pix.width].copy()


def _ink_mask(gray: np.ndarray, max_side: int = 1400) -> np.ndarray:
    """Binary ink mask using a *local* threshold, so shading, yellowed paper and noise don't
    turn whole regions into 'ink' (a global Otsu threshold does, and then skew estimates go wrong)."""
    import cv2
    h, w = gray.shape
    k = min(1.0, max_side / max(h, w))
    small = cv2.resize(gray, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA) if k < 1 else gray
    small = cv2.medianBlur(small, 3)
    return cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)


def estimate_skew(gray: np.ndarray, max_angle: float = 8.0) -> float:
    """Return the angle (degrees, counter-clockwise positive) that makes text lines horizontal."""
    import cv2
    mask = _ink_mask(gray)
    ink = float(np.count_nonzero(mask)) / mask.size
    if ink < 0.002 or ink > 0.5:  # empty page or a photo: nothing reliable to measure
        return 0.0
    h, w = mask.shape
    center = (w / 2, h / 2)

    def score(angle: float) -> float:
        m = cv2.getRotationMatrix2D(center, angle, 1.0)
        rot = cv2.warpAffine(mask, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
        prof = rot.sum(axis=1, dtype=np.float64)
        return float(np.var(prof))

    best = max(np.arange(-max_angle, max_angle + 0.01, 0.5), key=score)
    best = max(np.arange(best - 0.5, best + 0.51, 0.1), key=score)
    return float(round(best, 2)) if abs(best) >= 0.15 else 0.0


def rotate(gray: np.ndarray, angle: float) -> tuple[np.ndarray, np.ndarray]:
    """Rotate counter-clockwise by `angle` degrees on an enlarged white canvas.
    Returns (image, M) where M (2x3) maps original pixel coords -> rotated image coords."""
    import cv2
    h, w = gray.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos + 0.5), int(h * cos + w * sin + 0.5)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    out = cv2.warpAffine(gray, m, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=255)
    return out, m


def normalize_background(gray: np.ndarray) -> np.ndarray:
    """Divide by an estimate of the paper background (removes shading/yellowing), then stretch contrast."""
    import cv2
    h, w = gray.shape
    k = max(1, int(min(h, w) / 30)) | 1
    small = cv2.resize(gray, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k // 2 | 1, k // 2 | 1)))
    bg = cv2.medianBlur(bg, 5)
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR)
    norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)
    lo, hi = np.percentile(norm, (1, 99.5))
    if hi - lo < 10:
        return norm
    out = np.clip((norm.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)
    return out


def denoise(gray: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.medianBlur(gray, 3)


def is_mostly_photo(gray: np.ndarray) -> bool:
    """Heuristic: lots of mid-tones -> photo rather than a document scan."""
    hist = np.bincount(gray[:: 4, :: 4].ravel(), minlength=256)
    mid = hist[60:200].sum() / max(1, hist.sum())
    return mid > 0.55
