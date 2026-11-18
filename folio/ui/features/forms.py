"""Forms: fill fields in place, create fields, reset, export/import data, flatten."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import QComboBox, QFileDialog, QInputDialog, QLineEdit, QMessageBox, QPlainTextEdit

from folio.core import forms as F
from folio.ui import annot_tools as T
from folio.ui import theme
from folio.ui.tools import TOOLS

DEFAULT_SIZE = {"text": (170, 22), "checkbox": (14, 14), "radio": (14, 14), "combo": (150, 22),
                "list": (150, 70), "signature": (180, 50)}


class FieldTool(T._DragTool):
    """Drag (or click) to add a form field."""

    def __init__(self, view, kind: str):
        super().__init__(view)
        self.kind = kind
        self.name = f"field_{kind}"
        self.label = f"{kind.capitalize()} field"

    def paint(self, p) -> None:
        if self._start and self._cur:
            from PySide6.QtGui import QColor, QPen
            p.save()
            p.setPen(QPen(QColor(theme.colors()["accent"]), 1.2, Qt.DashLine))
            p.drawRect(QRectF(self._start[2], self._cur).normalized())
            p.restore()

    def finish(self, pno, p0, p1, is_click) -> None:
        w, h = DEFAULT_SIZE[self.kind]
        rect = fitz.Rect(p0.x, p0.y, p0.x + w, p0.y + h) if is_click else fitz.Rect(p0, p1).normalize()
        if rect.width < 6 or rect.height < 6:
            return
        view = self.view
        base = {"text": "Text", "checkbox": "Check", "radio": "Choice", "combo": "Dropdown", "list": "List",
                "signature": "Signature"}[self.kind]
        default = F.unique_name(view.doc, base)
        label = "Group name (buttons with the same group work together):" if self.kind == "radio" else "Field name:"
        name, ok = QInputDialog.getText(view, "New form field", label, text=default if self.kind != "radio" else "Group1")
        if not ok or not name.strip():
            return
        choices = None
        if self.kind in ("combo", "list"):
            items, ok = QInputDialog.getText(view, "Choices", "Choices (separated by commas):",
                                             text="Option 1, Option 2, Option 3")
            if not ok:
                return
            choices = [c.strip() for c in items.split(",") if c.strip()]
        kw = {"group": name.strip()} if self.kind == "radio" else {"name": name.strip()}
        T._edit(view, "Add form field", pno, lambda page: F.add_field(page, self.kind, rect, choices=choices, **kw))


for _k in DEFAULT_SIZE:
    TOOLS[f"field_{_k}"] = (lambda k: (lambda v: FieldTool(v, k)))(_k)


# ---------------------------------------------------------------- filling
class _FieldEditor:
    """Inline editor for one text/choice field; Tab moves to the next field."""

    def __init__(self, view, pno: int, widget):
        self.view, self.pno = view, pno
        self.xref, self.ftype, self.rect, self.name = widget
        page = view.doc[pno]
        w = F.find_widget(page, self.xref)
        vr = view.page_rect_to_view(pno, self.rect)
        fs = max(9, min(28, int(vr.height() * 0.55)))
        self.done = False
        if self.ftype in (fitz.PDF_WIDGET_TYPE_COMBOBOX, fitz.PDF_WIDGET_TYPE_LISTBOX):
            ed = QComboBox(view.viewport())
            ed.addItems([c if isinstance(c, str) else c[-1] for c in (w.choice_values or [])])
            ed.setEditable(bool(w.field_flags & fitz.PDF_CH_FIELD_IS_EDIT))
            if w.field_value:
                ed.setCurrentText(str(w.field_value))
            ed.activated.connect(lambda _i: self.commit(ed.currentText()))
            self.editor = ed
            ed.setGeometry(vr.toRect())
            ed.show()
            ed.showPopup()
            return
        multiline = bool(w.field_flags & fitz.PDF_TX_FIELD_IS_MULTILINE)
        ed = _MultiLine(self) if multiline else _SingleLine(self)
        ed.setStyleSheet(f"background: white; color: black; border: 2px solid {theme.colors()['accent']}; "
                         f"font-size: {fs}px; padding: 0 2px;")
        if multiline:
            ed.setPlainText(w.field_value or "")
        else:
            ed.setText(w.field_value or "")
            if w.text_maxlen:
                ed.setMaxLength(w.text_maxlen)
        ed.setGeometry(vr.toRect().adjusted(-1, -1, 1, 1))
        ed.show()
        ed.setFocus()
        if not multiline:
            ed.selectAll()
        self.editor = ed

    def value(self) -> str:
        e = self.editor
        return e.toPlainText() if isinstance(e, QPlainTextEdit) else e.currentText() if isinstance(e, QComboBox) \
            else e.text()

    def commit(self, value: str | None = None, then_next: bool = False) -> None:
        if self.done:
            return
        self.done = True
        value = self.value() if value is None else value
        self.editor.hide()
        self.editor.deleteLater()
        page = self.view.doc[self.pno]
        w = F.find_widget(page, self.xref)
        if w is not None and str(w.field_value or "") != value:
            T._edit(self.view, "Fill form field", self.pno, lambda pg: F.set_value(pg, self.xref, value))
        if then_next:
            _focus_next(self.view, self.pno, self.xref)

    def cancel(self) -> None:
        if not self.done:
            self.done = True
            self.editor.hide()
            self.editor.deleteLater()


class _SingleLine(QLineEdit):
    def __init__(self, owner):
        super().__init__(owner.view.viewport())
        self.owner = owner

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.owner.commit()
        elif ev.key() == Qt.Key_Tab:
            self.owner.commit(then_next=True)
        elif ev.key() == Qt.Key_Escape:
            self.owner.cancel()
        else:
            super().keyPressEvent(ev)

    def focusNextPrevChild(self, nxt):
        return False

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        self.owner.commit()


class _MultiLine(QPlainTextEdit):
    def __init__(self, owner):
        super().__init__(owner.view.viewport())
        self.owner = owner

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Tab:
            self.owner.commit(then_next=True)
        elif ev.key() == Qt.Key_Escape:
            self.owner.cancel()
        else:
            super().keyPressEvent(ev)

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        self.owner.commit()


def _focus_next(view, pno: int, xref: int) -> None:
    order = sorted(view.widgets_on_page(pno), key=lambda w: (round(w[2].y0 / 4), w[2].x0))
    xs = [w[0] for w in order]
    if xref in xs and xs.index(xref) + 1 < len(order):
        nxt = order[xs.index(xref) + 1]
        if nxt[1] in (fitz.PDF_WIDGET_TYPE_TEXT, fitz.PDF_WIDGET_TYPE_COMBOBOX, fitz.PDF_WIDGET_TYPE_LISTBOX):
            view.scroll_to_view_rect(pno, nxt[2], center=False)
            view._form_editor = _FieldEditor(view, pno, nxt)


def form_click(view, hit, widget) -> bool:
    xref, ftype, rect, _name = widget
    pno = hit.pno
    if ftype in (fitz.PDF_WIDGET_TYPE_CHECKBOX, fitz.PDF_WIDGET_TYPE_RADIOBUTTON):
        T._edit(view, "Fill form field", pno, lambda page: F.toggle(page, xref))
        return True
    if ftype in (fitz.PDF_WIDGET_TYPE_TEXT, fitz.PDF_WIDGET_TYPE_COMBOBOX, fitz.PDF_WIDGET_TYPE_LISTBOX):
        view._form_editor = _FieldEditor(view, pno, widget)
        return True
    if ftype == fitz.PDF_WIDGET_TYPE_SIGNATURE:
        from folio.ui.dialogs.signature import SignatureDialog
        dlg = SignatureDialog(False, view)
        if dlg.exec() and dlg.result_png:
            from folio.core import annotations as A
            T._edit(view, "Sign", pno, lambda page: A.add_stamp(page, rect, fitz.Pixmap(dlg.result_png), T.Style.who()))
        return True
    return False


# ---------------------------------------------------------------- feature
def install(win) -> None:
    A = win.add_action
    hl = A("forms_highlight", "Highlight Form Fields", lambda checked: _highlight(win, checked), None,
           "form-select", checkable=True, category="Forms", needs_doc=False)
    hl.setChecked(win.settings.get("forms/highlight", True))
    for kind, label, icon in (("text", "Text Field", "form-textbox"), ("checkbox", "Checkbox", "checkbox-marked-outline"),
                              ("radio", "Radio Button", "radiobox-marked"), ("combo", "Dropdown", "form-dropdown"),
                              ("list", "List Box", "format-list-checks"), ("signature", "Signature Field",
                                                                            "signature-freehand")):
        act = A(f"tool_field_{kind}", f"Add {label}", lambda checked, k=kind: checked and win.set_tool(f"field_{k}"),
                None, icon, checkable=True, category="Forms", keywords="prepare form create field")
        win.tool_group.addAction(act)
    A("forms_reset", "Reset Form", lambda: _reset(win), None, "refresh", category="Forms")
    A("forms_export", "Export Form Data…", lambda: _export(win), None, "export", category="Forms")
    A("forms_import", "Import Form Data…", lambda: _import(win), None, "import", category="Forms")
    A("forms_flatten", "Flatten Form", lambda: _flatten(win), None, "layers-outline", category="Forms",
      keywords="bake burn lock fields")
    win.set_short_labels({"forms_highlight": "Highlight", "tool_field_text": "Text", "tool_field_checkbox": "Checkbox",
                          "tool_field_radio": "Radio", "tool_field_combo": "Dropdown", "tool_field_list": "List",
                          "tool_field_signature": "Signature", "forms_reset": "Reset", "forms_export": "Export data",
                          "forms_import": "Import data", "forms_flatten": "Flatten"})
    a = win.actions
    win.ribbon.add_category("forms", "Forms")
    for key in ("forms_highlight", None, "tool_field_text", "tool_field_checkbox", "tool_field_radio",
                "tool_field_combo", "tool_field_list", "tool_field_signature", None, "forms_reset", "forms_export",
                "forms_import", "forms_flatten"):
        win.ribbon.add_tool("forms", a[key] if key else None)
    m = win.menus["tools"]
    sub = m.addMenu("&Forms")
    for key in ("forms_highlight", None, "tool_field_text", "tool_field_checkbox", "tool_field_radio",
                "tool_field_combo", "tool_field_list", "tool_field_signature", None, "forms_reset", "forms_export",
                "forms_import", "forms_flatten"):
        sub.addSeparator() if key is None else sub.addAction(a[key])

    def setup(tab):
        tab.view.formClickHook = form_click
        tab.view.highlight_fields = a["forms_highlight"].isChecked()
    win.tab_hooks.append(setup)


def _highlight(win, on: bool) -> None:
    win.settings.set("forms/highlight", on)
    for t in win.all_tabs():
        t.view.highlight_fields = on
        t.view.viewport().update()


def _reset(win) -> None:
    tab = win.tab()
    if tab and QMessageBox.question(win, "Reset form", "Clear all form fields?") == QMessageBox.Yes:
        with tab.pdfdoc.edit("Reset form", kind="content"):
            n = F.reset(tab.pdfdoc.doc)
        win.show_message(f"Reset {n} field(s)")


def _export(win) -> None:
    tab = win.tab()
    if tab is None:
        return
    stem = Path(tab.pdfdoc.path or tab.pdfdoc.display_name).stem
    path, _ = QFileDialog.getSaveFileName(win, "Export form data", f"{stem} data.json", "JSON (*.json)")
    if path:
        n = F.save_json(tab.pdfdoc.doc, path)
        win.show_message(f"Exported {n} field values")


def _import(win) -> None:
    tab = win.tab()
    if tab is None:
        return
    path, _ = QFileDialog.getOpenFileName(win, "Import form data", "", "JSON (*.json)")
    if path:
        try:
            with tab.pdfdoc.edit("Import form data", kind="content"):
                n = F.load_json(tab.pdfdoc.doc, path)
            win.show_message(f"Filled {n} field(s)")
        except (OSError, ValueError, json.JSONDecodeError) as e:
            QMessageBox.warning(win, "Import form data", str(e))


def _flatten(win) -> None:
    tab = win.tab()
    if tab and QMessageBox.question(win, "Flatten form", "Make the filled fields a permanent part of the pages? "
                                                         "They can no longer be edited.") == QMessageBox.Yes:
        with tab.pdfdoc.edit("Flatten form", kind="content"):
            F.flatten(tab.pdfdoc.doc, annots=False, widgets=True)
        win.show_message("Form flattened")
