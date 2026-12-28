# Changelog

All notable changes to Folio. Every version is tagged in git (`v0.1.0`, `v0.2.0`, ...).

## v1.3.1 — Faster opening and print preview

- Fixed stacks of small blank windows during startup and when first opening Tools.
- Reduced startup work and sped up the layout of long PDFs.
- Added an in-app print preview. Ctrl+P shows the sheet, and changing printer settings updates the preview
  before you confirm the print job.

## v1.3.0 — The best Greek and English OCR, built in

- **New Greek reader** inside Folio AI: Greek OCR v0.11, trained on real scans, for modern **and polytonic** Greek,
  English and mixed text. It reads whole lines; PP-OCRv6 checks the words where it can help (Latin words, codes,
  e-mail addresses, symbols). Wrong characters on 582 real scanned Greek lines (government gazettes, books,
  polytonic prints): **9.5 % before, 0.55 % now**. On the 56-page benchmark: 0.23 % before, 0.01 % now
  (`python tests/ocr_bench.py neural`).
- **Nothing to download**: all models are part of the installer and OCR works offline from the first start. The
  "download models" button and choices are gone from the OCR window. Greek and English are both switched on from the
  start (plus the languages set up in Windows).
- **One click**: "Recognize text" in the bar above a scanned document starts at once; "Options…" opens the window.
- **Safe for normal PCs**: before, long scans started one worker per processor thread, each needing 2.6 GB of memory
  or more. Now Folio plans the pages read side by side by cores and free memory (1 to 2 GB each), and gives the
  memory back a minute after the last page.
- **Selecting text on scans is more exact**: word boxes now end where the printed word ends (98 % of the words sit
  exactly in place, before 85 %).
- **Batch OCR works for files on any drive** (before, it failed when the PDFs were not on the drive of the Windows
  temp folder).
- Tiny print and large sheets (A3) are searched at a higher resolution automatically.
- **Clearer windows**: the OCR windows fit on small laptop screens, empty tick boxes are easy to see, drop-down
  lists show their arrow, and the remaining English texts of the OCR feature are translated in the Greek interface.

## v1.2.1 — Second pass: fixes

- **Redaction marks are safe**: editing a line or paragraph (or removing an OCR layer) no longer applies marks
  that are still waiting on the same page. Links under edited text are kept too.
- **Signature report** tells apart: valid, not changed but signer not confirmed, changed after signing, not valid.
  Only Windows' trusted authorities count as trusted.
- **Signing** keeps the password of a protected PDF, accepts "%" in the reason, and never overwrites an open file.
- **Photos keep their quality and size** when moved (before: a 0.4 MB photo became 11 MB), and moving an image in
  a long scan is instant.
- **Edited paragraphs** keep their centred, right-aligned or justified layout.
- **Visual compare** recognises added and removed pages, shows comments and form fields, and handles Greek names.
- **Read Aloud** stops when its tab is closed and says so when Windows has no Greek voice.
- **Greek interface** completed, including messages with changing parts.
- **OCR languages** start with every language set up in Windows (so Greek is on from the start), also in
  `folio-cli ocr`.
- **Batch Actions** no longer removes the protection of PDFs that are locked against changes.
- **Safety**: helper programs are never started from the PDF's own folder; copies made for e-mail and scans are
  cleaned from the temp folder; Folio restarts by itself after an update.

## v1.2.0 — Greek, signatures, scan, share, read aloud

- **Greek interface** (View → Language; follows Windows by default).
- **Certificate signatures**: sign with a .pfx / .p12 digital ID (visible stamp, Greek names), create your own
  ID, and check signed PDFs: content changed? anything added later? signer confirmed by Windows?
- **Edit paragraphs**: click a paragraph, change it, and the text re-flows. **Move, resize and delete images.**
- **Scan from a scanner** straight into a PDF, with OCR afterwards. **Send by e-mail.**
- **Read Aloud** with the Windows voices (a Greek voice for Greek text); the sentence being read is marked.
- **Action Wizard**: OCR, compress, watermark, number, clean, protect and export many files at once.
- **Visual compare**: two versions side by side with a red frame around everything that looks different.
- **Updates**: Folio looks for a newer version once a day; the installer is checked against its SHA-256.

