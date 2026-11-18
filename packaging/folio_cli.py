"""Entry point of the frozen command-line tool (folio-cli.exe, console)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()  # `folio-cli ocr` runs pages in parallel worker processes
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from folio.cli import main
    raise SystemExit(main())
