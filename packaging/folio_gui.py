"""Entry point of the frozen Windows app (Folio.exe, no console window)."""
import multiprocessing
import os
import sys


def _redirect_output() -> None:
    """A windowed exe has no stdout/stderr: give library prints somewhere to go and keep a small
    error log (%APPDATA%\\Folio\\folio.log) to help with bug reports."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        try:
            log_dir = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Folio")
            os.makedirs(log_dir, exist_ok=True)
            path = os.path.join(log_dir, "folio.log")
            if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
                os.replace(path, path + ".old")
            sys.stderr = open(path, "a", encoding="utf-8", buffering=1)
        except OSError:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")


if __name__ == "__main__":
    _redirect_output()
    multiprocessing.freeze_support()  # background workers (OCR, merge, convert...) re-run this exe
    from folio.app import main
    raise SystemExit(main())
