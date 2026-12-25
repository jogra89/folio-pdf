"""Background jobs in worker processes, with progress/cancel/results delivered on the UI thread."""
from __future__ import annotations

import itertools
import multiprocessing
import os
import queue
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from folio import jobs_worker
from folio.util import cpu_workers, plan_ocr, real_cores


class Job(QObject):
    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    done = Signal()

    def __init__(self, jid: int, title: str, cancel_path: str, parent=None):
        super().__init__(parent)
        self.id = jid
        self.title = title
        self.cancel_path = cancel_path
        self.state = "running"
        self.last = (0, 0, "")
        self.error = ""
        self.trace = ""

    def cancel(self) -> None:
        if self.state == "running":
            try:
                open(self.cancel_path, "w").close()
            except OSError:
                pass
            self.state = "cancelling"


class JobManager(QObject):
    jobStarted = Signal(object)
    jobDone = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ctx = multiprocessing.get_context("spawn")
        self._mpq = self._ctx.Queue()
        self._pools: dict[str, ProcessPoolExecutor] = {}
        self._jobs: dict[int, Job] = {}
        self._done: queue.SimpleQueue = queue.SimpleQueue()
        self._ids = itertools.count(1)
        self._cancel_dir = tempfile.mkdtemp(prefix="folio-jobs-")
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._poll)
        # the OCR pool keeps its models loaded between documents, but not for the rest of the day
        self._ocr_idle = QTimer(self)
        self._ocr_idle.setSingleShot(True)
        self._ocr_idle.setInterval(60_000)
        self._ocr_idle.timeout.connect(self._close_ocr_pool)
        self._ocr_running = 0
        self._ocr_workers = 1

    # ----------------------------------------------------------------- pools
    def pool(self, name: str = "general") -> ProcessPoolExecutor:
        """general: 2 workers · heavy: one per processor · ocr: as many pages at once as memory allows."""
        p = self._pools.get(name)
        if p is None:
            workers, threads = plan_ocr(61 if name == "ocr" else 1)
            if name == "ocr":
                self._ocr_workers = workers
            else:
                workers = 2 if name == "general" else cpu_workers(reserve=1, cap=61)
            p = ProcessPoolExecutor(max_workers=workers, mp_context=self._ctx,
                                    initializer=jobs_worker.init_worker, initargs=(self._mpq, threads))
            self._pools[name] = p
        return p

    def ocr_threads(self, pages: int) -> int:
        """Threads per page for a document: few pages share all cores, many pages one part each."""
        if pages > 1:
            self.pool("ocr")
        return max(1, min(8, real_cores() // max(1, min(pages, self._ocr_workers))))

    def warm_up(self) -> None:
        """Start a worker in the background so the first real job begins instantly."""
        try:
            self.pool("general").submit(jobs_worker.ping)
        except Exception:
            pass

    def submit(self, target: str, title: str, pool: str = "general", **kwargs) -> Job:
        jid = next(self._ids)
        job = Job(jid, title, os.path.join(self._cancel_dir, f"{jid}.cancel"), self)
        self._jobs[jid] = job
        for attempt in range(2):
            try:
                fut = self.pool(pool).submit(jobs_worker.run, jid, target, kwargs, job.cancel_path)
                break
            except (BrokenProcessPool, RuntimeError):
                self._pools.pop(pool, None)
                if attempt:
                    raise
        fut.add_done_callback(lambda f, j=jid, pl=pool: self._done.put((j, pl, f)))
        if pool == "ocr":
            self._ocr_running += 1
            self._ocr_idle.stop()
        if not self._timer.isActive():
            self._timer.start()
        self.jobStarted.emit(job)
        return job

    def running_jobs(self) -> list[Job]:
        return list(self._jobs.values())

    # ------------------------------------------------------------------ poll
    def _poll(self) -> None:
        for _ in range(500):
            try:
                jid, cur, total, msg = self._mpq.get_nowait()
            except (queue.Empty, OSError, EOFError, ValueError):
                break
            job = self._jobs.get(jid)
            if job is not None:
                job.last = (cur, total, msg)
                job.progress.emit(cur, total, msg)
        while True:
            try:
                jid, pool_name, fut = self._done.get_nowait()
            except queue.Empty:
                break
            if pool_name == "ocr":
                self._ocr_running -= 1
                if not self._ocr_running:
                    self._ocr_idle.start()
            job = self._jobs.pop(jid, None)
            if job is None:
                continue
            try:
                res = fut.result()
            except BrokenProcessPool:
                self._pools.pop(pool_name, None)
                res = {"ok": False, "error": "The worker process crashed (damaged or unsupported file?)"}
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            if res.get("ok"):
                job.state = "finished"
                job.finished.emit(res.get("result"))
            elif res.get("cancelled"):
                job.state = "cancelled"
                job.cancelled.emit()
            else:
                job.state = "failed"
                job.error = res.get("error", "Unknown error")
                job.trace = res.get("trace", "")
                job.failed.emit(job.error)
            job.done.emit()
            self.jobDone.emit(job)
            try:
                os.remove(job.cancel_path)
            except OSError:
                pass
        if not self._jobs:
            self._timer.stop()

    def _close_ocr_pool(self) -> None:
        if not self._ocr_running and (p := self._pools.pop("ocr", None)) is not None:
            p.shutdown(wait=False)

    def shutdown(self) -> None:
        self._ocr_idle.stop()
        for job in list(self._jobs.values()):
            job.cancel()
        for p in self._pools.values():
            try:
                p.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        self._pools.clear()
        shutil.rmtree(self._cancel_dir, ignore_errors=True)


def run_with_progress(parent, manager: JobManager, target: str, title: str, on_success=None,
                      pool: str = "general", **kwargs) -> Job:
    """Submit a job and show a cancellable progress dialog (appears only if it takes > 0.4 s)."""
    job = manager.submit(target, title, pool=pool, **kwargs)
    dlg = QProgressDialog(title + "…", "Cancel", 0, 0, parent)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModal)
    dlg.setMinimumDuration(400)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setMinimumWidth(420)

    def on_progress(cur: int, total: int, msg: str) -> None:
        if total > 0:
            dlg.setMaximum(total)
            dlg.setValue(min(cur, total))
        if msg:
            dlg.setLabelText(msg)

    def on_failed(err: str) -> None:
        QMessageBox.critical(parent, title, f"{title} failed:\n\n{err}")

    def on_done() -> None:
        dlg.reset()
        dlg.close()
        dlg.deleteLater()

    job.progress.connect(on_progress)
    job.failed.connect(on_failed)
    job.cancelled.connect(lambda: parent.statusBar().showMessage(f"{title} cancelled", 4000)
                          if hasattr(parent, "statusBar") else None)
    if on_success is not None:
        job.finished.connect(on_success)
    job.done.connect(on_done)
    dlg.canceled.connect(job.cancel)
    return job
