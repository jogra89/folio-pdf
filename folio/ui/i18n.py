"""Interface language. English texts stay in the code; this module swaps them on screen.

Qt's setters are wrapped and every widget is checked once when it first appears, so features need no
translation calls. Only exact interface texts are replaced - never file names or document text.
"""
from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QLocale, QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QDockWidget, QFileDialog, QGroupBox, QInputDialog, QLabel,
                               QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QStatusBar, QTabBar, QTabWidget,
                               QTreeWidget, QWidget)

LANGUAGES = [("system", "System language"), ("en", "English"), ("el", "Ελληνικά")]
_table: dict[str, str] = {}
_lang = "en"


def _key(s: str) -> str:
    return " ".join(s.replace("&", "").split()).rstrip("…:. ").lower()


def effective(setting: str | None) -> str:
    if setting in ("en", "el"):
        return setting
    return "el" if QLocale.system().language() == QLocale.Language.Greek else "en"


def language() -> str:
    return _lang


_TIP = re.compile(r"^(.*?)(\s+\([^()]*\))$")


def tr(s):
    """Greek text for an English interface text (unchanged when unknown)."""
    if not _table or not isinstance(s, str) or not s or len(s) > 160:
        return s
    hit = _table.get(_key(s))
    if hit is None:
        m = _TIP.match(s)                       # tooltips: "Zoom In  (Ctrl+=)"
        if m and _key(m.group(1)) in _table:
            return tr(m.group(1)) + m.group(2)
        m = re.match(r"^&(Undo|Redo) (.+)$", s)
        if m:
            return f"{_table[_key(m.group(1))]}: {tr(m.group(2))}"
        return s
    lead = s[: len(s) - len(s.lstrip())]
    body = s.strip()
    tail = "".join(re.findall(r"[…:. ]+$", body))
    out = hit if hit.endswith((")", "!", ";")) or not tail else hit + tail
    if "&&" in s or "&" in hit:
        out = out.replace("&", "&&")
    return lead + out


def _wrap(cls, name: str, args=(0,)) -> None:
    orig = getattr(cls, name)

    def call(self, *a, **kw):
        a = [tr(x) if i in args else x for i, x in enumerate(a)]
        return orig(self, *a, **kw)
    setattr(cls, name, call)


class _Polisher(QObject):
    """Translates the texts a widget was created with, the first time it is shown."""

    def eventFilter(self, obj, ev) -> bool:
        if ev.type() == QEvent.Type.Polish and isinstance(obj, QWidget) and not obj.property("_tr"):
            obj.setProperty("_tr", True)
            translate(obj)
        return False


def translate(w) -> None:
    try:
        if isinstance(w, QLabel):
            t = w.text()
            if t and tr(t) != t:
                w.setText(t)
        elif isinstance(w, QAbstractButton):
            t = w.text()
            if t and tr(t) != t:
                w.setText(t)
        elif isinstance(w, QGroupBox):
            w.setTitle(w.title())
        elif isinstance(w, (QLineEdit, QPlainTextEdit)):
            w.setPlaceholderText(w.placeholderText())
        elif isinstance(w, QComboBox):
            if not w.isEditable():
                for i in range(w.count()):
                    t = w.itemText(i)
                    if tr(t) != t:
                        w.setItemText(i, tr(t))
        elif isinstance(w, QTabBar):
            for i in range(w.count()):
                if tr(w.tabText(i)) != w.tabText(i):
                    w.setTabText(i, tr(w.tabText(i)))
        elif isinstance(w, QTreeWidget):
            h = w.headerItem()
            for c in range(w.columnCount()):
                h.setText(c, tr(h.text(c)))
        elif isinstance(w, QMenu):
            if w.title():
                w.setTitle(w.title())
        if w.toolTip():
            w.setToolTip(w.toolTip())
        if w.isWindow() and w.windowTitle():
            w.setWindowTitle(w.windowTitle())
    except RuntimeError:
        pass


def translate_actions(win) -> None:
    """Menu and tool bar commands (they are not widgets)."""
    for a in win.findChildren(QAction):
        short = a.iconText()
        if a.text():
            a.setText(tr(a.text()))
        if short:
            a.setIconText(tr(short))
        if a.toolTip():
            a.setToolTip(tr(a.toolTip()))
    for m in win.findChildren(QMenu):
        translate(m)


def install(app, setting: str | None) -> str:
    """Switch the interface language (call once, before the main window is created)."""
    global _lang
    _lang = effective(setting)
    if _lang != "el" or _table:
        return _lang
    from folio.ui.i18n_el import TEXT
    for line in TEXT.strip().splitlines():
        en, sep, el = line.partition("=")
        if sep:
            _table[_key(en)] = el.strip()
    for cls, name, args in ((QLabel, "setText", (0,)), (QAbstractButton, "setText", (0,)), (QGroupBox, "setTitle", (0,)),
                            (QLineEdit, "setPlaceholderText", (0,)), (QPlainTextEdit, "setPlaceholderText", (0,)),
                            (QWidget, "setWindowTitle", (0,)), (QWidget, "setToolTip", (0,)),
                            (QMenu, "setTitle", (0,)), (QTabWidget, "addTab", (1, 2)), (QDockWidget, "setWindowTitle", (0,)),
                            (QAction, "setText", (0,)), (QAction, "setToolTip", (0,)), (QAction, "setIconText", (0,)),
                            (QStatusBar, "showMessage", (0,))):
        _wrap(cls, name, args)
    for name in ("question", "information", "warning", "critical"):
        orig = getattr(QMessageBox, name)
        setattr(QMessageBox, name, staticmethod(lambda p, t, x, *a, _o=orig, **kw: _o(p, tr(t), tr(x), *a, **kw)))
    for name in ("getText", "getInt", "getMultiLineText", "getDouble"):
        orig = getattr(QInputDialog, name)
        setattr(QInputDialog, name, staticmethod(lambda p, t, x, *a, _o=orig, **kw: _o(p, tr(t), tr(x), *a, **kw)))
    orig_item = QInputDialog.getItem

    def get_item(p, t, x, items, *a, **kw):
        shown = [tr(i) for i in items]
        got, ok = orig_item(p, tr(t), tr(x), shown, *a, **kw)
        return (items[shown.index(got)] if got in shown else got), ok
    QInputDialog.getItem = staticmethod(get_item)
    for name in ("getOpenFileName", "getOpenFileNames", "getSaveFileName", "getExistingDirectory"):
        orig = getattr(QFileDialog, name)
        setattr(QFileDialog, name, staticmethod(lambda p=None, t="", *a, _o=orig, **kw: _o(p, tr(t), *a, **kw)))
    app._folio_polisher = _Polisher(app)
    app.installEventFilter(app._folio_polisher)
    return _lang
