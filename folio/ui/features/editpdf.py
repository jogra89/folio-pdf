"""Edit PDF: edit text lines, add images and links, crop / trim pages, watermarks, headers & footers,
page numbers and Bates numbering."""
from __future__ import annotations

import os

import pymupdf as fitz
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPen
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QFormLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QRadioButton, QSpinBox, QVBoxLayout)

from folio.core import edit as E
from folio.core import stamping as S
from folio.ui import theme
from folio.ui.annot_tools import _DragTool, _edit
from folio.ui.tools import TOOLS, Tool


# ------------------------------------------------------------------ edit text
class LineEditor(QLineEdit):
    """Edits one text line in place: Enter or clicking elsewhere commits, Esc cancels."""
    committed = Signal(str)
    cancelled = Signal()

    def __init__(self, view, vrect: QRectF, text: str, px: float):
        super().__init__(view.viewport())
        self._done = False
        self._orig = text
        self.setText(text)
        f = self.font()
        f.setPixelSize(max(9, int(px)))
        self.setFont(f)
        self.setStyleSheet(f"QLineEdit {{ background: rgba(255,255,255,245); color: black; "
                           f"border: 1.5px solid {theme.colors()['accent']}; border-radius: 3px; padding: 0 2px; }}")
        h = max(int(vrect.height()) + 8, int(px * 1.5))
        w = max(int(vrect.width()) + 60, 160)
        self.setGeometry(int(vrect.x()) - 4, int(vrect.center().y() - h / 2), w, h)
        self.show()
        self.setFocus()
        self.selectAll()

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key_Escape:
            self._finish(cancel=True)
            return
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._finish()
            return
        super().keyPressEvent(ev)

    def focusOutEvent(self, ev) -> None:
        super().focusOutEvent(ev)
        self._finish()

    def _finish(self, cancel: bool = False) -> None:
        if self._done:
            return
        self._done = True
        text = self.text()
        self.hide()
        self.deleteLater()
        if cancel or text == self._orig:
            self.cancelled.emit()
        else:
            self.committed.emit(text)


