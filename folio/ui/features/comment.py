"""Comment (markup, notes, drawing, stamps) and Fill & Sign features."""
from __future__ import annotations

import datetime as _dt

import pymupdf as fitz
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QMessageBox

from folio.core import annotations as A
from folio.ui import annot_tools as T
from folio.ui.tools import TOOLS
from folio.util import reveal_in_file_manager

SWATCHES = [("Yellow", (1.0, 0.85, 0.2)), ("Green", (0.1, 0.6, 0.25)), ("Blue", (0.2, 0.45, 0.95)),
            ("Red", (0.85, 0.12, 0.12)), ("Orange", (1.0, 0.55, 0.1)), ("Purple", (0.55, 0.25, 0.85)),
            ("Pink", (0.95, 0.35, 0.65)), ("Black", (0.05, 0.05, 0.05)), ("Gray", (0.5, 0.5, 0.5))]

TOOL_DEFS = [  # key, label, icon, factory
    ("edit_annots", "Select Annotations", "cursor-default-outline", lambda v: T.AnnotSelectTool(v)),
    ("highlight", "Highlight Text", "marker", lambda v: T.MarkupTool(v, "highlight")),
    ("underline", "Underline Text", "format-underline", lambda v: T.MarkupTool(v, "underline")),
    ("strikeout", "Strike Through Text", "format-strikethrough", lambda v: T.MarkupTool(v, "strikeout")),
    ("squiggly", "Squiggly Underline", "wave", lambda v: T.MarkupTool(v, "squiggly")),
    ("note", "Sticky Note", "comment-text-outline", lambda v: T.NoteTool(v)),
    ("textbox", "Text Box", "form-textbox", lambda v: T.TextBoxTool(v)),
    ("ink", "Pen (Freehand)", "draw", lambda v: T.InkTool(v)),
    ("rect", "Rectangle", "rectangle-outline", lambda v: T.ShapeTool(v, "rect")),
    ("ellipse", "Ellipse", "circle-outline", lambda v: T.ShapeTool(v, "ellipse")),
    ("line", "Line", "vector-line", lambda v: T.ShapeTool(v, "line")),
    ("arrow", "Arrow", "arrow-top-right", lambda v: T.ShapeTool(v, "arrow")),
    ("filltext", "Add Text (Fill & Sign)", "format-text", lambda v: T.TextBoxTool(v, borderless=True)),
]


def _swatch_icon(color) -> QIcon:
    pm = QPixmap(16, 16)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor("#00000040"), 1))
    p.setBrush(T.qcolor(color))
    p.drawRoundedRect(QRectF(1.5, 1.5, 13, 13), 3, 3)
    p.end()
    return QIcon(pm)


