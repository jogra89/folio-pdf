"""Locate optional external tools: Ghostscript, Microsoft Office, LibreOffice, Microsoft Edge."""
from __future__ import annotations

import glob
import os
import subprocess
import sys
from functools import lru_cache

from folio.util import find_program

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@lru_cache(maxsize=1)
def ghostscript() -> str | None:
    for name in ("gswin64c", "gswin32c", "gs"):
        p = find_program(name)
        if p:
            return p
    cands = sorted(glob.glob(r"C:\Program Files\gs\gs*\bin\gswin64c.exe"), reverse=True)
    cands += sorted(glob.glob(r"C:\Program Files (x86)\gs\gs*\bin\gswin32c.exe"), reverse=True)
    return cands[0] if cands else None


@lru_cache(maxsize=1)
def libreoffice() -> str | None:
    p = find_program("soffice")
    if p:
        return p
    for c in (r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if os.path.exists(c):
            return c
    return None


@lru_cache(maxsize=1)
def edge() -> str | None:
    for c in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(c):
            return c
    return find_program("msedge")


@lru_cache(maxsize=4)
def ms_office(app: str) -> bool:
    """app: Word | Excel | PowerPoint - True when its COM automation server is registered."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"{app}.Application\\CLSID"):
            return True
    except OSError:
        return False


def run(cmd: list[str], timeout: int = 300, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW, **kw)