class EditTextTool(Tool):
    """Click a line of text to change it. The new text keeps the line's position, size, colour and a
    matching font."""
    name = "edit_text"
    label = "Edit text"

    def __init__(self, view):
        super().__init__(view)
        self._hover = None  # (pno, fitz.Rect)
        self.editor = None

    def _line_rect(self, hit):
        if hit is None or not hit.inside:
            return None
        try:
            t = self.view.page_text(hit.pno)
            li = t.line_index_at(hit.pt.x, hit.pt.y)
        except Exception:
            return None
        if li is None:
            return None
        ln = t.lines[li]
        return hit.pno, fitz.Rect(ln.x0, ln.y0, ln.x1, ln.y1)

    def cursor(self, hit):
        hov = self._line_rect(hit)
        if hov != self._hover:
            self._hover = hov
            self.view.viewport().update()
        return Qt.IBeamCursor if hov else None

    def press(self, ev, hit) -> bool:
        if hit is None or not hit.inside:
            return True
        page = self.view.doc[hit.pno]
        line = E.text_line_at(page, hit.pt)
        if line is None:
            self.view.message.emit("Click on a line of text to edit it")
            return True
        self.open_editor(hit.pno, line)
        return True

    def open_editor(self, pno: int, line: dict):
        vr = self.view.page_rect_to_view(pno, line["bbox"])
        ed = LineEditor(self.view, vr, line["text"], line["size"] * self.view.scale)
        self.editor = ed

        def commit(text: str) -> None:
            self.editor = None
            _edit(self.view, "Edit text", pno, lambda page: E.replace_line(page, line, " ".join(text.split("\n"))))
        ed.committed.connect(commit)
        ed.cancelled.connect(lambda: setattr(self, "editor", None))
        return ed

    def deactivate(self) -> None:
        self._hover = None

    def paint(self, p) -> None:
        if not self._hover:
            return
        pno, r = self._hover
        if pno not in self.view.visible_pages(margin=50):
            return
        vr = self.view.page_rect_to_view(pno, r).adjusted(-2, -1, 2, 1)
        p.save()
        p.setPen(QPen(QColor(theme.colors()["accent"]), 1.0, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(vr)
        p.restore()


# ----------------------------------------------------------- image / link / crop
class _BoxTool(_DragTool):
    def paint(self, p) -> None:
        if self._start and self._cur:
            p.save()
            p.setPen(QPen(QColor(theme.colors()["accent"]), 1.2, Qt.DashLine))
            p.drawRect(QRectF(self._start[2], self._cur).normalized())
            p.restore()


class ImageTool(_BoxTool):
    """Click to place the chosen image (200 pt wide) or drag the area it should fill."""
    name = "add_image"
    label = "Add image"

    def __init__(self, view, path: str):
        super().__init__(view)
        self.path = path
        img = QImage(path)
        self.aspect = img.width() / max(1, img.height()) if not img.isNull() else 1.0

    def finish(self, pno, p0, p1, is_click) -> None:
        page = self.view.doc[pno]
        if is_click:
            w = 200.0
            h = w / self.aspect
            c = fitz.Point(p0) * page.rotation_matrix  # place upright as displayed
            rect = fitz.Rect(c.x - w / 2, c.y - h / 2, c.x + w / 2, c.y + h / 2) * page.derotation_matrix
        else:
            rect = fitz.Rect(p0, p1).normalize()
            if rect.width < 5 or rect.height < 5:
                return
        _edit(self.view, "Add image", pno, lambda pg: E.add_image(pg, rect, self.path))
        self.view.set_tool(TOOLS["select"](self.view))


class LinkDialog(QDialog):
    def __init__(self, page_count: int, current: int, parent=None):
        super().__init__(parent)
        from folio.ui.dialogs.pages import _buttons
        self.setWindowTitle("Add link")
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.web = QRadioButton("Web address")
        self.page = QRadioButton("Page in this document")
        grp = QButtonGroup(self)
        grp.addButton(self.web)
        grp.addButton(self.page)
        self.url = QLineEdit("https://")
        self.url.setMinimumWidth(320)
        self.pno = QSpinBox()
        self.pno.setRange(1, max(1, page_count))
        self.pno.setValue(min(page_count, current + 1))
        f.addRow(self.web, self.url)
        f.addRow(self.page, self.pno)
        lay.addLayout(f)
        self.web.setChecked(True)
        self.url.textEdited.connect(lambda _t: self.web.setChecked(True))
        self.pno.valueChanged.connect(lambda _v: self.page.setChecked(True))
        lay.addWidget(_buttons(self, "Add link"))

    def target(self) -> dict:
        if self.web.isChecked():
            url = self.url.text().strip()
            if url and "://" not in url and not url.startswith("mailto:"):
                url = ("mailto:" + url) if "@" in url and "/" not in url else "https://" + url
            return {"uri": url}
        return {"target_page": self.pno.value() - 1}


class LinkTool(_BoxTool):
    name = "add_link"
    label = "Add link"

    def finish(self, pno, p0, p1, is_click) -> None:
        rect = fitz.Rect(p0, p1).normalize()
        if is_click or rect.width < 4 or rect.height < 4:
            # a click on text links that word's line
            line = E.text_line_at(self.view.doc[pno], p0)
            if line is None:
                self.view.message.emit("Drag a box over the area that should become a link")
                return
            rect = fitz.Rect(line["bbox"])
        dlg = LinkDialog(self.view.page_count, pno, self.view)
        if dlg.exec():
            t = dlg.target()
            if t.get("uri", "x").strip() in ("", "https://"):
                return
            _edit(self.view, "Add link", pno, lambda page: E.add_link(page, rect, **t))


class CropDialog(QDialog):
    def __init__(self, page_count: int, current: int, selected, rect: fitz.Rect, page_rect: fitz.Rect, parent=None):
        super().__init__(parent)
        from folio.ui.dialogs.pages import PageRangeEdit, _buttons
        self.setWindowTitle("Crop pages")
        lay = QVBoxLayout(self)
        mm = 25.4 / 72
        m = (rect.x0 - page_rect.x0, rect.y0 - page_rect.y0, page_rect.x1 - rect.x1, page_rect.y1 - rect.y1)
        info = QLabel(f"New page size {rect.width * mm:.0f} × {rect.height * mm:.0f} mm  ·  margins removed: "
                      f"left {m[0] * mm:.0f}, top {m[1] * mm:.0f}, right {m[2] * mm:.0f}, bottom {m[3] * mm:.0f} mm")
        info.setWordWrap(True)
        lay.addWidget(info)
        lay.addWidget(QLabel("Apply to pages:"))
        self.pages = PageRangeEdit(page_count, current, selected)
        lay.addWidget(self.pages)
        note = QLabel("Cropping hides the area outside the box; the content stays in the file. Use Redact to "
                      "remove content for good.")
        note.setWordWrap(True)
        note.setProperty("dim", True)
        lay.addWidget(note)
        lay.addWidget(_buttons(self, "Crop"))


class CropTool(_BoxTool):
    name = "crop"
    label = "Crop pages"

    def __init__(self, view, win=None):
        super().__init__(view)
        self.win = win

    def finish(self, pno, p0, p1, is_click) -> None:
        rect = fitz.Rect(p0, p1).normalize()
        if is_click or rect.width < 20 or rect.height < 20:
            self.view.message.emit("Drag a box around the part of the page to keep")
            return
        view = self.view
        page = view.doc[pno]
        full = page.rect * page.derotation_matrix
        rect &= full
        tab = self.win.tab() if self.win else None
        selected = tab.selected_pages() if tab else [pno]
        disp = rect * page.rotation_matrix
        dlg = CropDialog(view.page_count, pno, selected, disp, page.rect, view)
        dlg.pages.edit.setText(str(pno + 1))
        if dlg.exec() and dlg.pages.is_valid():
            pages = dlg.pages.pages()
            with view.pdfdoc.edit(f"Crop {len(pages)} page{'s' if len(pages) != 1 else ''}", kind="structure"):
                E.crop_pages(view.doc, pages, rect)
            view.set_tool(TOOLS["select"](view))


# ---------------------------------------------------------------- feature
def install(win) -> None:
    A = win.add_action
    TOOLS["edit_text"] = EditTextTool
    TOOLS["add_link"] = LinkTool
    TOOLS["crop"] = lambda v: CropTool(v, win)
    for key, label, icon, kw in (("edit_text", "Edit Text", "format-text-variant-outline", "change modify correct typo"),
                                 ("add_link", "Add Link", "link-variant-plus", "hyperlink url"),
                                 ("crop", "Crop Pages", "crop", "trim cut margins")):
        act = A(f"tool_{key}", label, lambda checked, k=key: checked and win.set_tool(k), None, icon,
                checkable=True, category="Edit PDF", keywords=kw)
        win.tool_group.addAction(act)
    act = A("tool_add_image", "Add Image…", lambda checked: checked and _add_image(win), None, "image-plus-outline",
            checkable=True, category="Edit PDF", keywords="picture logo photo insert")
    win.tool_group.addAction(act)
    A("remove_links", "Remove Links…", lambda: _remove_links(win), None, "link-variant-off", category="Edit PDF")
    A("trim_margins", "Trim White Margins…", lambda: _trim(win), None, "crop-free", category="Edit PDF",
      keywords="crop auto margins whitespace")
    A("watermark_add", "Add Watermark…", lambda: _watermark(win), None, "water-outline", category="Edit PDF",
      keywords="stamp confidential draft background")
    A("watermark_remove", "Remove Watermarks", lambda: _remove_layer(win, "Watermark"), None, "water-off-outline",
      category="Edit PDF")
    A("header_footer", "Add Header && Footer…", lambda: _header_footer(win, "header"), None,
      "page-layout-header-footer", category="Edit PDF", keywords="page numbers date")
    A("page_numbers", "Add Page Numbers…", lambda: _header_footer(win, "numbers"), None, "numeric",
      category="Edit PDF", keywords="numbering footer")
    A("bates", "Add Bates Numbering…", lambda: _header_footer(win, "bates"), None, "counter",
      category="Edit PDF", keywords="legal number stamp")
    A("header_footer_remove", "Remove Headers, Footers && Numbers", lambda: _remove_layer(win, "Header & Footer"),
      None, "page-layout-header", category="Edit PDF")
    win.set_short_labels({"tool_edit_text": "Edit text", "tool_add_image": "Image", "tool_add_link": "Link",
                          "tool_crop": "Crop", "trim_margins": "Trim margins", "watermark_add": "Watermark",
                          "header_footer": "Header & footer", "page_numbers": "Page numbers", "bates": "Bates"})
    a = win.actions
    win.ribbon.add_category("edit", "Edit")
    for key in ("tool_edit_text", "tool_add_image", "tool_add_link", None, "tool_crop", "trim_margins", None,
                "watermark_add", "header_footer", "page_numbers", "bates"):
        win.ribbon.add_tool("edit", a[key] if key else None)
    m = win.menus["tools"]
    sub = m.addMenu("E&dit PDF")
    for key in ("tool_edit_text", "tool_add_image", "tool_add_link", "remove_links", None, "tool_crop",
                "trim_margins", None, "watermark_add", "watermark_remove", None, "header_footer", "page_numbers",
                "bates", "header_footer_remove"):
        sub.addSeparator() if key is None else sub.addAction(a[key])
    win.home.add_tool(a["tool_edit_text"], "Fix typos and change text right on the page", "format-text-variant-outline")


def _tab(win):
    tab = win.tab()
    if tab is not None and tab.in_organize():
        tab.set_organize_mode(False)
    return tab


def _add_image(win) -> None:
    v = win.view()
    if v is None:
        return
    last = win.settings.get("edit/image_dir", "") or ""
    path, _ = QFileDialog.getOpenFileName(win, "Add image", last,
                                          "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)")
    if not path:
        win.set_tool("select")
        return
    win.settings.set("edit/image_dir", os.path.dirname(path))
    if QImage(path).isNull():
        QMessageBox.warning(win, "Add image", "This image file cannot be read.")
        win.set_tool("select")
        return
    v.set_tool(ImageTool(v, path))
    win.show_message("Click on the page to place the image, or drag the area it should fill", 8000)


def _remove_links(win) -> None:
    from folio.util import format_page_ranges, parse_page_ranges
    tab = _tab(win)
    if tab is None:
        return
    spec, ok = QInputDialog.getText(win, "Remove links", "Remove all links on pages:",
                                    text=format_page_ranges(tab.selected_pages()))
    if not ok:
        return
    try:
        pages = parse_page_ranges(spec, tab.pdfdoc.page_count)
    except Exception as e:
        QMessageBox.warning(win, "Remove links", str(e))
        return
    n = 0
    with tab.pdfdoc.edit("Remove links", kind="content", pages=pages):
        for p in pages:
            n += E.remove_links(tab.pdfdoc.doc[p])
    win.show_message(f"Removed {n} link{'s' if n != 1 else ''}")


def _trim(win) -> None:
    tab = _tab(win)
    if tab is None:
        return
    sel = tab.selected_pages()
    choices = ["All pages", f"Selected pages ({len(sel)})" if len(sel) > 1 else "Current page"]
    item, ok = QInputDialog.getItem(win, "Trim white margins", "Crop away empty margins on:", choices, 0, False)
    if not ok:
        return
    pages = list(range(tab.pdfdoc.page_count)) if item == choices[0] else sel
    pad, ok = QInputDialog.getInt(win, "Trim white margins", "Keep this much space around the content (pt):", 12,
                                  0, 200)
    if not ok:
        return
    with tab.pdfdoc.edit("Trim margins", kind="structure"):
        n = E.trim_margins(tab.pdfdoc.doc, pages, pad)
    win.show_message(f"Trimmed {n} page{'s' if n != 1 else ''}")


def _watermark(win) -> None:
    from folio.ui.dialogs.stamping import WatermarkDialog
    tab = _tab(win)
    if tab is None:
        return
    dlg = WatermarkDialog(tab.pdfdoc, tab.view.current_page, tab.selected_pages(), win,
                          win.settings.get_json("stamp/watermark", {}))
    if dlg.exec():
        win.settings.set_json("stamp/watermark", dlg.settings())
        pages = dlg.pages.pages()
        with tab.pdfdoc.edit("Add watermark", kind="content", pages=pages):
            n = dlg.apply_to(tab.pdfdoc.doc, pages)
        win.show_message(f"Watermark added to {n} page{'s' if n != 1 else ''}")


def _header_footer(win, preset: str) -> None:
    from folio.ui.dialogs.stamping import HeaderFooterDialog
    tab = _tab(win)
    if tab is None:
        return
    key = f"stamp/{preset}"
    dlg = HeaderFooterDialog(tab.pdfdoc, tab.view.current_page, tab.selected_pages(), win, preset,
                             win.settings.get_json(key, {}))
    if dlg.exec():
        win.settings.set_json(key, dlg.settings())
        pages = dlg.pages.pages()
        label = {"numbers": "Add page numbers", "bates": "Add Bates numbers"}.get(preset, "Add header & footer")
        with tab.pdfdoc.edit(label, kind="content", pages=pages):
            n = dlg.apply_to(tab.pdfdoc.doc, pages)
        win.show_message(f"{label.replace('Add ', '').capitalize()} added to {n} page{'s' if n != 1 else ''}")


def _remove_layer(win, name: str) -> None:
    tab = _tab(win)
    if tab is None:
        return
    if not S.has_layer(tab.pdfdoc.doc, name):
        QMessageBox.information(win, "Remove", f"No {name.lower()} added by Folio was found in this document.")
        return
    with tab.pdfdoc.edit(f"Remove {name.lower()}", kind="content"):
        n = S.remove_layer(tab.pdfdoc.doc, name)
    win.show_message(f"Removed from {n} page{'s' if n != 1 else ''}" if n else "Nothing left to remove")
