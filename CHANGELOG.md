# Changelog

All notable changes to Folio. Every version is tagged in git (`v0.1.0`, `v0.2.0`, ...).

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
