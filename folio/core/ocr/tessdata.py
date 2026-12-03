"""Tesseract language data: system installation + optional downloaded models.

"best" models (tessdata_best, LSTM float) are the most accurate; "fast" models are smaller and
quicker. Models are downloaded on request from the official tesseract-ocr GitHub repositories
into Folio's data folder, so OCR also works on PCs without Tesseract installed (MuPDF engine).
"""
from __future__ import annotations

import os
import shutil
import sys
import urllib.request
from pathlib import Path
from typing import Callable

from folio.util import app_data_dir, find_program

URLS = {
    "best": "https://github.com/tesseract-ocr/tessdata_best/raw/main/{code}.traineddata",
    "fast": "https://github.com/tesseract-ocr/tessdata_fast/raw/main/{code}.traineddata",
}
COMMON_EXE_PATHS = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
]


def find_tesseract(configured: str | None = None) -> str | None:
    for cand in [configured, find_program("tesseract"), *COMMON_EXE_PATHS]:
        if cand and os.path.isfile(cand):
            return cand
    return None


def model_dir(kind: str) -> Path:
    d = app_data_dir() / f"tessdata_{kind}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def bundled_tessdata() -> Path | None:
    """"best" models shipped with the Windows build (English + Greek), so OCR works offline right
    after installation: <install dir>/_internal/tessdata (PyInstaller) or <install dir>/tessdata."""
    roots = []
    if getattr(sys, "_MEIPASS", None):
        roots.append(Path(sys._MEIPASS))
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).parent)
    for root in roots:
        d = root / "tessdata"
        if d.is_dir() and any(d.glob("*.traineddata")):
            return d
    return None


def system_tessdata(exe: str | None) -> Path | None:
    env = os.environ.get("TESSDATA_PREFIX")
    for cand in ([Path(env), Path(env) / "tessdata"] if env else []) + \
            ([Path(exe).parent / "tessdata"] if exe else []):
        if cand.is_dir() and any(cand.glob("*.traineddata")):
            return cand
    return None


def installed_codes(folder: Path | str | None) -> list[str]:
    if not folder or not Path(folder).is_dir():
        return []
    folder = Path(folder)
    codes = [p.stem for p in folder.glob("*.traineddata")]
    codes += [f"script/{p.stem}" for p in (folder / "script").glob("*.traineddata")] if (folder / "script").is_dir() else []
    return sorted(codes)


def has_all(folder: Path | str | None, codes: list[str]) -> bool:
    have = set(installed_codes(folder))
    return all(c in have for c in codes)


def download(codes: list[str], kind: str = "best", progress: Callable | None = None) -> dict:
    """Download traineddata files (resumable per file). Returns {"dir": ..., "downloaded": [...]}."""
    dest = model_dir(kind)
    done = []
    needed = [c for c in codes if not (dest / f"{c}.traineddata").exists()]
    for i, code in enumerate(needed):
        url = URLS[kind].format(code=code)
        target = dest / f"{code}.traineddata"
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".part")
        req = urllib.request.Request(url, headers={"User-Agent": "Folio-PDF"})
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if progress:
                    pct = int(100 * got / total) if total else 0
                    progress(i * 100 + pct, len(needed) * 100, f"Downloading {code} ({got // 1024 // 1024} MB)")
        os.replace(part, target)
        done.append(code)
    return {"dir": str(dest), "downloaded": done}
