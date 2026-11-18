"""Protect: passwords & permissions, redaction (areas, text, search & patterns, pages), sanitizing."""
from __future__ import annotations

import pymupdf as fitz
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import QInputDialog, QMessageBox

from folio.core import protect as P
from folio.ui.tools import TOOLS, SelectTool


class RedactTool(SelectTool):
    """Drag over text to mark it, or drag a box anywhere (images, drawings, scans) to mark an area."""
    name = "redact"
    label = "Redact"

    def __init__(self, view):
        super().__init__(view)
        self._box = None  # (pno, start vpos)
        self._cur: QPointF | None = None

    def cursor(self, hit):
        if hit is not None and hit.inside:
            try:
                if self.view.page_text(hit.pno).is_over_text(hit.pt.x, hit.pt.y):
                    return Qt.IBeamCursor
            except Exception:
                pass
        return Qt.CrossCursor

    def press(self, ev, hit) -> bool:
        if hit is None or not hit.inside:
            return True
        over_text = False
        try:
            over_text = self.view.page_text(hit.pno).is_over_text(hit.pt.x, hit.pt.y)
        except Exception:
            pass
        if over_text and not ev.modifiers() & Qt.AltModifier:
            self._box = None
            super().press(ev, hit)
            self._link = None  # never follow links while redacting
            if self._mode == "pan":
                self._mode = None
            return True
        self.view.clear_selection()
        self._box = (hit.pno, ev.position())
        self._cur = ev.position()
        return True

    def move(self, ev, hit) -> None:
        if self._box is not None:
            if ev is not None:
                self._cur = ev.position()
                self.view.viewport().update()
            return
        super().move(ev, hit)

    def release(self, ev, hit) -> None:
        if self._box is not None:
            pno, v0 = self._box
            v1 = self._cur or v0
            self._box, self._cur = None, None
            self.view.viewport().update()
            if (v1 - v0).manhattanLength() < 4:
                return
            rect = self.view.view_rect_to_page(pno, QRectF(v0, v1).normalized())
            rect &= self.view.doc[pno].rect * self.view.doc[pno].derotation_matrix
            if not rect.is_empty:
                mark_rects(self.view, {pno: [rect]})
            return
        super().release(ev, hit)
        rects = self.view.selection_rects()
        if rects:
            mark_rects(self.view, rects)
            self.view.clear_selection()

    def paint(self, p) -> None:
        if self._box is None or self._cur is None:
            return
        p.save()
        p.setPen(QPen(QColor("#d92d20"), 1.5, Qt.DashLine))
        fill = QColor(0, 0, 0, 70)
        p.setBrush(fill)
        p.drawRect(QRectF(self._box[1], self._cur).normalized())
        p.restore()


TOOLS["redact"] = RedactTool


def mark_rects(view, by_page: dict[int, list]) -> int:
    """Add redaction marks (one undo step per call)."""
    total = sum(len(r) for r in by_page.values())
    if not total:
        return 0
    try:
        with view.pdfdoc.edit(f"Mark {total} area{'s' if total != 1 else ''} for redaction", kind="content",
                              pages=sorted(by_page)):
            for pno, rects in by_page.items():
                P.mark(view.doc[pno], rects)
    except Exception as e:
        view.message.emit(f"Could not mark for redaction: {e}")
        return 0
    return total


# ---------------------------------------------------------------- actions
def install(win) -> None:
    A = win.add_action
    A("protect_password", "Protect with Password…", lambda: _password(win), None, "lock-outline",
      category="Protect", keywords="encrypt security permissions restrict")
    A("protect_remove", "Remove Security", lambda: _remove_security(win), None, "lock-open-variant-outline",
      category="Protect", keywords="decrypt unlock password permissions")
    act = A("tool_redact", "Redact Text && Areas", lambda checked: checked and win.set_tool("redact"), "Shift+R",
            "marker-cancel", checkable=True, category="Protect", keywords="black out censor hide")
    win.tool_group.addAction(act)
    A("redact_find", "Find && Redact…", lambda: _find_redact(win), None, "file-find-outline", category="Protect",
      keywords="search patterns email phone credit card")
    A("redact_pages", "Redact Whole Pages…", lambda: _redact_pages(win), None, "file-cancel-outline",
      category="Protect")
    A("redact_apply", "Apply Redactions", lambda: _apply(win), None, "check-decagram-outline", category="Protect",
      keywords="permanently remove")
    A("redact_clear", "Remove All Redaction Marks", lambda: _clear_marks(win), None, "close-box-multiple-outline",
      category="Protect")
    A("sanitize", "Remove Hidden Information…", lambda: _sanitize(win), None, "broom", category="Protect",
      keywords="sanitize metadata scrub clean privacy")
    win.set_short_labels({"protect_password": "Password", "protect_remove": "Remove security",
                          "tool_redact": "Redact", "redact_find": "Find & redact", "redact_pages": "Redact pages",
                          "redact_apply": "Apply", "redact_clear": "Clear marks", "sanitize": "Sanitize"})
    a = win.actions
    win.ribbon.add_category("protect", "Protect")
    for key in ("protect_password", "protect_remove", None, "tool_redact", "redact_find", "redact_pages",
                "redact_apply", "redact_clear", None, "sanitize"):
        win.ribbon.add_tool("protect", a[key] if key else None)
    m = win.menus["tools"]
    sub = m.addMenu("&Protect")
    for key in ("protect_password", "protect_remove", None, "tool_redact", "redact_find", "redact_pages",
                "redact_apply", "redact_clear", None, "sanitize"):
        sub.addSeparator() if key is None else sub.addAction(a[key])
    win.home.add_tool(a["protect_password"], "Protect with a password, restrict printing or copying", "lock-outline")
    win.home.add_tool(a["redact_find"], "Permanently remove sensitive text and images", "marker-cancel")

    def setup(tab):
        tab.pdfdoc.add_listener(lambda kind, pages, t=tab: _doc_changed(win, t, kind))
        _update_banner(win, tab)
    win.tab_hooks.append(setup)


