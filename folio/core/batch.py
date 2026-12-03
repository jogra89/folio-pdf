"""Action Wizard: run the same steps on many files (background job)."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pymupdf as fitz

STEPS = [  # key, label
    ("ocr", "Recognize text (OCR)"), ("compress", "Compress"), ("watermark", "Add a text watermark"),
    ("numbers", "Add page numbers"), ("sanitize", "Remove hidden information"),
    ("protect", "Protect with a password"), ("docx", "Also export to Word"), ("txt", "Also export to text"),
]


def run(files: list[str], output_dir: str, steps: list[str], options: dict | None = None, suffix: str = "",
        progress=None) -> dict:
    from folio.core import protect as P
    from folio.core import stamping as S
    from folio.core.pages import save_pdf
    from folio.util import unique_path
    o = options or {}
    os.makedirs(output_dir, exist_ok=True)
    done, errors = [], []
    for i, path in enumerate(files):
        name = Path(path).stem
        if progress:
            progress(i, len(files), f"{Path(path).name}")
        work = tempfile.mkdtemp(prefix="folio-batch-")
        try:
            cur = os.path.join(work, "0.pdf")
            if path.lower().endswith(".pdf"):
                shutil.copy2(path, cur)
            else:
                from folio.core.convert.create import any_to_pdf
                any_to_pdf(path, cur)
            with fitz.open(cur) as d:
                if d.needs_pass:
                    raise ValueError("needs a password")
                if (d.metadata or {}).get("encryption") and (d.permissions & P.ALL_PERMS) != P.ALL_PERMS:
                    raise ValueError("is locked against changes (remove the restrictions first)")
            if "ocr" in steps:
                from folio.core.ocr.pipeline import ocr_document
                out = os.path.join(work, "ocr.pdf")
                ocr_document(cur, out, {"langs": o.get("langs") or ["eng"]}, workers=1,
                             progress=lambda a, b, m="": progress and progress(i, len(files), f"{Path(path).name}: OCR {a}/{b}"))
                cur = out
            edit = [s for s in ("watermark", "numbers", "sanitize") if s in steps]
            if edit:
                with open(cur, "rb") as f:
                    doc = fitz.open(stream=f.read(), filetype="pdf")
                if "watermark" in edit:
                    S.add_watermark(doc, o.get("watermark") or "CONFIDENTIAL", opacity=0.25, color=(0.75, 0.1, 0.1))
                if "numbers" in edit:
                    S.add_header_footer(doc, {"bottom-center": o.get("numbers") or "<<page>> / <<pages>>"},
                                        filename=Path(path).name)
                if "sanitize" in edit:
                    P.sanitize(doc)
                out = os.path.join(work, "edit.pdf")
                save_pdf(doc, out)
                doc.close()
                cur = out
            if "compress" in steps:
                from folio.core.optimize import compress
                out = os.path.join(work, "small.pdf")
                compress(cur, out, preset=o.get("preset", "ebook"))
                if os.path.getsize(out) < os.path.getsize(cur):
                    cur = out
            made = []
            for fmt in ("docx", "txt"):
                if fmt in steps:
                    from folio.core.convert.export import export_document
                    target = unique_path(os.path.join(output_dir, f"{name}{suffix}.{fmt}"))
                    export_document(cur, str(target), fmt)
                    made.append(str(target))
            if set(steps) - {"docx", "txt"}:
                target = str(unique_path(os.path.join(output_dir, f"{name}{suffix}.pdf")))
                if "protect" in steps:
                    with open(cur, "rb") as f:
                        doc = fitz.open(stream=f.read(), filetype="pdf")
                    save_pdf(doc, target, encryption=P.security_settings(o.get("password", ""), o.get("password", "")))
                    doc.close()
                else:
                    shutil.copy2(cur, target)
                made.insert(0, target)
            done += made
        except Exception as e:
            if type(e).__name__ == "Cancelled":
                raise
            errors.append(f"{Path(path).name}: {e}")
        finally:
            shutil.rmtree(work, ignore_errors=True)
    if progress:
        progress(len(files), len(files), "Done")
    return {"files": done, "errors": errors, "dir": output_dir}
