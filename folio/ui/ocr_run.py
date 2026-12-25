"""Runs OCR for one document: one job per page on a multi-core pool, then assembly."""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, Signal


class OcrRun(QObject):
    progress = Signal(int, int, str)
    finished = Signal(dict)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, jobs, input_path: str, output_path: str, pages: list[int], options: dict,
                 password: str | None = None, parent=None):
        super().__init__(parent)
        self.jobs = jobs
        self.input_path = input_path
        self.output_path = output_path
        self.pages = list(pages)
        self.options = dict(options)
        self.password = password
        self.results: list[dict] = []
        self._pending: dict[int, object] = {}
        self._cancel = False
        self._assembling = None
        self.t0 = 0.0

    def start(self) -> None:
        self.t0 = time.perf_counter()
        if not self.pages:
            self._assemble()
            return
        from folio.core.ocr.pipeline import uses_folio_ai
        pool = "heavy"
        if uses_folio_ai(self.options):      # one page: all cores work on it; more: several pages side by side
            pool = "ocr" if len(self.pages) > 1 else "general"
            self.options["threads"] = self.jobs.ocr_threads(len(self.pages))
        for p in self.pages:
            job = self.jobs.submit("folio.core.ocr.pipeline:ocr_page", f"OCR page {p + 1}", pool=pool,
                                   path=self.input_path, pno=p, options=self.options, password=self.password)
            self._pending[job.id] = job
            job.finished.connect(lambda res, j=job: self._page_done(j, res))
            job.failed.connect(lambda err, j=job, pno=p: self._page_done(j, {"pno": pno, "status": "error",
                                                                               "error": err}))
            job.cancelled.connect(lambda j=job: self._page_cancelled(j))
        self.progress.emit(0, len(self.pages), "Recognizing text…")

    def _page_done(self, job, res: dict) -> None:
        if self._pending.pop(job.id, None) is None:
            return
        self.results.append(res)
        n, total = len(self.results), len(self.pages)
        rate = n / max(0.001, time.perf_counter() - self.t0)
        eta = (total - n) / rate if rate else 0
        self.progress.emit(n, total, f"Recognized {n} of {total} pages"
                                     + (f" · about {int(eta) + 1} s left" if n < total and n >= 2 else ""))
        self._maybe_finish()

    def _page_cancelled(self, job) -> None:
        self._pending.pop(job.id, None)
        self._maybe_finish()

    def _maybe_finish(self) -> None:
        if self._pending:
            return
        if self._cancel:
            self.cancelled.emit()
            return
        self._assemble()

    def _assemble(self) -> None:
        self.progress.emit(len(self.pages), len(self.pages), "Writing the searchable PDF…")
        job = self.jobs.submit("folio.core.ocr.pipeline:assemble", "Writing OCR layer", input_path=self.input_path,
                               output_path=self.output_path, results=self.results, password=self.password)
        self._assembling = job
        job.finished.connect(lambda summary: self.finished.emit({**summary,
                                                                  "seconds": round(time.perf_counter() - self.t0, 1)}))
        job.failed.connect(self.failed)
        job.cancelled.connect(self.cancelled)

    def cancel(self) -> None:
        self._cancel = True
        for job in list(self._pending.values()):
            job.cancel()
        if self._assembling is not None:
            self._assembling.cancel()
