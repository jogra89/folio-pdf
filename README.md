# Folio

**A fast PDF reader & editor for Windows** — built from scratch to cover the everyday features of
Acrobat Pro, with three priorities: **speed**, **excellent OCR**, and **merge / split / convert**.

> Status: **v0.1.0 — fast viewer core.** See [CHANGELOG.md](CHANGELOG.md) and the roadmap below.

## Why it's fast

- MuPDF rendering engine (the engine behind SumatraPDF).
- Only visible pages are rendered, nearest to the centre first, one page per event-loop tick, so
  scrolling and typing never freeze; neighbouring pages are prefetched when idle.
- Zooming re-uses cached display lists (no re-parsing) and shows scaled pixmaps instantly while
  the gesture is still running.
- Huge pages / high zoom are rendered as tiles of the visible area only.
- Heavy features (OCR, conversion) load lazily, so start-up stays quick.

Measured on the development machine (1,500-page text PDF):

| Operation | Time |
|---|---|
| Open 1,500-page document | ~165 ms |
| First visible page rendered | ~50 ms |
| Jump to page 751 | ~10 ms |
| Scroll step (incl. repaint) | ~2 ms |
| Zoom to 400 % (tiled) | ~15 ms |

## Features (v0.1)

- Tabs, home screen with recent files, drag & drop, remembers the last position of every file.
- Continuous / two-page / cover / single-page layouts; fit width, fit page, free zoom
  (Ctrl+wheel, pinch, marquee); rotate view; night and sepia reading modes; presentation mode.
- Text selection (word / line / column), copy, snapshot tool, links with back/forward.
- Search that never blocks the UI: case- **and accent-insensitive** (Greek-friendly), whole words,
  regex; find bar and full results list.
- Thumbnails, bookmarks, document properties, printing.
- Light and dark themes, command palette (**Ctrl+K**), shortcuts list (**F1**).
- Opens PDF, XPS, EPUB, MOBI, FB2, CBZ, SVG and images (converted to PDF on first edit).

## Roadmap

| Version | Scope |
|---|---|
| v0.2 | Organize pages (drag & drop reorder, rotate, delete, insert, extract, replace), merge, split |
| v0.3 | OCR: multi-engine (Tesseract best models, Windows OCR), image clean-up, searchable PDFs, batch |
| v0.4 | Convert to Word / Excel / PowerPoint / images / text / HTML / Markdown; create PDF from Office, images, HTML; compress |
| v0.5 | Comments & markup, forms (fill + create), Fill & Sign |
| v0.6 | Edit text & images, redaction, passwords & permissions, watermark, header/footer, Bates, compare, measure |
| v1.0 | Windows installer / portable build |

## Running from source

```powershell
py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m folio            # start the app
.\venv\Scripts\python.exe -m folio file.pdf   # open a file
```

> Keep the virtual environment on a short path (e.g. `C:\dev\folio\venv`): Windows cannot load
> Qt's plugin DLLs from paths longer than 260 characters.

## Command line

```powershell
python -m folio info document.pdf
python -m folio text document.pdf --pages 1-5 -o out.txt
```

## Tests

```powershell
python -m pytest -q          # core logic
python tests\ui_smoke.py     # offscreen UI smoke test + timings (screenshots in tests\_out)
```

## Architecture

```
folio/
  core/        Qt-free logic (document model, text model, search, ...) - shared by GUI, CLI, workers
  ui/          Qt widgets: page view, sidebar, tabs, dialogs; ui/features/* plug in tool sets
  cli.py       command-line interface
  app.py       entry point (single instance, theme, main window)
```

## License

GNU AGPL v3 (because PyMuPDF/MuPDF is AGPL). See [LICENSE](LICENSE).
