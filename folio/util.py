"""Small shared helpers. No Qt imports here: used by the CLI and worker processes too."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PDF_EXTS = {".pdf"}
# Formats MuPDF opens natively (viewable, convertible to PDF).
MUPDF_DOC_EXTS = {".pdf", ".xps", ".oxps", ".epub", ".mobi", ".fb2", ".cbz", ".svg"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".tif", ".tiff", ".bmp", ".gif", ".webp",
              ".jxr", ".jpx", ".jp2", ".pnm", ".pbm", ".pgm", ".ppm", ".pam", ".psd"}
OFFICE_EXTS = {".doc", ".docx", ".docm", ".rtf", ".odt", ".xls", ".xlsx", ".xlsm", ".ods",
               ".ppt", ".pptx", ".pptm", ".odp"}
TEXT_EXTS = {".txt", ".md", ".csv", ".log", ".json", ".xml", ".py"}
HTML_EXTS = {".html", ".htm", ".xhtml", ".mht", ".mhtml"}
OPENABLE_EXTS = MUPDF_DOC_EXTS | IMAGE_EXTS


class PageRangeError(ValueError):
    pass


def parse_page_ranges(spec: str | None, page_count: int, *, allow_empty: bool = False) -> list[int]:
    """Parse a 1-based page range spec into 0-based page indices (order preserved).

    Supports: "all", "odd", "even", "last"/"end", "5", "1-3", "8-" (to end), "-4" (from start),
    "10-1" (reversed), separated by commas, semicolons or spaces.
    """
    if page_count <= 0:
        return []
    spec = (spec or "").strip().lower()
    if not spec or spec == "all":
        return list(range(page_count))
    out: list[int] = []

    def num(tok: str) -> int:
        tok = tok.strip()
        if tok in ("last", "end", "$"):
            return page_count
        if not tok.isdigit():
            raise PageRangeError(f"Invalid page number: {tok!r}")
        n = int(tok)
        if n < 1 or n > page_count:
            raise PageRangeError(f"Page {n} is out of range (1-{page_count})")
        return n

    for token in re.split(r"[,;\s]+", spec):
        if not token:
            continue
        if token == "odd":
            out.extend(range(0, page_count, 2))
        elif token == "even":
            out.extend(range(1, page_count, 2))
        elif token == "all":
            out.extend(range(page_count))
        elif "-" in token:
            a, b = token.split("-", 1)
            start = num(a) if a.strip() else 1
            end = num(b) if b.strip() else page_count
            step = 1 if end >= start else -1
            out.extend(range(start - 1, end - 1 + step, step))
        else:
            out.append(num(token) - 1)
    if not out and not allow_empty:
        raise PageRangeError("No pages selected")
    return out


def format_page_ranges(pages: list[int]) -> str:
    """Inverse of parse_page_ranges for sorted unique 0-based indices -> "1-3, 5"."""
    pages = sorted(set(pages))
    parts = []
    i = 0
    while i < len(pages):
        j = i
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
            j += 1
        parts.append(str(pages[i] + 1) if i == j else f"{pages[i] + 1}-{pages[j] + 1}")
        i = j + 1
    return ", ".join(parts)


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


_INVALID_FN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str, max_len: int = 120) -> str:
    name = _INVALID_FN.sub("_", name).strip().rstrip(".")
    name = re.sub(r"\s+", " ", name)
    if not name:
        name = "untitled"
    if name.upper() in {"CON", "PRN", "AUX", "NUL"} or re.fullmatch(r"(?i)(COM|LPT)\d", name):
        name = "_" + name
    return name[:max_len].rstrip()


def unique_path(path: str | os.PathLike) -> Path:
    """Return path, or 'name (2).ext' etc. if it already exists."""
    p = Path(path)
    if not p.exists():
        return p
    stem, suffix = p.stem, p.suffix
    n = 2
    while True:
        cand = p.with_name(f"{stem} ({n}){suffix}")
        if not cand.exists():
            return cand
        n += 1


def app_data_dir() -> Path:
    """Per-user writable data folder (tessdata, signatures, stamps...)."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / "Folio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def find_program(name: str) -> str | None:
    """Like shutil.which, but never looks in the current folder: a program placed next to a PDF must not run."""
    if sys.platform != "win32":
        return shutil.which(name)
    exe = name if name.lower().endswith(".exe") else name + ".exe"
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = os.path.expandvars(d.strip().strip('"'))
        if os.path.isabs(d) and os.path.isfile(os.path.join(d, exe)):
            return os.path.join(d, exe)
    return None


def system_program(name: str) -> str:
    """Full path of a program that belongs to Windows."""
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return os.path.join(root, {"powershell": r"System32\WindowsPowerShell\v1.0\powershell.exe",
                               "explorer": "explorer.exe"}[name])


def clean_old_temp(prefixes=("folio-mail-", "folio-scan-", "folio-update-", "folio-compare-"), days: float = 2) -> int:
    """Delete folders older than `days` that Folio itself left in the temp folder (copies for e-mail, scans...)."""
    base, limit, n = tempfile.gettempdir(), time.time() - days * 86400, 0
    try:
        names = os.listdir(base)
    except OSError:
        return 0
    for name in names:
        p = os.path.join(base, name)
        try:
            if name.startswith(prefixes) and os.path.isdir(p) and not os.path.islink(p) and os.path.getmtime(p) < limit:
                shutil.rmtree(p, ignore_errors=True)
                n += 1
        except OSError:
            pass
    return n


def reveal_in_file_manager(path: str | os.PathLike) -> None:
    path = os.path.abspath(path)
    try:
        if sys.platform == "win32":
            if os.path.isdir(path):
                os.startfile(path)  # noqa: S606 - opening a folder the user chose
            else:
                subprocess.Popen([system_program("explorer"), "/select,", path])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
    except OSError:
        pass


def is_openable(path: str) -> bool:
    return Path(path).suffix.lower() in OPENABLE_EXTS


def free_memory_gb() -> float | None:
    """Physical memory that is free right now, in GB (None when unknown)."""
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        *((n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                            "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                            "ullAvailExtendedVirtual"))]
        st = Status(dwLength=ctypes.sizeof(Status))
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return st.ullAvailPhys / 2 ** 30
        return None
    try:
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2 ** 30
    except (ValueError, OSError, AttributeError):
        return None


OCR_WORKER_GB = 2.0       # memory one OCR page worker needs, with room for large pages


def real_cores() -> int:
    n = os.cpu_count() or 4
    return n // 2 if n > 4 else n      # hyper-threads do not help the OCR models


def plan_ocr(pages: int, free_gb: float | None = None, cores: int | None = None) -> tuple[int, int]:
    """(pages read at the same time, threads for each): as fast as this PC allows without filling its memory."""
    cores = cores or real_cores()
    free = free_memory_gb() if free_gb is None else free_gb
    by_memory = int((free - 1.0) / OCR_WORKER_GB) if free else 2
    workers = max(1, min(pages, 8, -(-cores // 3), by_memory))
    return workers, max(1, min(8, cores // workers))


def cpu_workers(reserve: int = 1, cap: int | None = None) -> int:
    n = max(1, (os.cpu_count() or 2) - reserve)
    return min(n, cap) if cap else n
