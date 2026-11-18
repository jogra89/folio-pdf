"""Compress / optimise PDFs.

Folio engine (MuPDF): downsample + recompress images above a resolution threshold, subset fonts,
remove unused/duplicate objects, compress streams into object streams.
Ghostscript engine (when installed) re-distills the whole file - sometimes smaller, but it can drop
interactive features, so "auto" only uses it for documents without forms and only when it wins.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from typing import Callable

import pymupdf as fitz

from folio.core.convert import tools

Progress = Callable[[int, int, str], None]

PRESETS = {
    "screen": {"label": "Smallest file (screen, 96 dpi)", "dpi": 96, "threshold": 120, "quality": 50},
    "ebook": {"label": "Balanced (150 dpi)", "dpi": 150, "threshold": 190, "quality": 70},
    "printer": {"label": "High quality (print, 300 dpi)", "dpi": 300, "threshold": 360, "quality": 85},
    "lossless": {"label": "Lossless (images untouched)", "dpi": None, "threshold": None, "quality": None},
}


def _noop(*_a) -> None:
    pass


def _mupdf(input_path: str, out: str, dpi, threshold, quality, gray: bool, strip_metadata: bool,
           password: str | None, progress: Progress) -> None:
    doc = fitz.open(input_path)
    if doc.needs_pass and not doc.authenticate(password or ""):
        raise PermissionError("Password required")
    if dpi:
        progress(1, 4, "Recompressing images…")
        doc.rewrite_images(dpi_threshold=threshold, dpi_target=dpi, quality=quality, lossy=True, lossless=True,
                           bitonal=True, color=True, gray=True, set_to_gray=gray)
    elif gray:
        doc.rewrite_images(dpi_threshold=10000, dpi_target=9999, quality=90, set_to_gray=True)
    progress(2, 4, "Subsetting fonts…")
    try:
        doc.subset_fonts()
    except Exception:
        pass  # fontTools missing or exotic fonts: keep them as they are
    if strip_metadata:
        doc.set_metadata({})
        try:
            doc.del_xml_metadata()
        except Exception:
            pass
    doc.scrub(attached_files=False, clean_pages=False, embedded_files=False, hidden_text=False,
              javascript=False, metadata=strip_metadata, redactions=False, remove_links=False,
              reset_fields=False, reset_responses=False, thumbnails=True, xml_metadata=strip_metadata)
    progress(3, 4, "Writing…")
    doc.save(out, garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, use_objstms=1, clean=True,
             encryption=fitz.PDF_ENCRYPT_KEEP)
    doc.close()


def _ghostscript(input_path: str, out: str, preset: str, dpi, gray: bool, password: str | None) -> bool:
    gs = tools.ghostscript()
    if not gs:
        return False
    setting = {"screen": "/screen", "ebook": "/ebook", "printer": "/printer", "lossless": "/prepress"}[preset]
    cmd = [gs, "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.7", f"-dPDFSETTINGS={setting}", "-dNOPAUSE",
           "-dBATCH", "-dQUIET", "-dSAFER", "-dDetectDuplicateImages=true", "-dCompressFonts=true",
           "-dSubsetFonts=true"]
    if dpi:
        cmd += [f"-dColorImageResolution={dpi}", f"-dGrayImageResolution={dpi}",
                f"-dMonoImageResolution={max(300, dpi * 2)}"]
    if gray:
        cmd += ["-sColorConversionStrategy=Gray", "-dProcessColorModel=/DeviceGray"]
    if password:
        cmd += [f"-sPDFPassword={password}"]
    cmd += [f"-sOutputFile={out}", input_path]
    r = tools.run(cmd, timeout=1800)
    return r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0


def compress(input_path: str, output_path: str, preset: str = "ebook", dpi: int | None = None,
             quality: int | None = None, gray: bool = False, strip_metadata: bool = False, engine: str = "auto",
             password: str | None = None, progress: Progress | None = None) -> dict:
    progress = progress or _noop
    p = dict(PRESETS.get(preset, PRESETS["ebook"]))
    if dpi:
        p["dpi"], p["threshold"] = dpi, int(dpi * 1.25)
    if quality:
        p["quality"] = quality
    before = os.path.getsize(input_path)
    tmpdir = tempfile.mkdtemp(prefix="folio-compress-")
    try:
        candidates = []
        if engine in ("auto", "folio"):
            out1 = os.path.join(tmpdir, "folio.pdf")
            _mupdf(input_path, out1, p["dpi"], p["threshold"], p["quality"], gray, strip_metadata, password, progress)
            candidates.append(("Folio", out1))
        if engine in ("auto", "ghostscript"):
            with fitz.open(input_path) as d:
                if d.needs_pass:
                    d.authenticate(password or "")
                interactive = d.is_form_pdf or bool(d.embfile_count())
            if engine == "ghostscript" or not interactive:
                progress(3, 4, "Trying Ghostscript…")
                out2 = os.path.join(tmpdir, "gs.pdf")
                if _ghostscript(input_path, out2, preset, p["dpi"], gray, password):
                    candidates.append(("Ghostscript", out2))
        if not candidates:
            raise RuntimeError("No compression engine available")
        name, best = min(candidates, key=lambda c: os.path.getsize(c[1]))
        # keep Folio's output unless Ghostscript is clearly (5 %+) smaller
        if name == "Ghostscript" and candidates[0][0] == "Folio" and \
                os.path.getsize(best) > 0.95 * os.path.getsize(candidates[0][1]):
            name, best = candidates[0]
        after = os.path.getsize(best)
        if after >= before:  # never make a file bigger: keep the original bytes
            shutil.copyfile(input_path, best)
            after, name = before, "unchanged"
        from folio.core.pages import replace_file
        tmp_final = output_path + ".folio-tmp"
        shutil.move(best, tmp_final)
        replace_file(tmp_final, output_path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    progress(4, 4, "Done")
    return {"output": os.path.abspath(output_path), "before": before, "after": after, "engine": name,
            "saved_pct": round(100.0 * (before - after) / before, 1) if before else 0.0}
