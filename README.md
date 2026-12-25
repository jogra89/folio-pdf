# Folio

**A fast PDF reader & editor for Windows** — built from scratch to cover the everyday features of
Acrobat Pro, with three priorities: **speed**, **excellent OCR**, and **merge / split / convert**.

> Status: **v1.3.0 — the best Greek and English OCR built in, nothing to download.** Viewer, organize/merge/split, OCR, convert/compress, comments,
> forms, Fill & Sign, edit, protect & redact, compare, measure. See [CHANGELOG.md](CHANGELOG.md).

## Install (Windows 10 / 11, 64-bit)

1. Download **`Folio-Setup-x.y.z.exe`** from the [Releases](../../releases) page.
2. Run it. It installs for your user account without administrator rights (or choose
   *Install for all users*).
3. Optional tasks during setup: desktop icon, **offer Folio for PDF files** (then pick Folio in
   *Settings → Apps → Default apps*; the last setup page can open that page for you), and the
   `folio-cli` command-line tool on your PATH.

Everything needed is included: the app and the best Greek (modern and polytonic) and English OCR models.
OCR works offline right after installation; there is nothing to download. Optional extras that Folio uses when present: [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki)
(OCR for other alphabets), Microsoft Office or LibreOffice (Office → PDF), Ghostscript (PDF/A, stronger
compression). Uninstall from *Settings → Apps*.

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

## Features

**Edit, protect, compare, measure (v0.6)**
- Edit lines of text in place (font, size and colour matched), add images and links, crop and trim pages.
- Watermarks, headers & footers, page numbers and Bates numbering with live preview — removable later.
- Passwords (AES-256) and permissions; redaction of text, areas, search results, patterns (e-mail,
  phone, card, IBAN, dates, ΑΦΜ/ΑΔΤ…) and whole pages; remove hidden information.
- Compare two versions word by word (list + highlighted copies + report); measure distances and areas
  to scale.

**Comments, forms, Fill & Sign (v0.5)**
- Highlight / underline / strike-through, notes, text boxes, pen, shapes, arrows, stamps; move, resize,
  restyle, edit and delete them; comments list in the sidebar.
- Fill forms by clicking (Tab to the next field), create form fields, reset, export/import data, flatten.
- Signatures and initials (draw, type, or image with background removal), ✓ ✗ ● marks, dates.

**Convert, create, compress (v0.4)**
- Export to Word, Excel, PowerPoint, images (PNG/JPEG/TIFF/WebP), text, HTML, Markdown, JSON, PDF/A;
  extract embedded images.
- Create PDFs from Office documents (via Microsoft Office or LibreOffice), web pages / HTML (via Edge),
  images, text and e-books — or from a clipboard image.
- Compress with presets (screen / balanced / print / lossless), optional Ghostscript pass, never bigger.

