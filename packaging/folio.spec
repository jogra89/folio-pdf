# PyInstaller spec: one folder "Folio" with Folio.exe (windowed app) and folio-cli.exe (console).
# Build:  packaging\build.ps1   (runs make_assets.py first)
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

HERE = os.path.abspath(SPECPATH)
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(HERE, "build")

hidden = []
for pkg in ("folio", "winrt", "pdf2docx", "pymupdf4llm", "pymupdf.layout", "docx", "pptx", "openpyxl",
            "qtawesome", "pyhanko", "pyhanko_certvalidator", "uharfbuzz", "fontTools"):
    try:
        hidden += collect_submodules(pkg)
    except Exception:
        pass
hidden += ["onnxruntime", "winrt.windows.media.speechsynthesis", "PySide6.QtPrintSupport", "PySide6.QtNetwork", "PySide6.QtSvg"]

sys.path.insert(0, ROOT)
from folio.core.ocr import neural  # noqa: E402

datas = [(os.path.join(BUILD, "tessdata"), "tessdata")]
datas += [(os.path.join(BUILD, "ocr_models", name), "ocr_models")      # Greek + English OCR, nothing to download
          for name in (neural.DET, neural.REC_GREEK, neural.REC_MULTI, "LICENSE.txt")]
for pkg in ("qtawesome", "docx", "pptx", "pymupdf4llm", "pdf2docx"):
    datas += collect_data_files(pkg)
datas += collect_data_files("pymupdf", subdir="layout")  # pymupdf-layout's ONNX models + configs

excludes = ["tkinter", "matplotlib", "IPython", "jupyter", "PyQt5", "PyQt6", "PySide2", "pytest",
            "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.Qt3DCore",
            "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtMultimedia",
            "PySide6.QtDesigner", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtBluetooth",
            "PySide6.QtPositioning", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtTest"]


def analysis(script):
    return Analysis([os.path.join(HERE, script)], pathex=[ROOT], binaries=[], datas=datas,
                    hiddenimports=hidden, hookspath=[], runtime_hooks=[], excludes=excludes,
                    noarchive=False, optimize=1)


def clean_binaries(binaries):
    """Qt must use Windows' own ICU (icu.dll/icuuc.dll): a bundled ICU build exports versioned names
    and QtCore then fails to load ("The specified procedure could not be found"). Also refuse DLLs
    picked up from unrelated programs on the build machine's PATH (e.g. Anaconda)."""
    out = []
    for dest, src, kind in binaries:
        name = os.path.basename(dest).lower()
        low = (src or "").lower()
        if name.startswith("icu") and name.endswith(".dll"):
            print(f"folio.spec: not bundling {src}")
            continue
        if any(k in low for k in ("anaconda", "miniconda", "\\conda\\")):
            print(f"folio.spec: not bundling {src} (outside the build environment)")
            continue
        out.append((dest, src, kind))
    return out


a_gui = analysis("folio_gui.py")
a_cli = analysis("folio_cli.py")
a_gui.binaries = clean_binaries(a_gui.binaries)
a_cli.binaries = clean_binaries(a_cli.binaries)
icon = os.path.join(BUILD, "folio.ico")
version = os.path.join(BUILD, "version_info.txt")

exe_gui = EXE(PYZ(a_gui.pure), a_gui.scripts, [], exclude_binaries=True, name="Folio", console=False,
              icon=icon, version=version, upx=False, disable_windowed_traceback=False)
exe_cli = EXE(PYZ(a_cli.pure), a_cli.scripts, [], exclude_binaries=True, name="folio-cli", console=True,
              icon=icon, version=version, upx=False)
coll = COLLECT(exe_gui, exe_cli, a_gui.binaries, a_gui.datas, a_cli.binaries, a_cli.datas,
               strip=False, upx=False, name="Folio")
