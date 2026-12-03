"""The Tools page (all tools in groups) and the tool list on the right of every document."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from folio.ui import i18n, icons


@dataclass
class ToolDef:
    key: str
    title: str
    icon: str
    color: str
    group: str
    actions: tuple = ()        # action keys to trigger, in order
    ribbon: str | None = None  # tool bar to open
    needs_doc: bool = True
    words: str = ""            # extra search words


GROUPS = [("create", "Create & Edit"), ("share", "Share & Review"), ("forms", "Forms & Signatures"),
          ("protect", "Protect & Automate")]
TOOLS = [
    ToolDef("create", "Create PDF", "file-plus-outline", "#e5484d", "create", ("create_pdf",), None, False,
            "new word excel image web convert make"),
    ToolDef("combine", "Combine Files", "call-merge", "#6d5ae6", "create", ("merge",), None, False, "merge join"),
    ToolDef("organize", "Organize Pages", "view-grid-plus-outline", "#6bb52a", "create", ("organize",), "organize",
            True, "rotate delete reorder insert extract split pages"),
    ToolDef("edit", "Edit PDF", "file-document-edit-outline", "#d6409f", "create", ("tool_edit_text",), "edit", True,
            "text image link crop watermark header footer numbers"),
    ToolDef("export", "Export PDF", "file-export-outline", "#12a594", "create", (), "convert", True,
            "word excel powerpoint image convert save as"),
    ToolDef("ocr", "Scan & OCR", "text-recognition", "#30a46c", "create", (), "ocr", True,
            "recognize text scanner searchable"),
    ToolDef("split", "Split PDF", "call-split", "#0091ff", "create", ("split",), None, True, "divide separate"),
    ToolDef("compress", "Compress PDF", "zip-box-outline", "#f76808", "create", ("compress",), None, True,
            "reduce size smaller optimize"),
    ToolDef("share", "Share", "email-outline", "#0091ff", "share", ("share_email",), None, True, "send mail outlook"),
    ToolDef("comment", "Comment", "comment-text-outline", "#e2a600", "share", ("comments_panel",), "comment", True,
            "note highlight draw markup review"),
    ToolDef("stamp", "Stamp", "stamper", "#8e4ec6", "share", ("tool_stamp",), "comment", True, "approved draft"),
    ToolDef("compare", "Compare Files", "file-compare", "#d6409f", "share", ("compare",), None, False,
            "difference versions changes"),
    ToolDef("measure", "Measure", "ruler", "#8e4ec6", "share", ("tool_measure_distance",), "review", True,
            "distance area length"),
    ToolDef("read", "Read Aloud", "volume-high", "#12a594", "share", ("read_aloud",), None, True,
            "voice speech listen accessibility"),
    ToolDef("sign", "Fill & Sign", "draw-pen", "#8e4ec6", "forms", ("tool_filltext",), "sign", True,
            "signature initials date check"),
    ToolDef("form", "Prepare Form", "form-select", "#c026d3", "forms", (), "forms", True, "field checkbox text box"),
    ToolDef("cert", "Certificates", "certificate-outline", "#0d8a7c", "forms", ("cert_sign",), None, True,
            "digital signature sign verify"),
    ToolDef("protect", "Protect", "shield-outline", "#5b5bd6", "protect", (), "protect", True,
            "password encrypt permissions security"),
    ToolDef("redact", "Redact", "marker-cancel", "#e5484d", "protect", ("tool_redact",), "protect", True,
            "black out hide remove"),
    ToolDef("sanitize", "Clean Hidden Data", "broom", "#f76808", "protect", ("sanitize",), None, True,
            "metadata remove private"),
    ToolDef("batch", "Action Wizard", "playlist-play", "#6d5ae6", "protect", ("batch",), None, False,
            "batch many files folder automate"),
]
DEFAULT_PANE = ["create", "combine", "edit", "sign", "export", "organize", "ocr", "share", "comment", "protect", "cert",
                "batch"]


def available(win) -> list[ToolDef]:
    """Tools whose actions / tool bars are installed."""
    cats = set(win.ribbon.categories())
    return [t for t in TOOLS if (t.actions or t.ribbon) and all(a in win.actions for a in t.actions)
            and (t.ribbon is None or t.ribbon in cats)]


def run(win, tool: ToolDef) -> None:
    if tool.needs_doc and win.tab() is None:
        win.open_dialog()
        if win.tab() is None:
            return
    if tool.needs_doc:
        win.show_document()
    if tool.ribbon:
        win.ribbon.set_category(tool.ribbon, force=True)
        win.ribbon.setVisible(True)
        win.tools_pane.mark(tool.key)
    for key in tool.actions:
        act = win.actions[key]
        if act.isCheckable():
            if not act.isChecked():
                act.trigger()
        elif act.menu() is None:
            act.trigger()


def pane_keys(win) -> list[str]:
    keys = win.settings.get_json("tools/pane", None)
    return list(DEFAULT_PANE) if keys is None else keys


class _ToolCell(QWidget):
    def __init__(self, win, tool: ToolDef):
        super().__init__()
        self.win, self.tool = win, tool
        self.setFixedSize(150, 146)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 8)
        lay.setSpacing(6)
        pic = QToolButton()
        pic.setIcon(icons.icon(tool.icon, tool.color))
        pic.setIconSize(QSize(44, 44))
        pic.setAutoRaise(True)
        pic.setCursor(Qt.PointingHandCursor)
        pic.setAccessibleName(tool.title)
        pic.clicked.connect(lambda: run(win, tool))
        lay.addWidget(pic, 0, Qt.AlignHCenter)
        name = QLabel(tool.title)
        name.setAlignment(Qt.AlignCenter)
        name.setWordWrap(True)
        lay.addWidget(name)
        btn = QToolButton()
        btn.setText("Open")
        btn.setProperty("openbtn", True)
        btn.setPopupMode(QToolButton.MenuButtonPopup)
        btn.clicked.connect(lambda: run(win, tool))
        menu = QMenu(btn)
        menu.aboutToShow.connect(lambda: self._fill(menu))
        btn.setMenu(menu)
        lay.addWidget(btn, 0, Qt.AlignHCenter)

    def _fill(self, menu: QMenu) -> None:
        menu.clear()
        menu.addAction("Open", lambda: run(self.win, self.tool))
        keys = pane_keys(self.win)
        on = self.tool.key in keys
        menu.addAction("Remove from the tool list" if on else "Add to the tool list", lambda: self._toggle(on))

    def _toggle(self, on: bool) -> None:
        keys = pane_keys(self.win)
        keys.remove(self.tool.key) if on else keys.append(self.tool.key)
        self.win.settings.set_json("tools/pane", keys)
        self.win.tools_pane.rebuild()


class ToolsView(QWidget):
    """The Tools page."""
    COLS = 7

    def __init__(self, win):
        super().__init__()
        self.win = win
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        top = QFrame()
        top.setProperty("ribbon", True)
        tl = QHBoxLayout(top)
        tl.setContentsMargins(18, 8, 18, 8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search tools and commands")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("magnify"), QLineEdit.LeadingPosition)
        self.search.setMaximumWidth(520)
        self.search.textChanged.connect(self._filter)
        tl.addWidget(self.search, 1)
        tl.addStretch(1)
        outer.addWidget(top)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll, 1)
        body = QWidget()
        scroll.setWidget(body)
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(40, 24, 24, 24)
        self.lay.setSpacing(8)
        self._cells: list[_ToolCell] = []
        self._groups: list[tuple[QLabel, QWidget, QGridLayout, list]] = []
        for gkey, title in GROUPS:
            tools = [t for t in available(win) if t.group == gkey]
            if not tools:
                continue
            head = QLabel(title)
            head.setProperty("heading", True)
            box = QWidget()
            grid = QGridLayout(box)
            grid.setContentsMargins(0, 6, 0, 18)
            grid.setSpacing(6)
            cells = [_ToolCell(win, t) for t in tools]
            self._cells += cells
            self.lay.addWidget(head)
            self.lay.addWidget(box)
            self._groups.append((head, box, grid, cells))
        self.cmd_head = QLabel("Commands")
        self.cmd_head.setProperty("heading", True)
        self.commands = QListWidget()
        self.commands.setMinimumHeight(240)
        self.commands.itemClicked.connect(self._run_command)
        self.lay.addWidget(self.cmd_head)
        self.lay.addWidget(self.commands)
        self.cmd_head.hide()
        self.commands.hide()
        self.lay.addStretch(1)
        self._cols = 0
        self._arrange()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._arrange()

    def _arrange(self) -> None:
        cols = max(2, min(self.COLS, (self.width() - 64) // 156))
        q = self.search.text().lower().split()
        for head, box, grid, cells in self._groups:
            shown = [c for c in cells if all(w in f"{c.tool.title} {i18n.tr(c.tool.title)} {c.tool.words}".lower() for w in q)]
            while grid.count():
                grid.takeAt(0)
            for c in cells:
                c.setVisible(c in shown)
            for i, c in enumerate(shown):
                grid.addWidget(c, i // cols, i % cols)
            grid.setColumnStretch(self.COLS + 1, 1)
            head.setVisible(bool(shown))
            box.setVisible(bool(shown))

    def _filter(self, text: str) -> None:
        self._arrange()
        q = text.lower().split()
        self.commands.clear()
        if q:
            for key, a in self.win.actions.items():
                name = "&".join(x.replace("&", "") for x in a.text().split("&&"))
                if a.isEnabled() and name and all(w in f"{name} {a.property('keywords') or ''}".lower() for w in q):
                    it = QListWidgetItem(a.icon(), name)
                    it.setData(Qt.UserRole, key)
                    self.commands.addItem(it)
        self.cmd_head.setVisible(self.commands.count() > 0)
        self.commands.setVisible(self.commands.count() > 0)

    def _run_command(self, item) -> None:
        if self.win.tab() is not None:
            self.win.show_document()
        self.win.actions[item.data(Qt.UserRole)].trigger()


class ToolsPane(QWidget):
    """Tool list on the right, with a search box; the thin strip on its left edge hides / shows it."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self._active: str | None = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.handle = QToolButton()
        self.handle.setProperty("panehandle", True)
        self.handle.setFixedWidth(14)
        self.handle.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.handle.setToolTip("Show or hide the tool list (Shift+F4)")
        self.handle.clicked.connect(self.toggle)
        row.addWidget(self.handle)
        self.body = QFrame()
        self.body.setProperty("toolspane", True)
        self.body.setFixedWidth(236)
        row.addWidget(self.body)
        lay = QVBoxLayout(self.body)
        lay.setContentsMargins(14, 14, 10, 8)
        lay.setSpacing(4)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search tools")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.rebuild())
        lay.addWidget(self.search)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(scroll, 1)
        host = QWidget()
        scroll.setWidget(host)
        self.list = QVBoxLayout(host)
        self.list.setContentsMargins(0, 6, 0, 6)
        self.list.setSpacing(2)
        more = QToolButton()
        more.setText("More tools")
        more.setIcon(icons.icon("plus-circle-outline", icons.accent()))
        more.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        more.setProperty("paneitem", True)
        more.clicked.connect(win.show_tools)
        lay.addWidget(more)
        self._buttons: dict[str, QToolButton] = {}
        self.set_open(win.settings.get("tools/open", True))

    def rebuild(self) -> None:
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._buttons = {}
        q = self.search.text().lower().split()
        tools = {t.key: t for t in available(self.win)}
        keys = list(tools) if q else [k for k in pane_keys(self.win) if k in tools]
        for key in keys:
            t = tools[key]
            if q and not all(w in f"{t.title} {i18n.tr(t.title)} {t.words}".lower() for w in q):
                continue
            b = QToolButton()
            b.setText("  " + t.title.replace("&", "&&"))
            b.setIcon(icons.icon(t.icon, t.color))
            b.setIconSize(QSize(24, 24))
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setCheckable(True)
            b.setChecked(key == self._active)
            b.setProperty("paneitem", True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, tool=t: self._click(tool))
            self.list.addWidget(b)
            self._buttons[key] = b
        self.list.addStretch(1)

    def _click(self, tool: ToolDef) -> None:
        self.mark(None)
        run(self.win, tool)

    def mark(self, key: str | None) -> None:
        """Highlight the tool whose tool bar is open."""
        self._active = key
        for k, b in self._buttons.items():
            b.setChecked(k == key)

    def is_open(self) -> bool:
        return not self.body.isHidden()

    def set_open(self, on: bool) -> None:
        self.body.setVisible(on)
        self.handle.setArrowType(Qt.RightArrow if on else Qt.LeftArrow)

    def toggle(self) -> None:
        self.set_open(not self.is_open())
        self.win.settings.set("tools/open", self.is_open())
