"""Code that runs inside background worker processes (no Qt here).

Heavy work (merge, split, OCR, conversion...) runs in separate processes so the UI never
freezes: PyMuPDF holds the GIL while it works, so threads would block the interface.
"""
from __future__ import annotations

import importlib
import os
import traceback

_queue = None


class Cancelled(Exception):
    pass


def init_worker(queue, ocr_threads: int = 0) -> None:
    global _queue
    _queue = queue
    if ocr_threads:
        os.environ["FOLIO_OCR_THREADS"] = str(ocr_threads)
    # Each worker is one of many parallel processes: keep native libraries single-threaded.
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "1")


def resolve(target: str):
    mod, _, fn = target.partition(":")
    return getattr(importlib.import_module(mod), fn)


def run(job_id: int, target: str, kwargs: dict, cancel_path: str | None):
    """Run target(**kwargs, progress=...) and return its result (pickled back to the UI)."""
    def progress(cur: int, total: int, msg: str = "") -> None:
        if cancel_path and os.path.exists(cancel_path):
            raise Cancelled()
        if _queue is not None:
            try:
                _queue.put_nowait((job_id, int(cur), int(total), str(msg)))
            except Exception:
                pass

    if cancel_path and os.path.exists(cancel_path):  # cancelled while still queued
        return {"ok": False, "cancelled": True}
    try:
        return {"ok": True, "result": resolve(target)(**kwargs, progress=progress)}
    except Cancelled:
        return {"ok": False, "cancelled": True}
    except Exception as e:  # report, don't crash the pool
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()}


def ping() -> int:
    """Used to warm up the pool."""
    import pymupdf  # noqa: F401 - pre-import the heavy module
    return os.getpid()