def _mark_png(kind: str) -> bytes:
    """Check / cross / dot marks as transparent PNG images (placed as stamps)."""
    from folio.ui.dialogs.signature import to_png
    img = QImage(96, 96, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor("#10204a"), 11, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    if kind == "check":
        from PySide6.QtCore import QPointF
        p.drawPolyline([QPointF(14, 52), QPointF(38, 76), QPointF(84, 18)])
    elif kind == "cross":
        p.drawLine(18, 18, 78, 78)
        p.drawLine(78, 18, 18, 78)
    else:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#10204a"))
        p.drawEllipse(QRectF(28, 28, 40, 40))
    p.end()
    return to_png(img)


class DateTool(T.TextBoxTool):
    """Click to insert today's date."""
    name = "date"
    label = "Date"

    def __init__(self, view):
        super().__init__(view, borderless=True)
        self.name = "date"

    def finish(self, pno, p0, p1, is_click) -> None:
        text = _dt.date.today().strftime("%d/%m/%Y")
        fs = T.Style.fontsize
        rect = fitz.Rect(p0.x, p0.y - fs * 0.9, p0.x + fs * 0.62 * len(text) + 8, p0.y + fs * 0.9)
        T._edit(self.view, "Add date", pno,
                lambda page: A.add_textbox(page, rect, text, T.Style.who(), fs, T.Style.color("filltext")))


def install(win) -> None:
    a = win.actions
    for key, label, icon, factory in TOOL_DEFS:
        TOOLS[key] = factory
        act = win.add_action(f"tool_{key}", label, lambda checked, k=key: checked and win.set_tool(k), None, icon,
                             checkable=True, category="Comment" if key != "filltext" else "Fill & Sign",
                             keywords="annotate comment markup")
        win.tool_group.addAction(act)
    TOOLS["date"] = DateTool
    act = win.add_action("tool_date", "Add Date", lambda checked: checked and win.set_tool("date"), None,
                         "calendar-outline", checkable=True, category="Fill & Sign")
    win.tool_group.addAction(act)
    for kind, label, icon in (("check", "Check Mark", "check"), ("cross", "Cross Mark", "close"),
                              ("dot", "Dot", "circle-medium")):
        act = win.add_action(f"tool_{kind}", label, lambda checked, k=kind: checked and _place_mark(win, k), None,
                             icon, checkable=True, category="Fill & Sign")
        win.tool_group.addAction(act)
    # stamps
    stamp_menu = QMenu(win)
    for name, sid in A.STAMPS:
        stamp_menu.addAction(name, lambda s=sid, n=name: _set_tool(win, T.StampTool(win.view(), s, 3.4, 180, n)))
    stamp_act = win.add_action("tool_stamp", "Stamp", None, None, "stamper", checkable=True, category="Comment")
    stamp_act.setMenu(stamp_menu)
    stamp_act.triggered.connect(lambda checked: checked and _set_tool(win, T.StampTool(win.view(), fitz.STAMP_Approved,
                                                                                         3.4, 180, "Approved")))
    win.tool_group.addAction(stamp_act)
    TOOLS["stamp"] = lambda v: T.StampTool(v, fitz.STAMP_Approved, 3.4, 180, "Approved")
    # style menus
    color_menu = QMenu(win)
    for name, col in SWATCHES:
        color_menu.addAction(_swatch_icon(col), name, lambda c=col: _set_color(win, c))
    win.add_action("annot_color", "Color", None, None, "palette-outline", category="Comment").setMenu(color_menu)
    width_menu = QMenu(win)
    for w in (0.5, 1.0, 1.5, 2.0, 3.0, 5.0, 8.0):
        width_menu.addAction(f"{w:g} pt", lambda w=w: _set_style(win, width=w))
    win.add_action("annot_width", "Line Width", None, None, "format-line-weight", category="Comment").setMenu(width_menu)
    op_menu = QMenu(win)
    for o in (1.0, 0.75, 0.5, 0.25):
        op_menu.addAction(f"{int(o * 100)}%", lambda o=o: _set_style(win, opacity=o))
    win.add_action("annot_opacity", "Opacity", None, None, "circle-opacity", category="Comment").setMenu(op_menu)
    fs_menu = QMenu(win)
    for fs in (8, 10, 12, 14, 18, 24, 36):
        fs_menu.addAction(f"{fs} pt", lambda fs=fs: _set_style(win, fontsize=fs))
    win.add_action("annot_fontsize", "Text Size", None, None, "format-size", category="Comment").setMenu(fs_menu)
    win.add_action("annot_delete", "Delete Selected Annotation", lambda: win.view() and T.delete_selected(win.view()),
                   None, "trash-can-outline", category="Comment")
    win.add_action("comments_panel", "Comments List", lambda: win.tab() and win.tab().sidebar.show_panel("comments"),
                   "Ctrl+Alt+C", "comment-multiple-outline", category="Comment")
    # signatures
    sign_menu = QMenu(win)
    sign_menu.aboutToShow.connect(lambda: _fill_sign_menu(win, sign_menu))
    win.add_action("sign", "Sign", None, None, "signature-freehand", category="Fill & Sign",
                   keywords="signature initials").setMenu(sign_menu)
    win.add_action("sign_new", "Create Signature…", lambda: _new_signature(win, False), None, "signature-freehand",
                   category="Fill & Sign", keywords="sign signature")
    win.add_action("flatten_annots", "Flatten Comments && Signatures", lambda: _flatten(win), None,
                   "layers-outline", category="Fill & Sign", keywords="bake burn merge annotations")
    win.set_short_labels({"tool_edit_annots": "Select", "tool_highlight": "Highlight", "tool_underline": "Underline",
                          "tool_strikeout": "Strike", "tool_squiggly": "Squiggly", "tool_note": "Note",
                          "tool_textbox": "Text box", "tool_ink": "Pen", "tool_rect": "Rectangle",
                          "tool_ellipse": "Ellipse", "tool_line": "Line", "tool_arrow": "Arrow", "tool_stamp": "Stamp",
                          "annot_color": "Color", "annot_width": "Width", "annot_opacity": "Opacity",
                          "annot_fontsize": "Size", "tool_filltext": "Add text", "tool_date": "Date",
                          "tool_check": "✓", "tool_cross": "✗", "tool_dot": "●", "sign": "Sign",
                          "flatten_annots": "Flatten"})
    rb = win.ribbon
    rb.add_category("comment", "Comment")
    for key in ("tool_edit_annots", None, "tool_highlight", "tool_underline", "tool_strikeout", "tool_note",
                "tool_textbox", "tool_ink", "tool_rect", "tool_ellipse", "tool_arrow", "tool_line", "tool_stamp",
                None, "annot_color", "annot_width", "annot_opacity", "annot_fontsize", None, "comments_panel"):
        rb.add_tool("comment", a[key] if key else None)
    rb.add_category("sign", "Fill && Sign")  # && = literal ampersand (single & marks a mnemonic)
    for key in ("tool_filltext", "tool_check", "tool_cross", "tool_dot", "tool_date", None, "sign", None,
                "tool_edit_annots", "annot_fontsize", "flatten_annots"):
        rb.add_tool("sign", a[key] if key else None)
    m = win.menus.setdefault("comment", QMenu("&Comment", win))
    win.menuBar().insertMenu(win.menus["tools"].menuAction(), m)
    for key in ("tool_edit_annots", None, "tool_highlight", "tool_underline", "tool_strikeout", "tool_squiggly",
                "tool_note", "tool_textbox", "tool_ink", "tool_rect", "tool_ellipse", "tool_line", "tool_arrow",
                None, "annot_delete", "comments_panel", None, "tool_filltext", "tool_date", "sign_new",
                "flatten_annots"):
        m.addSeparator() if key is None else m.addAction(a[key])
    win.home.add_tool(a["sign_new"], "Sign documents: draw, type or use an image", "signature-freehand")
    win.tab_hooks.append(lambda tab: _setup_tab(win, tab))
    T.Style.author = win.settings.get("author", "") or ""


def _setup_tab(win, tab) -> None:
    from folio.ui.comments_panel import CommentsPanel
    panel = CommentsPanel(tab)
    tab.sidebar.add_panel("comments", "comment-multiple-outline", "Comments", panel, "Comments", on_show=panel.refresh)
    tab.view.contextMenuHook = lambda menu, hit, t=tab: _context(win, t, menu, hit)


def _set_tool(win, tool) -> None:
    v = win.view()
    if v is not None:
        tool.view = v
        v.set_tool(tool)


def _active_kind(win) -> str | None:
    v = win.view()
    return getattr(v.tool, "kind", None) or (v.tool.name if v else None)


def _set_color(win, color) -> None:
    v = win.view()
    if v is not None and v.selected_annot and T.restyle_selected(v, stroke=color):
        return
    kind = _active_kind(win)
    if kind in T.Style.colors:
        T.Style.colors[kind] = color
    else:
        for k in ("ink", "rect", "ellipse", "line", "arrow", "textbox"):
            T.Style.colors[k] = color
    win.show_message("Color set for new annotations")


def _set_style(win, width=None, opacity=None, fontsize=None) -> None:
    v = win.view()
    if v is not None and v.selected_annot:
        kw = {k: val for k, val in (("width", width), ("opacity", opacity), ("fontsize", fontsize)) if val is not None}
        if T.restyle_selected(v, **kw):
            return
    if width is not None:
        T.Style.width = width
    if opacity is not None:
        T.Style.opacity = opacity
    if fontsize is not None:
        T.Style.fontsize = float(fontsize)


def _place_mark(win, kind: str) -> None:
    tool = T.StampTool(win.view(), _mark_png(kind), 1.0, 14, {"check": "Check", "cross": "Cross", "dot": "Dot"}[kind])
    tool.stay = True  # forms usually need several marks in a row
    tool.name = kind
    _set_tool(win, tool)


def _context(win, tab, menu: QMenu, hit) -> None:
    v = tab.view
    if v.has_selection():
        for kind, label, icon in (("highlight", "Highlight", "marker"), ("underline", "Underline", "format-underline"),
                                  ("strikeout", "Strike through", "format-strikethrough")):
            from folio.ui import icons
            menu.addAction(icons.icon(icon), label, lambda k=kind: _markup_selection(v, k))
    if hit is not None and hit.inside:
        from folio.ui import icons
        menu.addAction(icons.icon("comment-text-outline"), "Add note here", lambda: T.NoteTool(v).press(_FakeEv(), hit))


class _FakeEv:
    def position(self):
        from PySide6.QtCore import QPointF
        return QPointF()

    def modifiers(self):
        return Qt.NoModifier


def _markup_selection(view, kind: str) -> None:
    for pno, rs in sorted(view.selection_rects().items()):
        if rs:
            T._edit(view, f"Add {kind}", pno,
                    lambda page, rs=rs: A.add_markup(page, kind, rs, T.Style.color(kind), T.Style.who(),
                                                     T.Style.opacity))
    view.clear_selection()


def _new_signature(win, initials: bool) -> None:
    from folio.ui.dialogs.signature import SignatureDialog
    if win.view() is None:
        QMessageBox.information(win, "Sign", "Open a document first, then create your signature.")
        return
    dlg = SignatureDialog(initials, win)
    if dlg.exec() and dlg.result_png:
        _use_signature(win, dlg.result_png)


def _use_signature(win, png: bytes) -> None:
    img = QImage.fromData(png)
    aspect = img.width() / max(1, img.height())
    _set_tool(win, T.StampTool(win.view(), png, aspect, 150 if aspect > 1.6 else 60, "Signature"))
    win.show_message("Click on the page to place the signature (drag to set its size)", 8000)


def _fill_sign_menu(win, menu: QMenu) -> None:
    from folio.ui.dialogs.signature import saved_signatures, signatures_dir
    menu.clear()
    menu.addAction("Create signature…", lambda: _new_signature(win, False))
    menu.addAction("Create initials…", lambda: _new_signature(win, True))
    saved = saved_signatures()
    if saved:
        menu.addSeparator()
        for path in saved[:12]:
            pm = QPixmap(str(path))
            menu.addAction(QIcon(pm.scaledToHeight(24, Qt.SmoothTransformation)),
                           ("Initials " if path.name.startswith("initials") else "Signature ") +
                           path.stem.split("_")[-1][-4:],
                           lambda p=path: _use_signature(win, p.read_bytes()))
        menu.addSeparator()
        menu.addAction("Manage saved signatures…", lambda: reveal_in_file_manager(str(signatures_dir())))


def _flatten(win) -> None:
    tab = win.tab()
    if tab is None:
        return
    r = QMessageBox.question(win, "Flatten", "Make all comments, drawings and signatures a permanent part of the "
                                             "pages? They can no longer be edited (you can undo this now).")
    if r != QMessageBox.Yes:
        return
    with tab.pdfdoc.edit("Flatten comments", kind="content"):
        tab.pdfdoc.doc.bake(annots=True, widgets=False)
    win.show_message("Comments flattened into the pages")