## v1.1.0 — Folio AI OCR and a new look

- **Folio AI**, a new OCR engine and the default. A neural text finder plus separate Greek and Latin readers
  that check each other word by word, so Greek Α and Latin A never get mixed up (search works). On the new
  56-page benchmark (`tests/ocr_bench.py`: clean, noisy, 150 dpi, heavy JPEG, blur, shadow, skew, phone photo)
  it keeps about the same low error on every kind of scan, where Tesseract rises to 10 % on poor scans.
  Offline, CPU only, word positions for search; models are bundled in the installer. Tesseract remains for
  other alphabets.
- **New layout**: Home and Tools tabs, a Tools page with every tool in groups and a search box, a tool list on
  the right of every document (choose its tools, hide it with Shift+F4), one tool bar per opened tool.
- **New logo** and purple accent colour.

## v1.0.0 — Windows installer

- **`Folio-Setup-1.0.0.exe`**: a standard Windows 10/11 (64-bit) installer. Installs per user without
  administrator rights (or for all users), Start-menu entry, optional desktop icon, uninstaller in
  *Settings → Apps*, upgrades in place (closes a running Folio first).
- Registers Folio for PDF files ("Open with" and *Default apps*; the last setup page can open the
  Default-apps settings), and "Folio" in the Run dialog; optional `folio-cli` on the PATH.
- Self-contained: Python, Qt, MuPDF and all libraries are inside; English and Greek *best* OCR models
  are bundled, so OCR works offline right after installation (more languages: Recognize Text dialog →
  *Download best models*, or install Tesseract).
- Two executables: `Folio.exe` (the app; background work such as OCR runs in worker processes of the
  same exe) and `folio-cli.exe` (all command-line verbs, for scripts).
- Errors of the windowed app are logged to `%APPDATA%\Folio\folio.log`.
- Build pipeline: `packaging\build.ps1` (assets → PyInstaller → Inno Setup) and
  `packaging\test_frozen.py`, which tests the built executables in a clean environment.
- Fixed: OCR with the Tesseract program found no words once *best* models had been downloaded (the
  models folder has no `configs\tsv`; Folio now asks for TSV output directly).

## v0.6.0 — Edit & Protect

- **Edit text** in place: click a line, type, Enter. The new text keeps the line's position, size, colour
  and a matching font (sans/serif/mono, bold); Greek and other scripts work too.
- **Add images** (click or drag the area; upright on rotated pages), **add links** (web address or page,
  drag a box or click a line of text), **remove links**, **crop pages** with a drawn box (any page range)
  and **trim white margins** automatically.
- **Watermarks** (text or image, font, size, colour, rotation, opacity, centre / top / bottom / tiled,
  in front of or behind the content), **headers & footers** with tokens (page, total, label, date, file
  name), **page numbers** and **Bates numbering** (prefix, start, digits, suffix, skip cover) — all with a
  live preview, all placed in their own layer so they can be removed again.
- **Protect with password**: AES-256, a password to open and/or a permissions password restricting
  printing, copying, editing, commenting, form filling and page assembly. Removing or changing the
  security of a restricted file asks for its permissions password. Applied when saving.
- **Redaction**: mark text (drag over it) or areas (drag a box), *Find & Redact* words, phrases, regular
  expressions and built-in patterns (e-mail, phone, credit card, IBAN, dates, Greek ΑΦΜ / ΑΔΤ, web
  addresses) with a reviewable list of matches, redact whole pages, then **apply** to remove the text,
  image pixels and drawings underneath for good. A banner shows pending marks.
- **Remove hidden information** (sanitize): metadata, JavaScript, attachments, thumbnails, and
  optionally comments, links, form data and invisible text.
- **Compare files**: word-by-word comparison of two versions (open documents or files) in a background
  process, list of changes with similarity, highlighted copies of both versions, text report.
- **Measure** distances and areas/perimeters with a drawing scale (e.g. 1 cm = 2 m); results go to the
  clipboard and can be kept as comments on the page.