**OCR — Recognize Text (v0.3)**
- **Folio AI** (default, built in): finds the text with PP-OCRv6, reads it with
  [Greek OCR v0.11](https://huggingface.co/fffoivos/greek-ocr) (modern and polytonic Greek, English, mixed text)
  and lets PP-OCRv6 check Latin words, codes and symbols. Offline, on the processor, 1 to 2 GB of memory per page.
  Also Tesseract (other alphabets), built-in Tesseract, Windows OCR (fastest).
- Clean-up before recognition: background/shadow removal, denoise, deskew, orientation fix.
- Invisible, exactly placed text layer (any script) → scans become searchable and selectable.
- Several pages at once, as many as the cores and free memory allow; skips pages that already have text; batch OCR; copy text from an area.
- Wrong characters, Folio AI (`python tests/ocr_bench.py neural`, 7 kinds of documents, Greek, English and mixed):

| | clean | noisy | 150 dpi | heavy JPEG | blurred | shadow | skewed | phone photo | real scans* |
|---|---|---|---|---|---|---|---|---|---|
| v1.3.0 | 0.00 % | 0.01 % | 0.00 % | 0.01 % | 0.04 % | 0.00 % | 0.01 % | 0.00 % | **0.55 %** |
| v1.2.1 | 0.10 % | 0.33 % | 0.12 % | 0.51 % | 0.18 % | 0.12 % | 0.11 % | 0.35 % | 9.47 % |

  \* 582 lines of scanned Greek print (gazettes, books, polytonic) from the test set published with the Greek model.
- The other engines on a simpler test (`python tests/ocr_eval.py`):

| Engine | clean | noisy | skewed | shaded | 150 dpi | upside-down |
|---|---|---|---|---|---|---|
| Tesseract (CLI) | 0.0 % | 0.0 % | 0.0 % | 0.0 % | 0.4 % | 0.0 % |
| Built-in Tesseract | 0.0 % | 0.0 % | 0.0 % | 0.0 % | 0.0 % | 0.0 % |
| Windows OCR | 0.5 % | 0.5 % | 0.1 % | 0.5 % | 0.4 % | 0.1 % |

**Organize, merge, split (v0.2)**
- Organize Pages grid: drag & drop reorder, drag pages between documents, drop files to insert,
  rotate, delete, insert (files or blank pages), extract, duplicate, reverse, replace — all undoable.
- Combine files (PDF, images, XPS, EPUB…) with per-file page ranges, bookmark options, duplex padding.
- Split by every N pages, page ranges, bookmarks, file size, blank separator pages, odd/even, single pages.
- Heavy jobs run in background worker processes: the window never freezes; progress + cancel.

**Viewer (v0.1)**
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
| v1.0 | Windows 11 installer (`Folio-Setup-x.y.z.exe` on GitHub Releases) |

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
python -m folio merge a.pdf "b.pdf::1-3,7" scan.jpg -o combined.pdf
python -m folio split book.pdf --bookmarks 1 -o chapters
python -m folio split scans.pdf --blank            # split a scan batch at blank separator sheets
python -m folio rotate doc.pdf 90 --pages 2-4
python -m folio extract doc.pdf --pages 5-9 -o part.pdf
python -m folio ocr scan.pdf -o searchable.pdf -l ell+eng
python -m folio ocr --list-engines
python -m folio convert report.pdf -o report.docx          # also .xlsx .pptx .png .txt .html .md .json
python -m folio convert report.pdf -o archive.pdf --to pdfa
python -m folio create letter.docx photo.jpg https://example.com -o bundle.pdf
python -m folio compress big.pdf -o small.pdf --preset ebook
python -m folio protect report.pdf -o locked.pdf --open-password s3cret --permissions-password 0wner --allow print
python -m folio redact contract.pdf -o public.pdf --pattern email --pattern phone --text "Project X"
python -m folio watermark draft.pdf --text "DRAFT" --opacity 0.2
python -m folio number exhibits.pdf --bates-prefix ACME- --position bottom-right
python -m folio compare v1.pdf v2.pdf --report changes.txt --marked compared
```

> OCR from source: Folio AI looks for its three models in `packaging\build\ocr_models`. `packaging\make_assets.py`
> fetches PP-OCRv6; the Greek model is made once from the published weights with `packaging\convert_greek_ocr.py`
> (its first lines say how). The installer contains all of them. Credits and licence:
> [OCR-MODELS-LICENSE.txt](packaging/OCR-MODELS-LICENSE.txt).

## Building the installer

```powershell
winget install JRSoftware.InnoSetup                     # once
.\packaging\build.ps1 -Python .\venv\Scripts\python.exe -WorkDir C:\fb
# -> packaging\output\Folio-Setup-<version>.exe
```

`build.ps1` makes the icon and version resource, bundles the English + Greek OCR models, freezes the
app with PyInstaller (`Folio.exe` + `folio-cli.exe` in one folder) and compiles `packaging\folio.iss`
with Inno Setup. Keep `-WorkDir` short (Windows path-length limit).

```powershell
.\packaging\test_installer.ps1 -Setup .\packaging\output\Folio-Setup-1.0.0.exe -Python .\venv\Scripts\python.exe
.\packaging\publish.ps1      # push main + all version tags, attach the installer to the GitHub Release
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
