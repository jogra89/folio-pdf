"""Build-time assets: the .ico (from the QPainter-drawn app icon), the Windows version resource,
the installer wizard images, and the bundled OCR models (Folio AI, and Tesseract's English + Greek)."""
from __future__ import annotations

import io
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
sys.path.insert(0, str(ROOT))
# Native platform (no window is shown): the "offscreen" platform has no system fonts, and the icon's
# "F" monogram would come out as an empty box.
if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
    del os.environ["QT_QPA_PLATFORM"]

# English + Greek; the official Greek model also loads Ancient Greek ("grc") as a sub-language
BUNDLED_LANGS = ["eng", "ell", "grc"]


def make_icon() -> Path:
    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtWidgets import QApplication

    from folio.ui.appicon import paint_icon
    QApplication.instance() or QApplication([])
    images = []
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        paint_icon(size).save(buf, "PNG")
        images.append(Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA"))
    out = BUILD / "folio.ico"
    images[-1].save(out, format="ICO", sizes=[im.size for im in images], append_images=images[:-1])
    # installer wizard images (Inno Setup: 55x58 small, 164x314 large)
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter
    small = paint_icon(110).toImage().scaled(55, 58, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    canvas = QImage(55, 58, QImage.Format_RGB32)
    canvas.fill(QColor("white"))
    p = QPainter(canvas)
    p.drawImage((55 - small.width()) // 2, (58 - small.height()) // 2, small)
    p.end()
    canvas.save(str(BUILD / "wizard-small.bmp"))
    large = QImage(164, 314, QImage.Format_RGB32)
    p = QPainter(large)
    grad = QLinearGradient(0, 0, 164, 314)
    grad.setColorAt(0.0, QColor("#a678f5"))
    grad.setColorAt(1.0, QColor("#5a1fc4"))
    p.fillRect(0, 0, 164, 314, grad)
    p.drawImage(22, 90, paint_icon(120).toImage())
    p.end()
    large.save(str(BUILD / "wizard-large.bmp"))
    return out


def make_version_file() -> Path:
    from folio import __version__
    nums = [int(x) for x in __version__.split(".")[:3]] + [0]
    t = tuple(nums[:4])
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Folio'),
      StringStruct('FileDescription', 'Folio PDF'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', 'Folio'),
      StringStruct('LegalCopyright', 'GNU AGPL v3'),
      StringStruct('OriginalFilename', 'Folio.exe'),
      StringStruct('ProductName', 'Folio PDF'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    out = BUILD / "version_info.txt"
    out.write_text(text, encoding="utf-8")
    return out


def fetch_tessdata() -> Path:
    """English + Greek "best" models into build/tessdata (reuses the user's downloaded copies)."""
    from folio.core.ocr import tessdata
    dest = BUILD / "tessdata"
    dest.mkdir(parents=True, exist_ok=True)
    missing = [c for c in BUNDLED_LANGS if not (dest / f"{c}.traineddata").exists()]
    if missing:
        have = tessdata.model_dir("best")
        need = [c for c in missing if not (have / f"{c}.traineddata").exists()]
        if need:
            print(f"downloading tessdata_best: {', '.join(need)}")
            tessdata.download(need, "best")
        for c in missing:
            shutil.copy2(have / f"{c}.traineddata", dest / f"{c}.traineddata")
    return dest


def fetch_ocr_models() -> Path:
    """Folio AI's models into build/ocr_models (folio.spec bundles exactly these, whatever else is there)."""
    from folio.core.ocr import neural
    dest = BUILD / "ocr_models"
    dest.mkdir(parents=True, exist_ok=True)
    if neural.model_path(neural.REC_GREEK) is None:
        raise SystemExit(f"{neural.REC_GREEK} is missing: make it with packaging/convert_greek_ocr.py "
                         f"and put it into {dest}")
    neural.download()
    for name in (neural.DET, neural.REC_GREEK, neural.REC_MULTI):
        if not (dest / name).exists():
            shutil.copy2(neural.model_path(name), dest / name)
    shutil.copy2(HERE / "OCR-MODELS-LICENSE.txt", dest / "LICENSE.txt")
    return dest


if __name__ == "__main__":
    BUILD.mkdir(exist_ok=True)
    print(make_icon())
    print(make_version_file())
    print(fetch_tessdata())
    print(fetch_ocr_models())