- **Document properties** are now editable (title, author, subject, keywords).
- New ribbon tabs **Edit**, **Protect** and **Review**; Home-screen cards for Edit, Protect, Redact
  and Compare.
- Command line: `protect`, `unprotect`, `redact`, `watermark`, `number`, `compare`. Editing commands
  now keep the password protection of protected inputs and can overwrite their input file.
- PyMuPDF is pinned to 1.27.2.3: PyMuPDF 2.0/2.1 (MuPDF 1.28) shift the text that follows a
  redaction by one character width (covered by a regression test).
- Fixed: text written with Windows TrueType fonts copied as no-break spaces / soft hyphens; new links
  only appeared after reopening the page.

## v0.5.0 — Comments, forms, Fill & Sign

- **Comment** tools: highlight / underline / strike-through / squiggly (drag over text, or right-click a
  selection), sticky notes, text boxes typed in place (any script, e.g. Greek), freehand pen (smoothed),
  rectangle, ellipse, line, arrow (Shift constrains), 14 standard stamps.
- **Select annotations**: click to select, drag to move, drag corners to resize, Delete to remove,
  double-click to edit text; colour / line width / opacity / text size menus restyle the selection or
  set defaults for new comments. Everything is undoable.
- **Comments panel** in the sidebar: all comments grouped by page with author/date/text, filter,
  click to jump, delete one or all.
- **Fill & Sign**: add text anywhere, ✓ ✗ ● marks, today's date, signatures and initials (draw with
  smoothing, type in a handwriting font, or import a photo/scan with automatic background removal),
  saved signatures for reuse, flatten comments & signatures into the page.
- **Forms**: click fields to fill them in place (text, multi-line, dropdowns, lists, checkboxes, radio
  buttons, signature fields; Tab moves to the next field), highlight fields, create fields (text,
  checkbox, radio group, dropdown, list, signature), reset, export/import data as JSON, flatten.

## v0.4.0 — Convert, create, compress

- **Export** (background jobs, page ranges): Word (layout-preserving, pdf2docx), Excel (tables → sheets,
  real numbers, optional surrounding text), PowerPoint (one slide per page, editable text boxes over a
  text-free background), images (PNG/JPEG/TIFF multi-page/WebP, DPI, quality, grayscale), plain text,
  HTML, Markdown (layout analysis), JSON (text with fonts and positions), PDF/A-2b (Ghostscript), and
  extraction of embedded images at original quality.
- **Create PDF** from Word/Excel/PowerPoint/OpenDocument (Microsoft Office for best fidelity, LibreOffice
  fallback), web pages and HTML (Microsoft Edge headless), images (JPEGs embedded untouched, EXIF
  rotation, paper size and margins), text, XPS/EPUB/MOBI/FB2/CBZ/SVG; combine into one PDF or one PDF per
  file; create from a clipboard image. "Combine files" now accepts all of these too.
- **Compress**: presets (screen 96 dpi, balanced 150 dpi, print 300 dpi, lossless) with image
  downsampling/recompression, font subsetting, duplicate-object removal and object streams; optional
  grayscale and metadata removal; "automatic" also tries Ghostscript for documents without forms and keeps
  the smaller result; never makes a file bigger; replaces the open document (undoable) or saves a copy.
- Exported text never contains no-break spaces from badly encoded PDFs; table cells are read in proper
  reading order.
- CLI: `folio convert`, `folio create`, `folio compress`.

## v0.3.0 — OCR (Recognize Text)

- Three engines: **Tesseract** (most accurate, word confidences, orientation detection),
  **built-in Tesseract** via MuPDF (works with only language files — no installation), and
  **Windows OCR** (fastest). "Automatic" picks the best available.
- Image clean-up before recognition: background/shadow normalisation, denoising, deskew
  (projection-profile search with a local threshold, robust to shading and noise), automatic
  orientation fix for sideways/upside-down scans (sets the page rotation), resolution chosen from the
  scan's own DPI.
- Script consistency fix: look-alike characters are mapped to the word's script (µ→μ, Latin H→Greek Η
  inside Greek words…) so recognised Greek/Cyrillic text is searchable.
