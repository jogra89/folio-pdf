"""Look for a newer Folio on GitHub Releases."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request

from folio.util import find_program

REPO = "jogra89/folio-pdf"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
_NO_WINDOW = 0x08000000


def _version(s: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", s)[:3])


def _gh() -> str | None:
    p = find_program("gh") or os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\gh.exe")
    return p if os.path.isfile(p) else None


def _denied(e: urllib.error.HTTPError) -> bool:
    """A private repository answers 404: then try GitHub CLI, if this PC is signed in with it."""
    return e.code in (401, 403, 404) and _gh() is not None


def latest() -> dict:
    try:
        req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json", "User-Agent": "Folio-PDF"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if not _denied(e):
            raise
    r = subprocess.run([_gh(), "api", f"repos/{REPO}/releases/latest"], capture_output=True, timeout=30,
                       creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise OSError("The release page cannot be reached")
    return json.loads(r.stdout.decode("utf-8"))


def check(current: str) -> dict | None:
    """Details of a newer version, or None."""
    rel = latest()
    ver = rel.get("tag_name", "").lstrip("v")
    if _version(ver) <= _version(current):
        return None
    asset = next((a for a in rel.get("assets", []) if re.fullmatch(r"Folio-Setup-[\d.]+\.exe", a["name"])), None)
    if asset is None:
        return None
    return {"version": ver, "name": asset["name"], "size": asset["size"], "url": asset["browser_download_url"],
            "digest": asset.get("digest") or "", "tag": rel["tag_name"]}


def download(info: dict, progress=None) -> str:
    """Download the installer and compare it with GitHub's SHA-256 before anything runs."""
    digest = info.get("digest", "")
    if not digest.startswith("sha256:"):
        raise OSError("This release has no checksum, so it was not downloaded")
    path = os.path.join(tempfile.mkdtemp(prefix="folio-update-"), info["name"])
    try:
        req = urllib.request.Request(info["url"], headers={"User-Agent": "Folio-PDF"})
        with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
            got = 0
            while chunk := r.read(512 * 1024):
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got // 1024, info["size"] // 1024, f"Downloading Folio {info['version']}")
    except urllib.error.HTTPError as e:
        if not _denied(e):
            raise
        r = subprocess.run([_gh(), "release", "download", info["tag"], "-R", REPO, "-p", info["name"], "-O", path,
                            "--clobber"], capture_output=True, timeout=3600, creationflags=_NO_WINDOW)
        if r.returncode != 0:
            raise OSError("Download failed") from e
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    if h.hexdigest() != digest.split(":", 1)[1].lower():
        os.remove(path)
        raise OSError("The downloaded file does not match its checksum and was deleted")
    return path
