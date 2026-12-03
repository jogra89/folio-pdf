"""Main application window."""
from __future__ import annotations

import os
from urllib.parse import urlparse

import pymupdf as fitz
from PySide6.QtCore import QFileSystemWatcher, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QSizePolicy,
                               QStackedWidget, QTableWidget, QTableWidgetItem, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from folio import APP_NAME, __version__
from folio.core.document import DocumentError, PasswordRequired, PdfDocument, cleanup_undo_dir
from folio.ui import icons, theme
from folio.ui.appicon import app_icon
from folio.ui.command_palette import CommandPalette
from folio.ui.doc_tab import DocumentTab
from folio.ui.home import HomeView
from folio.ui.doctabs import DocTabs
from folio.ui.ribbon import Ribbon
from folio.util import IMAGE_EXTS, MUPDF_DOC_EXTS, human_size, reveal_in_file_manager

OPEN_FILTER = ("All supported files (*.pdf *.xps *.oxps *.epub *.mobi *.fb2 *.cbz *.svg "
               + " ".join(f"*{e}" for e in sorted(IMAGE_EXTS)) + ");;"
               "PDF files (*.pdf);;Images (" + " ".join(f"*{e}" for e in sorted(IMAGE_EXTS)) + ");;"
               "E-books & XPS (*.epub *.mobi *.fb2 *.xps *.oxps *.cbz);;All files (*)")


