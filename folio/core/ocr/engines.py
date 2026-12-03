"""OCR engines. All return lines of words with boxes in *image pixel* coordinates.

* folio     – Folio AI: several neural recognisers that check each other (see neural.py); the default
* tesseract – Tesseract CLI (most accurate; word confidences; orientation detection)
* mupdf     – Tesseract built into MuPDF (only needs .traineddata files, no installation)
* windows   – Windows.Media.Ocr (built into Windows 10/11; very fast; one language at a time)
"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field

import numpy as np

from folio.core.ocr import tessdata
from folio.core.ocr.languages import BCP47, HIDDEN, bcp47_to_code

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = -1.0


@dataclass
class Line:
    words: list = field(default_factory=list)


class EngineError(RuntimeError):
    pass


class Engine:
    id = "base"
    name = "Engine"
    multi_language = True

    def available(self) -> bool:
        return False

    def languages(self) -> list[str]:
        return []

    def recognize(self, gray: np.ndarray, langs: list[str], dpi: int) -> list[Line]:
        raise NotImplementedError

    def detect_orientation(self, gray: np.ndarray, dpi: int) -> tuple[int, float] | None:
        return None


# ------------------------------------------------------------------ Tesseract CLI
class TesseractEngine(Engine):
    id = "tesseract"
    name = "Tesseract (accurate)"

    def __init__(self, exe: str | None = None, model: str = "auto", psm: int = 3):
        self.exe = tessdata.find_tesseract(exe)
        self.model = model  # "system", "best", "fast" or "auto" (best if downloaded)
        self.psm = psm
        self._langs: list[str] | None = None

    def available(self) -> bool:
        return self.exe is not None

    def _env(self) -> dict:
        env = dict(os.environ)
        env["OMP_THREAD_LIMIT"] = "1"  # we parallelise across pages instead
        return env

    def _tessdata_for(self, langs: list[str]) -> str | None:
        if self.model in ("best", "fast", "auto"):
            for kind in (["best", "fast"] if self.model == "auto" else [self.model]):
                d = tessdata.model_dir(kind)
                if tessdata.has_all(d, langs):
                    return str(d)
                b = tessdata.bundled_tessdata() if kind == "best" else None
                if b is not None and tessdata.has_all(b, langs):
                    return str(b)
            if self.model in ("best", "fast"):
                raise EngineError(f"{self.model} models for {'+'.join(langs)} are not downloaded yet")
        return None  # system tessdata

    def languages(self) -> list[str]:
        if self._langs is None:
            out: set[str] = set()
            if self.exe:
                try:
                    r = subprocess.run([self.exe, "--list-langs"], capture_output=True, text=True, timeout=20,
                                       creationflags=_NO_WINDOW)
                    for line in (r.stdout or "").splitlines()[1:]:
                        code = line.strip().replace("\\", "/")
                        if code and code not in HIDDEN:
                            out.add(code)
                except (OSError, subprocess.SubprocessError):
                    pass
            for kind in ("best", "fast"):
                out.update(c for c in tessdata.installed_codes(tessdata.model_dir(kind)) if c not in HIDDEN)
            out.update(c for c in tessdata.installed_codes(tessdata.bundled_tessdata()) if c not in HIDDEN)
            self._langs = sorted(out)
        return self._langs

    def recognize(self, gray, langs, dpi):
        import cv2
        ok, png = cv2.imencode(".png", gray)
        if not ok:
            raise EngineError("Could not encode image")
        cmd = [self.exe, "stdin", "stdout", "-l", "+".join(langs), "--oem", "1", "--psm", str(self.psm),
               "--dpi", str(int(dpi))]
        td = self._tessdata_for(langs)
        if td:
            cmd += ["--tessdata-dir", td]
        # word boxes as TSV. Not the "tsv" config name: config files live in <tessdata>/configs, which
        # downloaded/bundled model folders don't have (Tesseract would silently return plain text).
        # (Backgrounds are already normalised, so Tesseract's default Otsu threshold is best.)
        cmd += ["-c", "tessedit_create_tsv=1"]
        r = subprocess.run(cmd, input=png.tobytes(), capture_output=True, timeout=900, env=self._env(),
                           creationflags=_NO_WINDOW)
        if r.returncode != 0:
            raise EngineError((r.stderr or b"").decode("utf-8", "replace").strip()[:400] or "Tesseract failed")
        return parse_tsv(r.stdout.decode("utf-8", "replace"))

    def detect_orientation(self, gray, dpi):
        import cv2
        ok, png = cv2.imencode(".png", gray)
        cmd = [self.exe, "stdin", "stdout", "--psm", "0", "--dpi", str(int(dpi))]
        try:
            r = subprocess.run(cmd, input=png.tobytes(), capture_output=True, timeout=120, env=self._env(),
                               creationflags=_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return None
        rotate, conf = None, 0.0
        for line in r.stdout.decode("utf-8", "replace").splitlines():
            if line.startswith("Rotate:"):
                rotate = int(line.split(":")[1])
            elif line.startswith("Orientation confidence:"):
                conf = float(line.split(":")[1])
        return (rotate, conf) if rotate is not None else None


def parse_tsv(tsv: str) -> list[Line]:
    lines: dict[tuple, Line] = {}
    order: list[tuple] = []
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        text = cols[11].strip()
        if not text:
            continue
        conf = float(cols[10])
        if conf < 0:
            continue
        left, top, w, h = (int(c) for c in cols[6:10])
        key = (cols[1], cols[2], cols[3], cols[4])
        if key not in lines:
            lines[key] = Line()
            order.append(key)
        lines[key].words.append(Word(text, left, top, left + w, top + h, conf))
    return [lines[k] for k in order]


# ------------------------------------------------------------------ MuPDF built-in
class MuPdfEngine(Engine):
    id = "mupdf"
    name = "Built-in Tesseract (no install needed)"

    def __init__(self, exe: str | None = None, model: str = "auto"):
        self.model = model
        self.exe = tessdata.find_tesseract(exe)

    def _dirs(self) -> list[str]:
        dirs = []
        for kind in ((["best", "fast"] if self.model == "auto" else [self.model]) if self.model != "system" else []):
            d = tessdata.model_dir(kind)
            if tessdata.installed_codes(d):
                dirs.append(str(d))
            bundled = tessdata.bundled_tessdata() if kind == "best" else None
            if bundled is not None:
                dirs.append(str(bundled))
        sysd = tessdata.system_tessdata(self.exe)
        if sysd:
            dirs.append(str(sysd))
        return dirs

    def available(self) -> bool:
        return bool(self._dirs())

    def languages(self) -> list[str]:
        out = set()
        for d in self._dirs():
            out.update(c for c in tessdata.installed_codes(d) if c not in HIDDEN and not c.startswith("script/"))
        return sorted(out)

    def recognize(self, gray, langs, dpi):
        import pymupdf as fitz
        td = next((d for d in self._dirs() if tessdata.has_all(d, langs)), None)
        if td is None:
            raise EngineError(f"No language data for {'+'.join(langs)}")
        h, w = gray.shape
        pix = fitz.Pixmap(fitz.csGRAY, w, h, np.ascontiguousarray(gray).tobytes(), 0)
        # Put the image on a page of matching size and OCR it with MuPDF's text-page OCR.
        # (Pixmap.pdfocr_tobytes emits an empty text block with LSTM-only models.)
        k = dpi / 72.0
        tmp = fitz.open()
        page = tmp.new_page(width=w / k, height=h / k)
        page.insert_image(page.rect, pixmap=pix)
        tp = page.get_textpage_ocr(language="+".join(langs), dpi=int(dpi), full=True, tessdata=td)
        lines: dict[tuple, Line] = {}
        order = []
        for x0, y0, x1, y1, text, b, ln, _w in page.get_text("words", textpage=tp):
            key = (b, ln)
            if key not in lines:
                lines[key] = Line()
                order.append(key)
            lines[key].words.append(Word(text, x0 * k, y0 * k, x1 * k, y1 * k))
        return [lines[k_] for k_ in order]


# ------------------------------------------------------------------ Windows OCR
class WindowsEngine(Engine):
    id = "windows"
    name = "Windows OCR (fast)"
    multi_language = False

    def available(self) -> bool:
        return bool(self._tags())

    def _tags(self) -> list[str]:
        if sys.platform != "win32":
            return []
        try:
            from winrt.windows.media.ocr import OcrEngine
            return [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
        except Exception:
            return []

    def languages(self) -> list[str]:
        return sorted({bcp47_to_code(t) for t in self._tags()})

    def _tag_for(self, code: str, tags: list[str]) -> str | None:
        want = BCP47.get(code, code).lower()
        return next((t for t in tags if t.lower() == want or t.lower().split("-")[0] == want.split("-")[0]), None)

    def recognize(self, gray, langs, dpi):
        """Windows OCR reads one language at a time: OCR with the first language, and if the page
        turns out to be written in another selected language's script, re-run with that one."""
        from folio.core.ocr.scripts import dominant_script, language_script
        tags = self._tags()
        pairs = [(c, self._tag_for(c, tags)) for c in langs]
        pairs = [(c, t) for c, t in pairs if t]
        if not pairs:
            if not tags:
                raise EngineError("No Windows OCR language installed")
            pairs = [(bcp47_to_code(tags[0]), tags[0])]
        code, tag = pairs[0]
        lines = self._recognize_tag(gray, tag)
        if len(pairs) > 1:
            found = dominant_script(w.text for ln in lines for w in ln.words)
            if found and found != language_script(code):
                alt = next((t for c, t in pairs[1:] if language_script(c) == found), None)
                if alt:
                    lines = self._recognize_tag(gray, alt)
        return lines

    def _recognize_tag(self, gray, tag: str):
        import asyncio
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter
        engine = OcrEngine.try_create_from_language(Language(tag))
        if engine is None:
            raise EngineError(f"Windows OCR cannot use {tag}")
        h, w = gray.shape
        limit = OcrEngine.max_image_dimension
        scale = 1.0
        if max(h, w) > limit:
            import cv2
            scale = limit / max(h, w)
            gray = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            h, w = gray.shape
        writer = DataWriter()
        writer.write_bytes(np.ascontiguousarray(gray).tobytes())
        bmp = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.GRAY8, w, h)

        async def run():
            return await engine.recognize_async(bmp)
        result = asyncio.run(run())
        out = []
        inv = 1.0 / scale
        for line in result.lines:
            ln = Line()
            for word in line.words:
                r = word.bounding_rect
                ln.words.append(Word(word.text, r.x * inv, r.y * inv, (r.x + r.width) * inv, (r.y + r.height) * inv))
            if ln.words:
                out.append(ln)
        return out


