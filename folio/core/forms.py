"""Form fields: fill, create, reset, flatten, export/import data."""
from __future__ import annotations

import json

import pymupdf as fitz

FIELD_TYPES = {
    "text": fitz.PDF_WIDGET_TYPE_TEXT, "checkbox": fitz.PDF_WIDGET_TYPE_CHECKBOX,
    "radio": fitz.PDF_WIDGET_TYPE_RADIOBUTTON, "combo": fitz.PDF_WIDGET_TYPE_COMBOBOX,
    "list": fitz.PDF_WIDGET_TYPE_LISTBOX, "signature": fitz.PDF_WIDGET_TYPE_SIGNATURE,
    "button": fitz.PDF_WIDGET_TYPE_BUTTON,
}
TYPE_NAMES = {v: k for k, v in FIELD_TYPES.items()}


def find_widget(page: fitz.Page, xref: int):
    for w in page.widgets():
        if w.xref == xref:
            return w
    return None


def page_widgets(page: fitz.Page) -> list[tuple[int, int, fitz.Rect, str]]:
    """[(xref, field_type, rect, field_name)] in unrotated page coordinates."""
    return [(w.xref, w.field_type, fitz.Rect(w.rect), w.field_name or "") for w in page.widgets()]


def _field_xref(doc: fitz.Document, xref: int) -> int:
    """The object holding the field's /T and /V (the widget itself or one of its parents)."""
    x = xref
    for _ in range(16):
        if doc.xref_get_key(x, "T")[0] != "null":
            return x
        t, v = doc.xref_get_key(x, "Parent")
        if t != "xref":
            return x
        x = int(v.split()[0])
    return xref


def clear_value(page: fitz.Page, xref: int) -> None:
    """Empty a text/choice field. (PyMuPDF ignores field_value = "" and Widget.reset() leaves a /V
    stored on a parent field untouched, so clear /V on the field object and regenerate.)"""
    doc = page.parent
    doc.xref_set_key(_field_xref(doc, xref), "V", "()")
    w = find_widget(page, xref)
    if w is not None:
        w.update()


def set_value(page: fitz.Page, xref: int, value) -> None:
    w = find_widget(page, xref)
    if w is None:
        raise ValueError("Field not found")
    if w.field_type in (fitz.PDF_WIDGET_TYPE_CHECKBOX, fitz.PDF_WIDGET_TYPE_RADIOBUTTON):
        w.field_value = w.on_state() if value in (True, "on", w.on_state()) else "Off"
    elif value in (None, ""):
        clear_value(page, xref)
        return
    else:
        w.field_value = str(value)
    w.update()


def toggle(page: fitz.Page, xref: int) -> bool:
    w = find_widget(page, xref)
    if w is None:
        return False
    on = w.on_state()
    if w.field_type == fitz.PDF_WIDGET_TYPE_RADIOBUTTON:
        w.field_value = on  # radios: selecting one turns its siblings off
    else:
        w.field_value = "Off" if w.field_value == on else on
    w.update()
    return w.field_value == on


def unique_name(doc: fitz.Document, base: str) -> str:
    names = {w.field_name for p in doc for w in p.widgets()}
    i = 1
    while f"{base}{i}" in names:
        i += 1
    return f"{base}{i}"


def add_field(page: fitz.Page, kind: str, rect, name: str | None = None, value=None, choices: list[str] | None = None,
              tooltip: str = "", required: bool = False, multiline: bool = False, fontsize: float = 0,
              group: str | None = None):
    w = fitz.Widget()
    w.field_type = FIELD_TYPES[kind]
    w.rect = fitz.Rect(rect)
    w.field_name = group or name or unique_name(page.parent, kind.capitalize())
    w.field_label = tooltip
    w.text_fontsize = fontsize
    w.border_color = (0.45, 0.45, 0.55)
    w.fill_color = (0.93, 0.95, 1.0) if kind in ("text", "combo", "list") else None
    flags = 0
    if required:
        flags |= fitz.PDF_FIELD_IS_REQUIRED
    if multiline and kind == "text":
        flags |= fitz.PDF_TX_FIELD_IS_MULTILINE
    w.field_flags = flags
    if kind in ("combo", "list"):
        w.choice_values = choices or ["Option 1", "Option 2"]
        w.field_value = value if value is not None else (choices or [""])[0]
    elif kind == "text":
        w.field_value = value or ""
    elif kind in ("checkbox", "radio"):
        w.field_value = bool(value)
    return page.add_widget(w)


def reset(doc: fitz.Document) -> int:
    """Reset every field to its default value (empty when it has none)."""
    n = 0
    for page in doc:
        for xref, ftype, _r, _n in page_widgets(page):
            if ftype in (fitz.PDF_WIDGET_TYPE_BUTTON, fitz.PDF_WIDGET_TYPE_SIGNATURE):
                continue
            if ftype in (fitz.PDF_WIDGET_TYPE_CHECKBOX, fitz.PDF_WIDGET_TYPE_RADIOBUTTON):
                w = find_widget(page, xref)
                w.field_value = "Off"
                w.update()
            else:
                clear_value(page, xref)
            n += 1
    return n


def export_data(doc: fitz.Document) -> dict:
    data = {}
    for page in doc:
        for w in page.widgets():
            if w.field_type in (fitz.PDF_WIDGET_TYPE_BUTTON, fitz.PDF_WIDGET_TYPE_SIGNATURE) or not w.field_name:
                continue
            v = w.field_value
            if w.field_type == fitz.PDF_WIDGET_TYPE_RADIOBUTTON:
                if v in ("Off", False, None, ""):
                    data.setdefault(w.field_name, None)
                    continue
                v = w.on_state()
            elif w.field_type == fitz.PDF_WIDGET_TYPE_CHECKBOX:
                v = v not in ("Off", False, None, "")
            data[w.field_name] = v
    return data


def import_data(doc: fitz.Document, data: dict) -> int:
    n = 0
    for page in doc:
        for w in page.widgets():
            if w.field_name not in data:
                continue
            v = data[w.field_name]
            if w.field_type == fitz.PDF_WIDGET_TYPE_CHECKBOX:
                w.field_value = w.on_state() if v else "Off"
            elif w.field_type == fitz.PDF_WIDGET_TYPE_RADIOBUTTON:
                w.field_value = w.on_state() if v == w.on_state() else "Off"
            elif w.field_type in (fitz.PDF_WIDGET_TYPE_BUTTON, fitz.PDF_WIDGET_TYPE_SIGNATURE):
                continue
            elif v in (None, ""):
                clear_value(page, w.xref)
                n += 1
                continue
            else:
                w.field_value = str(v)
            w.update()
            n += 1
    return n


def save_json(doc: fitz.Document, path: str) -> int:
    data = export_data(doc)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return len(data)


def load_json(doc: fitz.Document, path: str) -> int:
    with open(path, encoding="utf-8") as f:
        return import_data(doc, json.load(f))


def flatten(doc: fitz.Document, annots: bool = True, widgets: bool = True) -> None:
    """Burn annotations and/or form fields into the page content (no longer editable)."""
    doc.bake(annots=annots, widgets=widgets)