- Windows OCR re-runs with the matching recogniser when a page is written in another selected language.
- Invisible text layer with a glyph-less CID font (same technique as Tesseract/OCRmyPDF): exact word
  placement (handles rotated pages, crop boxes and deskew), any script, selectable and searchable;
  previous OCR layers can be replaced ("redo") or removed.
- Pages are processed in parallel on all CPU cores; pages that already contain text are skipped
  (or OCR everything / redo old OCR).
- Recognize Text dialog (languages with filter, engine, models, options), "Make this document
  searchable" (undoable) or save as new file; batch OCR of many files/folders; "Copy text from area"
  tool (drag a rectangle → recognised text on the clipboard); banner on scanned documents.
- Optional download of Tesseract "best" models for selected languages.
- Measured accuracy on synthetic English + Greek scans (clean, noisy, skewed 2.5°, shaded,
  150 dpi, upside-down): character error rate 0.0–0.4 % with every engine (`tests/ocr_eval.py`).
- CLI: `folio ocr in.pdf -o out.pdf -l ell+eng [--engine --mode --dpi --pages --jobs]`,
  `folio ocr --list-engines`.

## v0.2.0 — Organize, merge, split

- **Organize Pages** view (Ctrl+Shift+O): large thumbnail grid with adjustable size; drag & drop to
  reorder, drag pages between open documents, drop files to insert them at that position,
  Delete key, context menu, double-click to open a page.
- Page operations (all undoable, selection kept): rotate left/right or by dialog (range, portrait or
  landscape only), delete, insert pages from any file (PDF, images, XPS, EPUB…) or blank pages
  (paper sizes), extract (one file or one file per page, optionally delete afterwards),
  duplicate, reverse order, replace pages. Bookmarks and links follow moved pages; bookmarks of
  deleted pages are removed.
- **Combine files**: ordered list with drag & drop, per-file page ranges, password prompts,
  current (unsaved) state of open documents, bookmark options (one per file and/or original
  outlines), blank page between files, start each file on an odd page for duplex printing.
- **Split document** with live preview: every N pages, page-range groups, bookmarks (any level,
  titles become file names), maximum file size, blank separator pages (scan batches), odd/even,
  single pages; file-name pattern tokens.
- Background job system: heavy work runs in a warm pool of worker processes (UI never freezes),
  with progress, cancellation and clear errors (e.g. output file locked by another program).
- CLI: `folio merge`, `folio split`, `folio rotate`, `folio delete`, `folio extract`.

## v0.1.0 — Fast viewer core

- New document model on PyMuPDF/MuPDF: small/medium files are read into RAM (the file is never
  locked), large files are memory-mapped; snapshot-based undo/redo with automatic rollback when an
  edit fails; encryption is always preserved on save.
- Fast page view: renders only visible pages (nearest first) one per event-loop tick, prefetches
  neighbours, re-rasterises from cached display lists on zoom, scales cached pixmaps instantly while
  zooming, renders 1024 px tiles at very high zoom, keeps old pixmaps as placeholders after edits.
- Layouts: continuous, two-page, two-page with cover, single page; fit width / fit page / free zoom
  (Ctrl+wheel, pinch, marquee zoom); rotate view; night (dark pages) and sepia reading modes.
- Text selection (drag, double-click word, triple-click line, Shift+click extend, Alt+drag column)
  with copy; snapshot tool (copy an area as an image); clickable internal/external links with
  back/forward history.
- Search: incremental (never blocks the UI), case- and accent-insensitive by default (works for
  Greek), whole words, regular expressions, phrases across line breaks; find bar + results panel.
- Sidebar: lazy thumbnails, bookmarks (outline), search results.
- Tabs, home screen with recent files, drag & drop, single instance (files opened from Explorer go
  to the running window), auto-reload when the file changes on disk, remembered position per file.
- Printing, document properties (metadata, security, fonts), presentation mode, full screen,
  light/dark themes, command palette (Ctrl+K), keyboard shortcuts list (F1).
- CLI: `folio info`, `folio text`.