class MainWindow(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.actions: dict[str, QAction] = {}
        self._doc_actions: list[QAction] = []
        self._self_saves: dict[str, float] = {}
        self._presentation: dict | None = None
        self._palette: CommandPalette | None = None
        self.tab_hooks: list = []          # called with each new DocumentTab (features connect signals)
        self.tab_change_hooks: list = []   # called with the current tab (or None) when it changes
        self.populate_organize_toolbar = None
        from folio.ui.jobs import JobManager
        self.jobs = JobManager(self)
        QTimer.singleShot(2500, self.jobs.warm_up)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1320, 880)
        self.setAcceptDrops(True)
        self.setDocumentMode(True)

        self._build_central()
        self._build_actions()
        self._build_menus()
        self._build_toolbars()
        self._build_statusbar()
        from folio.ui.features import install_all
        install_all(self)
        self._build_tools()

        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._file_changed)
        geo = self.settings.get("window/geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        self.home.refresh()
        self._rebuild_recent_menu()
        self._update_ui()
        from folio.ui import i18n
        if i18n.language() != "en":
            i18n.translate_actions(self)

    # ================================================================ building
    def _build_central(self) -> None:
        self.stack = QStackedWidget()
        self.home = HomeView(self.settings)
        self.home.openPath.connect(lambda p: self.open_paths([p]))
        self.tabs = DocTabs()
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.bar.tabBarClicked.connect(lambda i: i >= 0 and self.show_document())
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.tabs)
        host = QWidget()
        self._host_lay = QHBoxLayout(host)
        self._host_lay.setContentsMargins(0, 0, 0, 0)
        self._host_lay.setSpacing(0)
        self._host_lay.addWidget(self.stack, 1)
        self.setCentralWidget(host)
        self.tools_view = None
        self.tools_pane = None

    def _build_tools(self) -> None:
        """The Tools page and the tool list on the right (after all features are installed)."""
        from folio.ui.toolcenter import ToolsPane, ToolsView
        self.tools_pane = ToolsPane(self)
        self._host_lay.addWidget(self.tools_pane)
        self.tools_view = ToolsView(self)
        self.stack.addWidget(self.tools_view)
        self.tools_pane.rebuild()
        self.ribbon.closed.connect(self._tool_closed)
        self.stack.currentChanged.connect(lambda _i: self._sync_mode())
        self._sync_mode()

    def _tool_closed(self) -> None:
        self.tools_pane.mark(None)
        self.set_tool("select")

    def show_tools(self) -> None:
        self.stack.setCurrentWidget(self.tools_view)
        self._update_ui()

    def show_document(self) -> None:
        if self.tabs.count():
            self.stack.setCurrentWidget(self.tabs)
            self._update_ui()

    def _sync_mode(self) -> None:
        """Home and Tools are full pages: the document tool bars only belong to documents."""
        w = self.stack.currentWidget()
        doc = w is self.tabs
        self.home_btn.setChecked(w is self.home)
        self.tools_btn.setChecked(w is self.tools_view)
        self.main_toolbar.setVisible(doc and self._presentation is None)
        self.ribbon.setVisible(doc and self.ribbon.current is not None and self._presentation is None)
        self.tools_pane.setVisible(w is not self.home and self._presentation is None)
        bar = self.tabs.bar
        if bar.property("inactive") != (not doc):
            bar.setProperty("inactive", not doc)
            bar.style().unpolish(bar)
            bar.style().polish(bar)

    def add_action(self, key: str, text: str, slot=None, shortcut=None, icon: str | None = None,
                   tip: str | None = None, checkable: bool = False, category: str = "",
                   needs_doc: bool = True, keywords: str = "") -> QAction:
        a = QAction(text, self)
        if icon:
            icons.bind(a, icon)
        if shortcut:
            seqs = shortcut if isinstance(shortcut, (list, tuple)) else [shortcut]
            a.setShortcuts([QKeySequence(s) for s in seqs])
        sc = a.shortcut().toString(QKeySequence.NativeText)
        a.setToolTip((tip or text.replace("&", "").replace("…", "")) + (f"  ({sc})" if sc else ""))
        a.setCheckable(checkable)
        a.setProperty("category", category)
        a.setProperty("keywords", keywords)
        if slot is not None:
            if checkable:
                a.triggered.connect(slot)
            else:
                a.triggered.connect(lambda _checked=False, f=slot: f())
        self.actions[key] = a
        self.addAction(a)
        if needs_doc:
            self._doc_actions.append(a)
        return a

    def _build_actions(self) -> None:
        A = self.add_action
        # File
        A("home", "Home", self.show_home, icon="home-outline", category="File", needs_doc=False)
        A("open", "&Open…", self.open_dialog, QKeySequence.Open, "folder-open-outline", category="File",
          needs_doc=False)
        A("save", "&Save", self.save, QKeySequence.Save, "content-save-outline", category="File")
        A("save_as", "Save &As…", self.save_as, "Ctrl+Shift+S", "content-save-edit-outline", category="File")
        A("save_copy", "Save a Cop&y…", self.save_copy, None, "content-copy", category="File")
        A("reload", "&Reload from Disk", lambda: self.reload_tab(self.tab()), "F5", "refresh", category="File")
        A("print", "&Print…", self.print_doc, QKeySequence.Print, "printer-outline", category="File")
        A("properties", "Document &Properties…", self.show_properties, "Ctrl+D", "information-outline",
          category="File")
        A("reveal", "Show in &Folder", self.reveal, None, "folder-open-outline", category="File")
        A("close", "&Close", lambda: self.close_tab(self.tabs.currentIndex()), "Ctrl+W", "close",
          category="File")
        A("close_all", "Close A&ll", self.close_all, "Ctrl+Shift+W", category="File")
        A("exit", "E&xit", self.close, "Ctrl+Q", category="File", needs_doc=False)
        # Edit
        A("undo", "&Undo", self.undo, QKeySequence.Undo, "undo", category="Edit")
        A("redo", "&Redo", self.redo, ["Ctrl+Y", "Ctrl+Shift+Z"], "redo", category="Edit")
        A("copy", "&Copy", lambda: self.view() and self.view().copy_selection(), QKeySequence.Copy,
          "content-copy", category="Edit")
        A("select_all", "Select &All Text", lambda: self.view() and self.view().select_all(), QKeySequence.SelectAll,
          "select-all", category="Edit")
        A("find", "&Find…", lambda: self.tab() and self.tab().open_find(), QKeySequence.Find, "magnify",
          category="Edit", keywords="search")
        A("find_next", "Find &Next", lambda: self.tab() and self.tab().search.next(), "F3", "chevron-down",
          category="Edit")
        A("find_prev", "Find Pre&vious", lambda: self.tab() and self.tab().search.prev(), "Shift+F3", "chevron-up",
          category="Edit")
        A("search_panel", "Advanced &Search…", self.show_search_panel, "Ctrl+Shift+F", "text-search",
          category="Edit", keywords="find all results")
        # View
        A("zoom_in", "Zoom &In", lambda: self.view() and self.view().zoom_in(), ["Ctrl+=", "Ctrl++"],
          "magnify-plus-outline", category="View")
        A("zoom_out", "Zoom &Out", lambda: self.view() and self.view().zoom_out(), "Ctrl+-",
          "magnify-minus-outline", category="View")
        A("actual_size", "&Actual Size", lambda: self.view() and self.view().set_zoom(1.0), "Ctrl+1",
          "numeric-1-box-outline", category="View", keywords="100%")
        A("fit_width", "Fit &Width", lambda: self.view() and self.view().set_fit("width"), "Ctrl+2",
          "arrow-expand-horizontal", category="View")
        A("fit_page", "Fit &Page", lambda: self.view() and self.view().set_fit("page"), "Ctrl+0",
          "fit-to-page-outline", category="View")
        grp = QActionGroup(self)
        for key, text, icon in (("continuous", "Continuous Scrolling", "view-sequential-outline"),
                                ("facing", "Two-Page View", "book-open-page-variant-outline"),
                                ("cover", "Two-Page with Cover", "book-open-outline"),
                                ("single", "Single Page", "file-document-outline")):
            a = A(f"mode_{key}", text, lambda checked, k=key: checked and self.view() and self.view().set_layout_mode(k),
                  icon=icon, checkable=True, category="View", keywords="layout page display")
            grp.addAction(a)
        A("rotate_cw", "Rotate View Clockwise", lambda: self.view() and self.view().rotate_view(90),
          "Ctrl+Shift+=", "rotate-right", category="View")
        A("rotate_ccw", "Rotate View Counterclockwise", lambda: self.view() and self.view().rotate_view(-90),
          "Ctrl+Shift+-", "rotate-left", category="View")
        cgrp = QActionGroup(self)
        for key, text, icon in (("normal", "Normal Page Colors", "file-document-outline"),
                                ("dark", "Night Mode (Dark Pages)", "weather-night"),
                                ("sepia", "Sepia Reading Mode", "book-open-variant")):
            a = A(f"color_{key}", text, lambda checked, k=key: checked and self._set_color_mode(k), icon=icon,
                  checkable=True, category="View", keywords="dark invert reading")
            cgrp.addAction(a)
        self.actions["color_normal"].setChecked(True)
        tgrp = QActionGroup(self)
        for key, text in (("system", "Use System Theme"), ("light", "Light Theme"), ("dark", "Dark Theme")):
            a = A(f"theme_{key}", text, lambda checked, k=key: checked and self.set_theme(k), checkable=True,
                  category="View", needs_doc=False, keywords="appearance")
            tgrp.addAction(a)
        lgrp = QActionGroup(self)
        from folio.ui import i18n
        for key, text in i18n.LANGUAGES:
            a = A(f"lang_{key}", text, lambda checked, k=key: checked and self.set_language(k), checkable=True,
                  category="View", needs_doc=False, keywords="language greek english ελληνικά γλώσσα")
            a.setChecked(self.settings.get("language", "system") == key)
            lgrp.addAction(a)
        self.actions[f"theme_{self.settings.get('theme', 'system')}"].setChecked(True)
        A("toggle_theme", "Toggle Light/Dark Theme", self.toggle_theme, "Ctrl+Shift+L",
          "theme-light-dark", category="View", needs_doc=False)
        A("sidebar", "Show/Hide &Sidebar", lambda: self.tab() and self.tab().toggle_sidebar(), "F4",
          "dock-left", category="View")
        A("thumbnails", "Page &Thumbnails", lambda: self._show_panel("thumbs"), "Ctrl+Alt+T",
          "view-grid-outline", category="View")
        A("bookmarks", "&Bookmarks", lambda: self._show_panel("outline"), "Ctrl+Alt+B",
          "bookmark-multiple-outline", category="View", keywords="outline toc contents")
        A("tools_page", "All &Tools", self.show_tools, "Ctrl+Alt+Home", "toolbox-outline", category="View",
          needs_doc=False)
        A("tools_pane", "Tool &List on the Right", lambda: self.tools_pane.toggle(), "Shift+F4", "dock-right",
          category="View")
        A("fullscreen", "&Full Screen", self.toggle_fullscreen, "F11", "fullscreen", checkable=False,
          category="View", needs_doc=False)
        A("presentation", "&Presentation Mode", self.toggle_presentation, "Ctrl+L", "presentation",
          category="View", keywords="slideshow read mode")
        self.actions["exit_presentation"] = QAction("Exit Presentation", self)
        self.actions["exit_presentation"].setShortcut("Esc")
        self.actions["exit_presentation"].setEnabled(False)
        self.actions["exit_presentation"].triggered.connect(self.toggle_presentation)
        self.addAction(self.actions["exit_presentation"])
        # Tools
        tool_grp = self.tool_group = QActionGroup(self)
        for key, text, sc, icon in (("select", "Select Text Tool", "V", "cursor-text"),
                                    ("hand", "Hand Tool", "H", "hand-back-right-outline"),
                                    ("zoom", "Marquee Zoom Tool", "Z", "select-drag"),
                                    ("snapshot", "Snapshot Tool", "Alt+S", "camera-outline")):
            a = A(f"tool_{key}", text, lambda checked, k=key: checked and self.set_tool(k), sc, icon,
                  checkable=True, category="Tools")
            tool_grp.addAction(a)
        self.actions["tool_select"].setChecked(True)
        # Go
        A("next_page", "Next Page", lambda: self.view() and self.view().next_page(), "Ctrl+PgDown",
          "chevron-right", category="Go")
        A("prev_page", "Previous Page", lambda: self.view() and self.view().prev_page(), "Ctrl+PgUp",
          "chevron-left", category="Go")
        A("first_page", "First Page", lambda: self.view() and self.view().goto_page(0), "Ctrl+Home",
          "page-first", category="Go")
        A("last_page", "Last Page", lambda: self.view() and self.view().goto_page(self.view().page_count - 1),
          "Ctrl+End", "page-last", category="Go")
        A("goto", "&Go to Page…", self.focus_page_box, ["Ctrl+G", "Ctrl+Shift+N"], "page-next-outline",
          category="Go")
        A("back", "Previous View", lambda: self.view() and self.view().go_back(), "Alt+Left", "arrow-left",
          category="Go")
        A("forward", "Next View", lambda: self.view() and self.view().go_forward(), "Alt+Right", "arrow-right",
          category="Go")
        # Help
        A("palette", "Command Palette…", self.show_palette, ["Ctrl+K", "Ctrl+Shift+P"], "apple-keyboard-command",
          category="Help", needs_doc=False, keywords="search tools commands")
        A("shortcuts", "Keyboard Shortcuts", self.show_shortcuts, "F1", "keyboard-outline", category="Help",
          needs_doc=False)
        A("about", f"About {APP_NAME}", self.show_about, None, "information-outline", category="Help",
          needs_doc=False)

    def _build_menus(self) -> None:
        mb = self.menuBar()
        a = self.actions
        self.menus: dict[str, QMenu] = {}
        m = self.menus["file"] = mb.addMenu("&File")
        m.addActions([a["open"]])
        self.recent_menu = m.addMenu(icons.icon("history"), "Open &Recent")
        m.addSeparator()
        self.menus["file_create"] = m.addMenu(icons.icon("file-plus-outline"), "Crea&te")
        self.menus["file_create"].menuAction().setVisible(False)
        m.addActions([a["save"], a["save_as"], a["save_copy"]])
        self.menus["file_export"] = m.addMenu(icons.icon("file-export-outline"), "&Export To")
        self.menus["file_export"].menuAction().setVisible(False)
        m.addSeparator()
        m.addActions([a["reload"], a["reveal"], a["properties"]])
        m.addSeparator()
        m.addAction(a["print"])
        m.addSeparator()
        m.addActions([a["close"], a["close_all"], a["exit"]])

        m = self.menus["edit"] = mb.addMenu("&Edit")
        m.addActions([a["undo"], a["redo"]])
        m.addSeparator()
        m.addActions([a["copy"], a["select_all"]])
        m.addSeparator()
        m.addActions([a["find"], a["find_next"], a["find_prev"], a["search_panel"]])

        m = self.menus["view"] = mb.addMenu("&View")
        m.addActions([a["zoom_in"], a["zoom_out"], a["actual_size"], a["fit_width"], a["fit_page"]])
        m.addSeparator()
        sub = m.addMenu("Page &Display")
        sub.addActions([a["mode_continuous"], a["mode_facing"], a["mode_cover"], a["mode_single"]])
        sub = m.addMenu("&Rotate View")
        sub.addActions([a["rotate_cw"], a["rotate_ccw"]])
        sub = m.addMenu("Page &Colors")
        sub.addActions([a["color_normal"], a["color_dark"], a["color_sepia"]])
        m.addSeparator()
        m.addActions([a["sidebar"], a["tools_pane"], a["tools_page"], a["thumbnails"], a["bookmarks"]])
        m.addSeparator()
        sub = m.addMenu("T&heme")
        sub.addActions([a["theme_system"], a["theme_light"], a["theme_dark"]])
        sub = m.addMenu("&Language")
        sub.addActions([a["lang_system"], a["lang_en"], a["lang_el"]])
        m.addSeparator()
        m.addActions([a["fullscreen"], a["presentation"]])

        m = self.menus["go"] = mb.addMenu("&Go")
        m.addActions([a["first_page"], a["prev_page"], a["next_page"], a["last_page"]])
        m.addSeparator()
        m.addActions([a["goto"], a["back"], a["forward"]])

        m = self.menus["tools"] = mb.addMenu("&Tools")
        m.addActions([a["tool_select"], a["tool_hand"], a["tool_zoom"], a["tool_snapshot"]])
        m.addSeparator()

        m = self.menus["help"] = mb.addMenu("&Help")
        m.addActions([a["palette"], a["shortcuts"]])
        m.addSeparator()
        m.addAction(a["about"])

    def _build_toolbars(self) -> None:
        a = self.actions
        head = self.header = QToolBar("Tabs")
        head.setObjectName("header_toolbar")
        head.setProperty("header", True)
        head.setMovable(False)
        self.home_btn, self.tools_btn = QToolButton(), QToolButton()
        for btn, text, slot in ((self.home_btn, "Home", self.show_home), (self.tools_btn, "Tools", self.show_tools)):
            btn.setText(text)
            btn.setCheckable(True)
            btn.setProperty("headtab", True)
            btn.clicked.connect(lambda _c=False, f=slot: (f(), self._sync_mode()))
            head.addWidget(btn)
        head.addSeparator()
        self.tabs.bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        head.addWidget(self.tabs.bar)
        head.addAction(a["palette"])
        head.addAction(a["toggle_theme"])
        self.addToolBar(Qt.TopToolBarArea, head)
        self.addToolBarBreak()
        tb = self.main_toolbar = QToolBar("Main")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        tb.setIconSize(QSize(20, 20))
        self.addToolBar(Qt.TopToolBarArea, tb)
        tb.addActions([a["open"], a["save"], a["print"]])
        tb.addSeparator()
        tb.addActions([a["undo"], a["redo"]])
        tb.addSeparator()
        tb.addAction(a["sidebar"])
        tb.addSeparator()
        tb.addAction(a["prev_page"])
        self.page_edit = QLineEdit()
        self.page_edit.setFixedWidth(58)
        self.page_edit.setAlignment(Qt.AlignCenter)
        self.page_edit.setToolTip("Current page — type a number or page label and press Enter")
        self.page_edit.returnPressed.connect(self._goto_from_box)
        tb.addWidget(self.page_edit)
        self.page_total = QLabel(" / 0 ")
        self.page_total.setProperty("dim", True)
        tb.addWidget(self.page_total)
        tb.addAction(a["next_page"])
        tb.addSeparator()
        tb.addAction(a["zoom_out"])
        self.zoom_box = QComboBox()
        self.zoom_box.setEditable(True)
        self.zoom_box.setFixedWidth(104)
        self.zoom_box.addItems(["Fit width", "Fit page", "Actual size", "50%", "75%", "100%", "125%", "150%",
                                "200%", "300%", "400%", "800%"])
        self.zoom_box.setInsertPolicy(QComboBox.NoInsert)
        self.zoom_box.activated.connect(self._zoom_box_activated)
        self.zoom_box.lineEdit().returnPressed.connect(self._zoom_box_entered)
        tb.addWidget(self.zoom_box)
        tb.addAction(a["zoom_in"])
        tb.addActions([a["fit_width"], a["fit_page"]])
        tb.addSeparator()
        tb.addActions([a["tool_select"], a["tool_hand"]])
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        tb.addAction(a["find"])
        tb.addAction(a["tools_pane"])
        self.addToolBarBreak()
        self.ribbon = Ribbon(self)
        self.addToolBar(Qt.TopToolBarArea, self.ribbon)
        self.ribbon.add_category("view", "View")
        self.set_short_labels({"mode_continuous": "Scroll", "mode_facing": "Two pages", "mode_single": "Single page",
                               "rotate_ccw": "Rotate left", "rotate_cw": "Rotate right", "color_dark": "Night",
                               "color_sepia": "Sepia", "tool_zoom": "Marquee zoom", "tool_snapshot": "Snapshot",
                               "presentation": "Present"})
        for key in ("mode_continuous", "mode_facing", "mode_single", None, "rotate_ccw", "rotate_cw", None,
                    "color_dark", "color_sepia", None, "tool_zoom", "tool_snapshot", None, "presentation"):
            self.ribbon.add_tool("view", a[key] if key else None)

    def set_short_labels(self, labels: dict[str, str]) -> None:
        """Short button captions for the ribbon (menus and the palette keep the full text)."""
        for key, text in labels.items():
            if key in self.actions:
                self.actions[key].setIconText(text.replace("&&", "&").replace("&", "&&"))

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self.doc_info = QLabel("")
        self.doc_info.setProperty("dim", True)
        sb.addPermanentWidget(self.doc_info)

    # ================================================================ helpers
    def tab(self) -> DocumentTab | None:
        w = self.tabs.currentWidget()
        return w if isinstance(w, DocumentTab) else None

    def view(self):
        t = self.tab()
        return t.view if t else None

    def all_tabs(self) -> list[DocumentTab]:
        return [self.tabs.widget(i) for i in range(self.tabs.count()) if isinstance(self.tabs.widget(i), DocumentTab)]

    def _find_tab(self, path: str) -> DocumentTab | None:
        key = os.path.normcase(os.path.abspath(path))
        for t in self.all_tabs():
            if t.pdfdoc.path and os.path.normcase(t.pdfdoc.path) == key:
                return t
        return None

    def show_message(self, text: str, ms: int = 4000) -> None:
        self.statusBar().showMessage(text, ms)

    # ================================================================ open/close
    def open_dialog(self) -> None:
        start = self.settings.get("last_dir", os.path.expanduser("~"))
        paths, _ = QFileDialog.getOpenFileNames(self, "Open", start, OPEN_FILTER)
        if paths:
            self.settings.set("last_dir", os.path.dirname(paths[0]))
            self.open_paths(paths)

    def load_document(self, path: str) -> PdfDocument | None:
        password = None
        name = os.path.basename(path)
        for _ in range(5):
            try:
                return PdfDocument.open(path, password)
            except PasswordRequired as e:
                prompt = f"“{name}” is password protected.\nEnter the password to open it:"
                if e.wrong:
                    prompt = "Incorrect password, please try again.\n\n" + prompt
                text, ok = QInputDialog.getText(self, "Password required", prompt, QLineEdit.Password)
                if not ok:
                    return None
                password = text
            except DocumentError as e:
                QMessageBox.warning(self, "Cannot open file", str(e))
                self.settings.remove_recent(path)
                return None
        return None

    def open_paths(self, paths) -> None:
        opened = False
        for p in paths:
            p = os.path.abspath(p)
            existing = self._find_tab(p)
            if existing is not None:
                self.tabs.setCurrentWidget(existing)
                self.stack.setCurrentWidget(self.tabs)
                continue
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                pdfdoc = self.load_document(p)
            finally:
                QApplication.restoreOverrideCursor()
            if pdfdoc is None:
                continue
            tab = self.add_document(pdfdoc)
            state = self.settings.view_state(p) if self.settings.get("restore_position", True) else None
            tab.apply_view_state(state, self.settings.get("view/mode", "continuous"), "width")
            self.settings.add_recent(p)
            self._watch(p)
            opened = True
        if opened:
            self.home.refresh()
            self._rebuild_recent_menu()

    def add_document(self, pdfdoc: PdfDocument, index: int | None = None, activate: bool = True) -> DocumentTab:
        tab = DocumentTab(pdfdoc, self)
        tab.titleChanged.connect(lambda t=tab: self._refresh_tab_title(t))
        tab.modifiedChanged.connect(lambda _m, t=tab: (self._refresh_tab_title(t), self._update_ui()))
        tab.pageChanged.connect(lambda _p, t=tab: t is self.tab() and self._sync_page_box())
        tab.zoomChanged.connect(lambda _z, t=tab: t is self.tab() and self._sync_zoom_box())
        tab.message.connect(self.show_message)
        tab.documentChanged.connect(lambda _k, t=tab: t is self.tab() and self._update_ui())
        tab.view.externalLinkRequested.connect(self._external_link)
        tab.view.selectionChanged.connect(lambda _s, t=tab: t is self.tab() and self._update_ui())
        tab.view.historyChanged.connect(lambda t=tab: t is self.tab() and self._update_ui())
        tab.view.toolChanged.connect(lambda _n, t=tab: t is self.tab() and self._sync_tool_actions())
        tab.view.layoutChanged.connect(lambda t=tab: t is self.tab() and self._sync_page_box())
        if index is None:
            index = self.tabs.addTab(tab, icons.icon("file-pdf-box"), pdfdoc.display_name)
        else:
            index = self.tabs.insertTab(index, tab, icons.icon("file-pdf-box"), pdfdoc.display_name)
        self._refresh_tab_title(tab)
        for hook in self.tab_hooks:
            hook(tab)
        if activate:
            self.tabs.setCurrentIndex(index)
            self.stack.setCurrentWidget(self.tabs)
            tab.view.setFocus()
        self._update_ui()
        return tab

    def close_tab(self, index: int) -> bool:
        tab = self.tabs.widget(index)
        if not isinstance(tab, DocumentTab):
            return True
        if not self._maybe_save(tab):
            return False
        if tab.pdfdoc.path:
            self.settings.set_view_state(tab.pdfdoc.path, tab.view_state())
            self._unwatch(tab.pdfdoc.path)
        self.tabs.removeTab(index)
        tab.close_document()
        tab.deleteLater()
        if self.tabs.count() == 0:
            self.show_home()
        self._update_ui()
        return True

    def close_all(self) -> bool:
        while self.tabs.count():
            if not self.close_tab(self.tabs.count() - 1):
                return False
        return True

    def _maybe_save(self, tab: DocumentTab) -> bool:
        if not tab.pdfdoc.modified:
            return True
        self.tabs.setCurrentWidget(tab)
        r = QMessageBox.question(self, "Save changes?", f"Do you want to save the changes to “{tab.title}”?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if r == QMessageBox.Save:
            return self.save(tab)
        return r == QMessageBox.Discard

    def reload_tab(self, tab: DocumentTab | None) -> None:
        if tab is None or not tab.pdfdoc.path:
            return
        if tab.pdfdoc.modified:
            r = QMessageBox.question(self, "Reload", "Discard your unsaved changes and reload the file from disk?")
            if r != QMessageBox.Yes:
                return
        state = tab.view_state()
        index = self.tabs.indexOf(tab)
        path = tab.pdfdoc.path
        pdfdoc = self.load_document(path)
        if pdfdoc is None:
            return
        new_tab = self.add_document(pdfdoc, index=index)
        self.tabs.removeTab(self.tabs.indexOf(tab))
        tab.close_document()
        tab.deleteLater()
        new_tab.apply_view_state(state)
        self.show_message(f"Reloaded {os.path.basename(path)}")

    def show_home(self) -> None:
        self.home.refresh()
        self.stack.setCurrentWidget(self.home)
        self._update_ui()

    # ================================================================ saving
    def save(self, tab: DocumentTab | None = None) -> bool:
        tab = tab or self.tab()
        if tab is None:
            return False
        pd = tab.pdfdoc
        if not pd.path or pd.converted_from:
            return self.save_as(tab)
        return self._do_save(tab, pd.path)

    def _ask_save_path(self, tab: DocumentTab, title: str) -> str | None:
        pd = tab.pdfdoc
        base = pd.path or os.path.join(self.settings.get("last_dir", os.path.expanduser("~")), pd.display_name)
        suggested = os.path.splitext(base)[0] + ".pdf"
        path, _ = QFileDialog.getSaveFileName(self, title, suggested, "PDF files (*.pdf)")
        if not path:
            return None
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        return path

    def save_as(self, tab: DocumentTab | None = None) -> bool:
        tab = tab or self.tab()
        if tab is None:
            return False
        path = self._ask_save_path(tab, "Save As")
        if not path:
            return False
        old = tab.pdfdoc.path
        ok = self._do_save(tab, path)
        if ok and old and os.path.normcase(old) != os.path.normcase(path):
            self._unwatch(old)
        return ok

    def save_copy(self) -> None:
        tab = self.tab()
        if tab is None:
            return
        path = self._ask_save_path(tab, "Save a Copy")
        if path:
            try:
                tab.pdfdoc.save_copy(path)
                self.show_message(f"Saved a copy to {path}")
            except Exception as e:
                QMessageBox.critical(self, "Save failed", f"Could not save the copy:\n{e}")

    def _do_save(self, tab: DocumentTab, path: str) -> bool:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self._unwatch(path)
        try:
            written = tab.pdfdoc.save(path)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Save failed", f"Could not save “{os.path.basename(path)}”:\n\n{e}")
            self._watch(path)
            return False
        QApplication.restoreOverrideCursor()
        try:
            self._self_saves[os.path.normcase(written)] = os.path.getmtime(written)
        except OSError:
            pass
        self._watch(written)
        self.settings.add_recent(written)
        self._rebuild_recent_menu()
        self._refresh_tab_title(tab)
        self.tabs.setTabToolTip(self.tabs.indexOf(tab), written)
        self.show_message(f"Saved {os.path.basename(written)}")
        self._update_ui()
        return True

    # ================================================================ file watching
    def _watch(self, path: str | None) -> None:
        if path and os.path.exists(path) and path not in self._watcher.files():
            self._watcher.addPath(path)

    def _unwatch(self, path: str | None) -> None:
        if path and path in self._watcher.files():
            self._watcher.removePath(path)

    def _file_changed(self, path: str) -> None:
        QTimer.singleShot(500, lambda p=path: self._handle_file_change(p))

    def _handle_file_change(self, path: str) -> None:
        tab = self._find_tab(path)
        if tab is None:
            return
        if not os.path.exists(path):
            self.show_message(f"{os.path.basename(path)} was moved or deleted on disk", 6000)
            return
        key = os.path.normcase(path)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return
        self._watch(path)
        if self._self_saves.get(key) == mtime:
            return
        if tab.pdfdoc.modified:
            self.show_message(f"{os.path.basename(path)} changed on disk (you have unsaved changes)", 8000)
            return
        self._self_saves[key] = mtime
        self.reload_tab(tab)

    # ================================================================ ui sync
    def _on_tab_changed(self, _index: int) -> None:
        tab = self.tab()
        if tab is not None:
            self.stack.setCurrentWidget(self.tabs)
            tab.view.setFocus()
        for hook in self.tab_change_hooks:
            hook(tab)
        self._update_ui()

    def _refresh_tab_title(self, tab: DocumentTab) -> None:
        i = self.tabs.indexOf(tab)
        if i < 0:
            return
        title = tab.title + (" •" if tab.pdfdoc.modified else "")
        self.tabs.setTabText(i, title)
        self.tabs.setTabToolTip(i, tab.pdfdoc.path or tab.title)
        if tab is self.tab():
            self.setWindowTitle(f"{title} — {APP_NAME}")

    def _sync_page_box(self) -> None:
        v = self.view()
        if v is None:
            self.page_edit.setText("")
            self.page_total.setText(" / 0 ")
            return
        pd = v.pdfdoc
        self.page_edit.setText(pd.page_label(v.current_page))
        if pd.has_page_labels():
            self.page_total.setText(f" ({v.current_page + 1} of {v.page_count}) ")
        else:
            self.page_total.setText(f" / {v.page_count} ")
        self.actions["prev_page"].setEnabled(v.current_page > 0)
        self.actions["next_page"].setEnabled(v.current_page < v.page_count - 1)

    def _sync_zoom_box(self) -> None:
        v = self.view()
        if v is None:
            return
        self.zoom_box.blockSignals(True)
        self.zoom_box.setEditText(f"{round(v.zoom * 100)}%")
        self.zoom_box.blockSignals(False)

    def _sync_tool_actions(self) -> None:
        v = self.view()
        if v is None:
            return
        a = self.actions.get(f"tool_{v.tool.name}")
        if a is not None:
            a.setChecked(True)
        else:
            for k, act in self.actions.items():
                if k.startswith("tool_") and act.isCheckable():
                    act.setChecked(False)

    def _update_ui(self) -> None:
        tab = self.tab()
        has = tab is not None and self.stack.currentWidget() is self.tabs
        has_doc = tab is not None
        for a in self._doc_actions:
            a.setEnabled(has_doc)
        if has_doc:
            pd = tab.pdfdoc
            v = tab.view
            self.actions["undo"].setEnabled(pd.can_undo)
            self.actions["redo"].setEnabled(pd.can_redo)
            self.actions["undo"].setText(f"&Undo {pd.undo_label}" if pd.can_undo else "&Undo")
            self.actions["redo"].setText(f"&Redo {pd.redo_label}" if pd.can_redo else "&Redo")
            self.actions["copy"].setEnabled(v.has_selection())
            self.actions["back"].setEnabled(v.can_go_back())
            self.actions["forward"].setEnabled(v.can_go_forward())
            self.actions["reveal"].setEnabled(bool(pd.path))
            self.actions["reload"].setEnabled(bool(pd.path))
            self.actions[f"mode_{v.layout_mode}"].setChecked(True)
            self.actions[f"color_{v.color_mode}"].setChecked(True)
            self._sync_tool_actions()
            self._sync_page_box()
            self._sync_zoom_box()
            title = tab.title + (" •" if pd.modified else "")
            self.setWindowTitle(f"{title} — {APP_NAME}")
            parts = []
            fmt = (pd.doc.metadata or {}).get("format") or ""
            if fmt:
                parts.append(fmt)
            if pd.converted_from:
                parts.append(f"converted from {pd.converted_from}")
            if pd.path and os.path.exists(pd.path):
                parts.append(human_size(os.path.getsize(pd.path)))
            parts.append(f"{pd.page_count} pages")
            if pd.security and pd.security.get("encryption") == fitz.PDF_ENCRYPT_NONE:
                parts.append("🔓 security removed when saved")
            elif pd.security and pd.modified:
                parts.append("🔒 password protection applied when saved")
            elif pd.security or (pd.doc.metadata or {}).get("encryption"):
                parts.append("🔒 encrypted")
            self.doc_info.setText("  ·  ".join(parts) + "  ")
        else:
            self.setWindowTitle(APP_NAME)
            self.doc_info.setText("")
            self._sync_page_box()
        self.zoom_box.setEnabled(has_doc)
        self.page_edit.setEnabled(has_doc)

    # ================================================================ commands
    def undo(self) -> None:
        tab = self.tab()
        if tab and tab.pdfdoc.can_undo:
            label = tab.pdfdoc.undo()
            self.show_message(f"Undid: {label}")
            self._update_ui()

    def redo(self) -> None:
        tab = self.tab()
        if tab and tab.pdfdoc.can_redo:
            label = tab.pdfdoc.redo()
            self.show_message(f"Redid: {label}")
            self._update_ui()

    def set_tool(self, name: str) -> None:
        v = self.view()
        if v is None:
            return
        from folio.ui.tools import TOOLS
        cls = TOOLS.get(name)
        if cls is not None and v.tool.name != name:
            v.set_tool(cls(v))

    def _set_color_mode(self, mode: str) -> None:
        v = self.view()
        if v is not None:
            v.set_color_mode(mode)
            self.tab().thumbs.reset_thumbnails()

    def _show_panel(self, key: str) -> None:
        tab = self.tab()
        if tab:
            tab.sidebar.show_panel(key)

    def show_search_panel(self) -> None:
        tab = self.tab()
        if tab:
            tab.sidebar.show_panel("search")
            sel = tab.view.selected_text() if tab.view.has_selection() else None
            tab.search_panel.focus_search(sel if sel and "\n" not in sel else None)

    def focus_page_box(self) -> None:
        self.page_edit.setFocus()
        self.page_edit.selectAll()

    def _goto_from_box(self) -> None:
        v = self.view()
        if v is None:
            return
        text = self.page_edit.text().strip()
        pd = v.pdfdoc
        target = None
        if pd.has_page_labels():
            for i in range(pd.page_count):
                if pd.page_label(i) == text:
                    target = i
                    break
        if target is None and text.isdigit():
            target = int(text) - 1
        if target is not None and 0 <= target < v.page_count:
            v.goto_page(target)
            v.setFocus()
        else:
            self.show_message(f"No page “{text}”")
            self._sync_page_box()

    def _zoom_box_activated(self, index: int) -> None:
        v = self.view()
        if v is None:
            return
        text = self.zoom_box.itemText(index)
        if text == "Fit width":
            v.set_fit("width")
        elif text == "Fit page":
            v.set_fit("page")
        elif text == "Actual size":
            v.set_zoom(1.0)
        else:
            self._apply_zoom_text(text)
        v.setFocus()

    def _zoom_box_entered(self) -> None:
        self._apply_zoom_text(self.zoom_box.currentText())
        if self.view():
            self.view().setFocus()

    def _apply_zoom_text(self, text: str) -> None:
        v = self.view()
        try:
            z = float(text.strip().rstrip("%").replace(",", ".")) / 100.0
        except ValueError:
            self._sync_zoom_box()
            return
        if v is not None and z > 0:
            v.set_zoom(z)

    def print_doc(self) -> None:
        tab = self.tab()
        if tab:
            from folio.ui.printing import print_document
            print_document(self, tab.pdfdoc, tab.view.current_page, tab.thumbs.selected_pages() or None)

    def show_properties(self) -> None:
        tab = self.tab()
        if tab:
            from folio.ui.dialogs.properties import PropertiesDialog
            PropertiesDialog(tab.pdfdoc, tab.view.current_page, self).exec()

    def reveal(self) -> None:
        tab = self.tab()
        if tab and tab.pdfdoc.path:
            reveal_in_file_manager(tab.pdfdoc.path)

    def _external_link(self, lk: dict) -> None:
        kind = lk.get("kind")
        if kind == fitz.LINK_URI:
            uri = lk.get("uri", "")
            scheme = urlparse(uri).scheme.lower()
            if scheme in ("http", "https", "mailto"):
                QDesktopServices.openUrl(QUrl(uri))
            elif scheme:
                r = QMessageBox.question(self, "Open link?", f"This document wants to open:\n\n{uri}\n\nAllow?")
                if r == QMessageBox.Yes:
                    QDesktopServices.openUrl(QUrl(uri))
        elif kind in (fitz.LINK_GOTOR, fitz.LINK_LAUNCH):
            target = lk.get("file", "")
            tab = self.tab()
            if target and tab and tab.pdfdoc.path and not os.path.isabs(target):
                target = os.path.join(os.path.dirname(tab.pdfdoc.path), target)
            if target.lower().endswith(".pdf") and os.path.exists(target):
                self.open_paths([target])
                page = lk.get("page", -1)
                if page is not None and page >= 0 and self.view():
                    QTimer.singleShot(50, lambda: self.view() and self.view().goto_page(page))
            elif target:
                ext = os.path.splitext(target)[1].lower()
                if ext in (".exe", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs", ".js", ".msi", ".lnk"):
                    QMessageBox.warning(self, "Blocked", f"For your safety, Folio does not launch programs from documents:\n{target}")
                    return
                r = QMessageBox.question(self, "Open file?", f"This document links to:\n\n{target}\n\nOpen it?")
                if r == QMessageBox.Yes:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    # ================================================================ view modes
    def set_theme(self, mode: str) -> None:
        theme.apply_theme(QApplication.instance(), mode)
        self.settings.set("theme", mode)
        for t in self.all_tabs():
            t.view.viewport().update()
            t.thumbs.viewport().update()

    def set_language(self, code: str) -> None:
        self.settings.set("language", code)
        QMessageBox.information(self, "Language", "Restart Folio to change the language.")

    def toggle_theme(self) -> None:
        target = "light" if theme.is_dark() else "dark"
        self.actions[f"theme_{target}"].setChecked(True)
        self.set_theme(target)

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal() if not self._was_maximized else self.showMaximized()
        else:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()

    _was_maximized = False

    def toggle_presentation(self) -> None:
        tab = self.tab()
        if self._presentation is None:
            if tab is None:
                return
            v = tab.view
            self._presentation = {
                "tab": tab, "mode": v.layout_mode, "fit": v.fit_mode, "zoom": v.zoom,
                "sidebar": tab.sidebar.is_open(), "max": self.isMaximized(), "full": self.isFullScreen(),
                "page": v.current_page,
            }
            self.menuBar().hide()
            self.main_toolbar.hide()
            self.header.hide()
            self.ribbon.hide()
            self.tools_pane.hide()
            self.statusBar().hide()
            tab.sidebar.rail.hide()
            tab.sidebar.stack.hide()
            self.showFullScreen()
            v.set_presentation(True)
            v.set_layout_mode("single")
            QTimer.singleShot(50, lambda: (v.set_fit("page"), v.goto_page(self._presentation["page"], record=False)))
            self.actions["exit_presentation"].setEnabled(True)
        else:
            st = self._presentation
            self._presentation = None
            self.actions["exit_presentation"].setEnabled(False)
            self.menuBar().show()
            self.main_toolbar.show()
            self.header.show()
            self.statusBar().show()
            self._sync_mode()
            t = st["tab"]
            if t in self.all_tabs():
                page = t.view.current_page
                t.sidebar.rail.show()
                if st["sidebar"]:
                    t.sidebar.show_panel(t.sidebar.current or "thumbs")
                t.view.set_presentation(False)
                t.view.set_layout_mode(st["mode"])
                if st["fit"]:
                    t.view.set_fit(st["fit"])
                else:
                    t.view.set_zoom(st["zoom"])
                t.view.goto_page(page, record=False)
            if not st["full"]:
                self.showMaximized() if st["max"] else self.showNormal()

    # ================================================================ dialogs
    def show_palette(self) -> None:
        acts = [a for k, a in self.actions.items() if k != "exit_presentation"]
        self._palette = CommandPalette(acts, self)
        self._palette.popup()

    def show_shortcuts(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Keyboard shortcuts")
        dlg.resize(560, 620)
        lay = QVBoxLayout(dlg)
        table = QTableWidget()
        rows = [(a.property("category") or "", a.text().replace("&", ""), a.shortcut().toString(QKeySequence.NativeText))
                for a in self.actions.values() if not a.shortcut().isEmpty()]
        rows += [("View", "Scroll / next page", "Arrows, PgUp/PgDn, Space"), ("View", "Temporary hand tool", "Hold Space"),
                 ("View", "Zoom with mouse wheel", "Ctrl + Wheel"), ("Edit", "Column (rectangle) text selection", "Alt + Drag"),
                 ("Edit", "Select word / line", "Double / triple click")]
        rows.sort()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Category", "Command", "Shortcut"])
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                table.setItem(r, c, QTableWidgetItem(val))
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.verticalHeader().hide()
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(table)
        dlg.exec()

    def show_about(self) -> None:
        QMessageBox.about(self, f"About {APP_NAME}", (
            f"<h2>{APP_NAME} {__version__}</h2>"
            "<p>A fast PDF reader &amp; editor with excellent OCR, merge/split and conversion tools.</p>"
            f"<p>Rendering by MuPDF {fitz.VersionFitz} (PyMuPDF {fitz.VersionBind}), UI by Qt.</p>"
            "<p>Licensed under the GNU AGPL v3.</p>"))

    # ================================================================ window events
    def _rebuild_recent_menu(self) -> None:
        self.recent_menu.clear()
        files = self.settings.recent_files()
        for i, path in enumerate(files[:15]):
            a = self.recent_menu.addAction(f"&{i + 1 if i < 9 else chr(ord('A') + i - 9)}  {os.path.basename(path)}")
            a.setToolTip(path)
            a.triggered.connect(lambda _c=False, p=path: self.open_paths([p]))
        if not files:
            a = self.recent_menu.addAction("(no recent files)")
            a.setEnabled(False)
        self.recent_menu.addSeparator()
        self.recent_menu.addAction("Clear Recent Files", lambda: (self.settings.clear_recent(),
                                                                  self._rebuild_recent_menu(), self.home.refresh()))

    def dragEnterEvent(self, ev) -> None:
        if ev.mimeData().hasUrls() and any(u.isLocalFile() for u in ev.mimeData().urls()):
            ev.acceptProposedAction()

    def dropEvent(self, ev) -> None:
        paths = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
        files = [p for p in paths if os.path.isfile(p)]
        if files:
            self.open_paths(files)
            ev.acceptProposedAction()

    def closeEvent(self, ev) -> None:
        if self._presentation is not None:
            self.toggle_presentation()
        for tab in self.all_tabs():
            if not self._maybe_save(tab):
                ev.ignore()
                return
        for tab in self.all_tabs():
            if tab.pdfdoc.path:
                self.settings.set_view_state(tab.pdfdoc.path, tab.view_state())
            tab.close_document()
        self.settings.set("window/geometry", self.saveGeometry())
        self.settings.sync()
        self.jobs.shutdown()
        cleanup_undo_dir()
        ev.accept()

    def activate_from_other_instance(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
