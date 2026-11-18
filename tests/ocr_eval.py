"""OCR accuracy benchmark. Run: python tests/ocr_eval.py [engine ...]

Prints a table of character error rate (lower is better) per degradation, engine and option set.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf as fitz  # noqa: E402

from folio.core.ocr.engines import make_engine  # noqa: E402
from folio.core.ocr.pipeline import ocr_document  # noqa: E402
from tests.ocr_samples import TEXT_EL, TEXT_EN, cer, degrade, image_pdf, make_source_page, render_gray  # noqa: E402

OUT = Path(__file__).parent / "_out" / "ocr"
KINDS = ["clean", "noisy", "skewed", "shaded", "lowres", "upside_down"]


def build() -> tuple[str, list[str]]:
    OUT.mkdir(parents=True, exist_ok=True)
    src = fitz.open()
    truths, images = [], []
    for kind in KINDS:
        for text, lang in ((TEXT_EN, "eng"), (TEXT_EL, "ell")):
            page = make_source_page(src, text)
            images.append(degrade(render_gray(page), kind, seed=len(images)))
            truths.append(text)
    return image_pdf(images, str(OUT / "scans.pdf")), truths


def run(engine: str, opts: dict, path: str, truths: list[str]) -> tuple[list[float], float]:
    out = str(OUT / f"ocr_{engine}_{'_'.join(k for k, v in opts.items() if v is True) or 'plain'}"
              f"{os.environ.get('OCR_TAG', '')}.pdf")
    t0 = time.perf_counter()
    ocr_document(path, out, {"engine": engine, "langs": ["ell", "eng"], **opts})
    dt = time.perf_counter() - t0
    doc = fitz.open(out)
    return [cer(truths[i], doc[i].get_text()) for i in range(doc.page_count)], dt


def main() -> None:
    engines = sys.argv[1:] or ["tesseract", "mupdf", "windows"]
    path, truths = build()
    configs = [("full", {"clean": True, "deskew": True, "autorotate": True})]
    if os.environ.get("OCR_ALL_CONFIGS"):
        configs += [("nodn", {"clean": True, "denoise": False, "deskew": True, "autorotate": True}),
                    ("raw", {"clean": False, "deskew": False, "autorotate": False})]
    print(f"{'engine':10} {'config':6} " + " ".join(f"{k:>12}" for k in KINDS) + f" {'mean':>7} {'time':>7}")
    for eng in engines:
        if not make_engine(eng).available():
            print(f"{eng:10} (not available)")
            continue
        for name, opts in configs:
            rates, dt = run(eng, opts, path, truths)
            per_kind = [(rates[2 * i] + rates[2 * i + 1]) / 2 for i in range(len(KINDS))]
            cells = " ".join(f"{100 * r:11.1f}%" for r in per_kind)
            print(f"{eng:10} {name:6} {cells} {100 * sum(rates) / len(rates):6.1f}% {dt:6.1f}s", flush=True)


if __name__ == "__main__":
    main()
