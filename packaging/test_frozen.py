"""Smoke test of a frozen build (or an installed copy):  python packaging/test_frozen.py <folder with Folio.exe>

Runs the real executables: CLI commands, OCR in parallel worker processes with the bundled models
(no Tesseract on PATH), Word / Markdown export, redaction, and a headless start of the GUI."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    results.append((name, bool(ok), info))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info else ""), flush=True)


def main(app_dir: str) -> int:
    import pymupdf as fitz
    from tests.ocr_samples import TEXT_EL, TEXT_EN, TIMES, cer, image_pdf, make_source_page, render_gray
    from tests.samples import make_text_pdf
    app = Path(app_dir).resolve()  # long path (process paths are reported in long form)
    cli, gui = app / "folio-cli.exe", app / "Folio.exe"
    check("executables present", cli.is_file() and gui.is_file())
    work = Path(tempfile.mkdtemp(prefix="folio-frozen-"))
    # a clean environment: no Tesseract or Python on PATH, so only bundled pieces can be used
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PATH", "PYTHONPATH", "TESSDATA_PREFIX")}
    env["PATH"] = r"C:\Windows\System32;C:\Windows"
    env["APPDATA"] = str(work / "appdata")  # fresh per-user data folder (no downloaded models)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):   # no internet: a download would fail
        env[k] = "http://127.0.0.1:9"
    env.pop("FOLIO_OCR_MODELS", None)

    def run(*args, timeout=600):
        t0 = time.perf_counter()
        r = subprocess.run([str(cli), *map(str, args)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, timeout=timeout)
        return r, time.perf_counter() - t0

    r, dt = run("--version")
    check("folio-cli --version", r.returncode == 0 and "Folio" in r.stdout, f"{r.stdout.strip()} in {dt:.1f}s")
    sample = make_text_pdf()
    r, _ = run("info", sample)
    check("info", r.returncode == 0 and '"pages"' in r.stdout, r.stderr.strip()[:200])
    # OCR: English + Greek scan, built-in engine with the bundled best models, 2 worker processes
    src = fitz.open()
    make_source_page(src, TEXT_EN)
    make_source_page(src, TEXT_EL)
    scan = image_pdf([render_gray(src[0]), render_gray(src[1])], str(work / "scan.pdf"))
    r, dt = run("ocr", scan, "-o", work / "ocr.pdf", "-l", "ell+eng", "--engine", "folio", "--jobs", "2")
    text = fitz.open(work / "ocr.pdf")[1].get_text() if (work / "ocr.pdf").exists() else ""
    err = cer(TEXT_EL, text) if text else 1.0
    check("Folio AI OCR with bundled models (parallel workers)", r.returncode == 0 and err < 0.03,
          f"{dt:.1f}s, Greek CER {err * 100:.2f}% {r.stderr.strip()[-200:]}")
    # no language chosen, polytonic Greek and an e-mail address, everything from the installed files
    poly = ("Ἐν ἀρχῇ ἦν ὁ Λόγος, καὶ ὁ Λόγος ἦν πρὸς τὸν Θεόν, καὶ Θεὸς ἦν ὁ Λόγος. Τῇ αὐτῇ ἡμέρᾳ ἡ Ἑλλὰς "
            "ἑορτάζει.")
    src = fitz.open()
    make_source_page(src, poly, TIMES, 14)
    make_source_page(src, "Στείλτε email στο info@example.gr, κωδικός B-2040 #15.")
    scan = image_pdf([render_gray(src[0]), render_gray(src[1])], str(work / "scan2.pdf"))
    r, dt = run("ocr", scan, "-o", work / "ocr2.pdf")
    texts = [p.get_text() for p in fitz.open(work / "ocr2.pdf")] if (work / "ocr2.pdf").exists() else ["", ""]
    check("OCR without internet or settings: polytonic Greek, codes, addresses",
          r.returncode == 0 and cer(poly, texts[0]) < 0.03 and "info@example.gr" in texts[1] and "#15" in texts[1],
          f"{dt:.1f}s {texts[1].strip()[:80]!r} {r.stderr.strip()[-200:]}")
    r, dt = run("convert", sample, "-o", work / "out.docx", "--pages", "1-2")
    check("export to Word", r.returncode == 0 and (work / "out.docx").exists(), f"{dt:.1f}s {r.stderr.strip()[-200:]}")
    r, dt = run("convert", sample, "-o", work / "out.md", "--pages", "1")
    md = (work / "out.md").read_text(encoding="utf-8") if (work / "out.md").exists() else ""
    check("export to Markdown (layout model)", r.returncode == 0 and len(md) > 100, f"{dt:.1f}s {r.stderr.strip()[-200:]}")
    doc = fitz.open()
    doc.new_page().insert_text((72, 100), "Mail maria@example.com now.", fontsize=12)
    doc.save(str(work / "r.pdf"))
    r, _ = run("redact", work / "r.pdf", "--pattern", "email")
    check("redact", r.returncode == 0 and "maria" not in fitz.open(work / "r.pdf")[0].get_text())
    # GUI: start headless, it must stay up and log no errors
    genv = dict(env, QT_QPA_PLATFORM="offscreen")
    p = subprocess.Popen([str(gui), str(sample), "--new-instance"], env=genv)
    time.sleep(8)
    alive = p.poll() is None
    p.kill()
    time.sleep(1)
    # also stop its background worker processes (same exe, started by multiprocessing)
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Get-Process Folio -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like '{app}*' }} | "
                    f"Stop-Process -Force"], capture_output=True)
    log = Path(env["APPDATA"]) / "Folio" / "folio.log"
    log_text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    check("GUI starts (headless)", alive and "Traceback" not in log_text, log_text[-300:])
    failed = [x for x in results if not x[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