def _doc_changed(win, tab, kind: str) -> None:
    if kind in ("content", "reload", "structure"):
        _update_banner(win, tab)


def _update_banner(win, tab) -> None:
    try:
        n = P.pending_count(tab.pdfdoc.doc) if tab.pdfdoc.is_pdf and not tab.pdfdoc.doc.is_closed else 0
    except Exception:
        n = 0
    if n:
        tab.show_banner(f"{n} area{'s are' if n != 1 else ' is'} marked for redaction. The content is still in the "
                        f"file until you apply the redactions.",
                        [("Apply redactions", lambda: _apply(win, tab)), ("Remove marks", lambda: _clear_marks(win, tab))])
        tab._redact_banner = True
    elif getattr(tab, "_redact_banner", False):
        tab._redact_banner = False
        tab.hide_banner()


def _tab(win):
    tab = win.tab()
    if tab is None:
        return None
    if tab.in_organize():
        tab.set_organize_mode(False)
    return tab


def _password(win) -> None:
    from folio.ui.dialogs.protect import PasswordDialog, ask_owner_password
    tab = _tab(win)
    if tab is None:
        return
    pd = tab.pdfdoc
    if pd.restricted and not ask_owner_password(win, pd):
        return
    dlg = PasswordDialog(win)
    if dlg.exec():
        pd.ensure_pdf()
        pd.set_security(dlg.settings())
        s = pd.security
        what = "a password to open" if s.get("user_pw") else "restrictions"
        if s.get("user_pw") and s.get("permissions", -1) != P.ALL_PERMS and s.get("owner_pw") != s.get("user_pw"):
            what = "a password to open and restrictions"
        win.show_message(f"Protection with {what} will be applied when you save", 8000)


def _remove_security(win) -> None:
    from folio.ui.dialogs.protect import ask_owner_password
    tab = _tab(win)
    if tab is None:
        return
    pd = tab.pdfdoc
    has_pending = bool(pd.security and pd.security.get("encryption") not in (None, fitz.PDF_ENCRYPT_NONE))
    if not pd.encrypted_file and not has_pending:
        QMessageBox.information(win, "Remove security", "This document has no password or restrictions.")
        return
    if pd.restricted and not ask_owner_password(win, pd):
        return
    pd.set_security(P.remove_security())
    win.show_message("Passwords and restrictions will be removed when you save", 8000)


def _find_redact(win) -> None:
    from folio.ui.dialogs.protect import FindRedactDialog
    tab = _tab(win)
    if tab is None:
        return
    dlg = FindRedactDialog(tab.pdfdoc, tab.view.current_page, tab.selected_pages(), win)
    if tab.view.has_selection():
        text = tab.view.selected_text().strip()
        if text and "\n" not in text and len(text) < 80:
            dlg.query.setText(text)
    if dlg.exec():
        n = mark_rects(tab.view, dlg.chosen())
        win.show_message(f"Marked {n} area{'s' if n != 1 else ''} for redaction")


def _redact_pages(win) -> None:
    from folio.util import format_page_ranges, parse_page_ranges
    tab = _tab(win)
    if tab is None:
        return
    default = format_page_ranges(tab.selected_pages())
    spec, ok = QInputDialog.getText(win, "Redact whole pages", "Pages to black out completely (e.g. 2, 5-7):",
                                    text=default)
    if not ok:
        return
    try:
        pages = parse_page_ranges(spec, tab.pdfdoc.page_count)
    except Exception as e:
        QMessageBox.warning(win, "Redact pages", str(e))
        return
    doc = tab.pdfdoc.doc
    mark_rects(tab.view, {p: [doc[p].rect * doc[p].derotation_matrix] for p in pages})


def _apply(win, tab=None) -> None:
    from folio.ui.dialogs.protect import ApplyRedactionsDialog
    tab = tab or _tab(win)
    if tab is None:
        return
    n = P.pending_count(tab.pdfdoc.doc)
    if not n:
        QMessageBox.information(win, "Apply redactions", "Nothing is marked for redaction yet. Use Redact to mark "
                                                         "text or areas, or Find & Redact.")
        return
    dlg = ApplyRedactionsDialog(n, win)
    if not dlg.exec():
        return
    with tab.pdfdoc.edit("Apply redactions", kind="content"):
        P.apply(tab.pdfdoc.doc, **dlg.options())
        if dlg.sanitize.isChecked():
            P.sanitize(tab.pdfdoc.doc)
    win.show_message("Redactions applied - the marked content is gone. Save to keep the result.", 8000)


def _clear_marks(win, tab=None) -> None:
    tab = tab or _tab(win)
    if tab is None:
        return
    doc = tab.pdfdoc.doc
    if not P.pending_count(doc):
        return
    with tab.pdfdoc.edit("Remove redaction marks", kind="content"):
        for page in doc:
            for a in list(page.annots(types=[fitz.PDF_ANNOT_REDACT])):
                page.delete_annot(a)


def _sanitize(win) -> None:
    from folio.ui.dialogs.protect import SanitizeDialog
    tab = _tab(win)
    if tab is None:
        return
    dlg = SanitizeDialog(win)
    if dlg.exec():
        with tab.pdfdoc.edit("Remove hidden information", kind="content"):
            P.sanitize(tab.pdfdoc.doc, **dlg.options())
        win.show_message("Hidden information removed. Save to keep the result.", 6000)