class NeuralEngine(Engine):
    """Folio AI (neural.py). Languages it does not know are handed to Tesseract / Windows OCR."""
    id = "folio"
    name = "Folio AI (most accurate)"

    def __init__(self, exe: str | None = None, model: str = "auto"):
        self.exe, self.model = exe, model
        self._langs: list[str] = ["eng"]

    def available(self) -> bool:
        from folio.core.ocr import neural
        if not neural.installed():
            return False
        try:
            import onnxruntime  # noqa: F401
            return True
        except ImportError:
            return False

    def _fallback(self) -> Engine | None:
        for eid in ("tesseract", "mupdf", "windows"):
            eng = make_engine(eid, self.exe, self.model)
            if eng.available():
                return eng
        return None

    def languages(self) -> list[str]:
        from folio.core.ocr import neural
        fb = self._fallback()
        return sorted(set(neural.LANGS) | set(fb.languages() if fb else []))

    def recognize(self, gray, langs, dpi):
        import cv2
        from folio.core.ocr import neural
        self._langs = list(langs)
        if not neural.supports(langs):
            fb = self._fallback()
            if fb is None:
                raise EngineError("No OCR engine for " + "+".join(langs) + ". Install Tesseract for this language.")
            return fb.recognize(gray, langs, dpi)
        bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR) if gray.ndim == 2 else gray
        out = []
        for row in neural.read_lines(bgr, list(langs)):
            out.append(Line([Word(t, float(q[:, 0].min()), float(q[:, 1].min()), float(q[:, 0].max()),
                                  float(q[:, 1].max()), round(100 * p, 1)) for t, p, q in row]))
        return out

    def detect_orientation(self, gray, dpi):
        import cv2
        from folio.core.ocr import neural
        bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR) if gray.ndim == 2 else gray
        return neural.orientation(bgr, self._langs)


ENGINES = {"folio": NeuralEngine, "tesseract": TesseractEngine, "mupdf": MuPdfEngine, "windows": WindowsEngine}


def make_engine(engine_id: str, exe: str | None = None, model: str = "auto") -> Engine:
    if engine_id == "auto":
        for eid in ("folio", "tesseract", "mupdf", "windows"):
            eng = make_engine(eid, exe, model)
            if eng.available():
                return eng
        raise EngineError("No OCR engine available. Install Tesseract or download language models.")
    cls = ENGINES[engine_id]
    if cls is WindowsEngine:
        return cls()
    return cls(exe, model)


def available_engines(exe: str | None = None) -> list[Engine]:
    return [e for e in (make_engine(k, exe) for k in ENGINES) if e.available()]
