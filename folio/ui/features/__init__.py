"""Feature modules. Each exposes ``install(win)`` which adds actions, menus and ribbon tools.

Keeping features in separate modules keeps the main window small and lets heavy
dependencies (OCR, conversion...) load lazily, which keeps start-up fast.
"""
from __future__ import annotations

import importlib

FEATURE_MODULES: list[str] = ["organize", "ocr", "convert", "editpdf", "comment", "forms", "protect", "review", "extras"]


def install_all(win) -> None:
    for name in FEATURE_MODULES:
        mod = importlib.import_module(f"folio.ui.features.{name}")
        mod.install(win)
