"""Light/dark themes: Fusion style + palette + a compact stylesheet."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from folio.ui import icons

LIGHT = {
    "window": "#f3f4f6", "panel": "#ffffff", "alt": "#f8f9fb", "text": "#1c1e21", "dim": "#666b74",
    "border": "#dcdee3", "hover": "#eceef2", "pressed": "#e2e5ea", "accent": "#6d28d9",
    "accent_soft": "#ede4fd", "accent_text": "#ffffff", "canvas": "#e4e6ea", "page_shadow": "#00000026",
    "icon": "#3d4149", "icon_disabled": "#b4b7bd", "danger": "#d92d20", "ok": "#12805c",
    "selection": "#6e9cff", "search": "#ffd84d", "search_current": "#ff9a1f", "tooltip": "#1f2328",
}
DARK = {
    "window": "#1b1c1f", "panel": "#232428", "alt": "#2a2b30", "text": "#e8e9ec", "dim": "#9b9fa8",
    "border": "#36383e", "hover": "#2f3136", "pressed": "#3a3c42", "accent": "#b08cff",
    "accent_soft": "#3d2c66", "accent_text": "#0d0e12", "canvas": "#121315", "page_shadow": "#00000080",
    "icon": "#d6d8dd", "icon_disabled": "#5d6068", "danger": "#ff6b5f", "ok": "#4ccf97",
    "selection": "#4d7dff", "search": "#ffd84d", "search_current": "#ff9a1f", "tooltip": "#0d0e10",
}

_current: dict = LIGHT
_mode = "light"


def colors() -> dict:
    return _current


def is_dark() -> bool:
    return _mode == "dark"


def system_prefers_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return False


def apply_theme(app: QApplication, mode: str = "system") -> str:
    """Apply 'light', 'dark' or 'system'. Returns the effective mode."""
    global _current, _mode
    effective = ("dark" if system_prefers_dark() else "light") if mode == "system" else mode
    _mode = effective
    c = _current = DARK if effective == "dark" else LIGHT
    app.setStyle(QStyleFactory.create("Fusion"))
    pal = QPalette()
    roles = {
        QPalette.Window: c["window"], QPalette.WindowText: c["text"], QPalette.Base: c["panel"],
        QPalette.AlternateBase: c["alt"], QPalette.Text: c["text"], QPalette.Button: c["panel"],
        QPalette.ButtonText: c["text"], QPalette.ToolTipBase: c["tooltip"], QPalette.ToolTipText: "#f5f6f8",
        QPalette.Highlight: c["accent"], QPalette.HighlightedText: c["accent_text"],
        QPalette.PlaceholderText: c["dim"], QPalette.Link: c["accent"], QPalette.BrightText: c["danger"],
        QPalette.Mid: c["border"], QPalette.Dark: c["border"], QPalette.Light: c["panel"],
        QPalette.Midlight: c["hover"], QPalette.Shadow: "#000000",
    }
    for role, col in roles.items():
        pal.setColor(QPalette.All, role, QColor(col))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(c["icon_disabled"]))
    app.setPalette(pal)
    app.setStyleSheet(_stylesheet(c))
    icons.set_colors(c["icon"], c["icon_disabled"], c["accent"])
    return effective


def _image(name: str, color: str) -> str:
    """An icon as a picture file: style sheets can only show pictures from files."""
    from folio.util import app_data_dir
    path = app_data_dir() / "theme" / f"{name}-{color.lstrip('#')}.png"
    try:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            icons.icon(name, color).pixmap(48, 48).save(str(path), "PNG")
    except OSError:
        return "none"
    return f'url("{path.as_posix()}")'


def _stylesheet(c: dict) -> str:
    box = "#7d828c" if c is DARK else "#8b909a"      # an empty tick box must be easy to see
    return f"""
QMainWindow, QDialog {{ background: {c['window']}; }}
QToolTip {{ background: {c['tooltip']}; color: #f5f6f8; border: none; padding: 5px 8px; border-radius: 6px; }}
QMenuBar {{ background: {c['panel']}; border-bottom: 1px solid {c['border']}; padding: 1px 4px; }}
QMenuBar::item {{ padding: 5px 10px; border-radius: 6px; background: transparent; }}
QMenuBar::item:selected {{ background: {c['hover']}; }}
QMenu {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 6px 28px 6px 26px; border-radius: 6px; }}
QMenu::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; }}
QMenu::item:disabled {{ color: {c['icon_disabled']}; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 5px 8px; }}
QMenu::icon {{ padding-left: 6px; }}
QToolBar {{ background: {c['panel']}; border: none; border-bottom: 1px solid {c['border']}; spacing: 2px; padding: 3px 6px; }}
QToolBar::separator {{ background: {c['border']}; width: 1px; margin: 6px 5px; }}
QToolButton {{ border: 1px solid transparent; border-radius: 6px; padding: 4px; color: {c['text']}; background: transparent; }}
QToolButton:hover {{ background: {c['hover']}; }}
QToolButton:pressed {{ background: {c['pressed']}; }}
QToolButton:checked {{ background: {c['accent_soft']}; color: {c['accent']}; }}
QToolButton:disabled {{ color: {c['icon_disabled']}; }}
QToolButton[ribbon="true"] {{ padding: 4px 6px; min-width: 54px; font-size: 11px; }}
QToolButton[railtab="true"] {{ padding: 7px; border-radius: 8px; }}
QToolButton[categorytab="true"] {{ padding: 5px 12px; border-radius: 15px; font-weight: 500; }}
QToolButton[categorytab="true"]:checked {{ background: {c['accent']}; color: {c['accent_text']}; }}
QToolBar[header="true"] {{ background: {c['window']}; padding: 0 6px; spacing: 0; }}
QToolButton[headtab="true"] {{ padding: 9px 16px; border-radius: 0; font-size: 13px; border-bottom: 2px solid transparent; }}
QToolButton[headtab="true"]:checked {{ background: {c['panel']}; color: {c['text']}; border-bottom: 2px solid {c['accent']}; }}
QTabBar[inactive="true"]::tab:selected {{ background: transparent; color: {c['dim']}; border-color: transparent; }}
QToolButton[openbtn="true"] {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 3px; padding: 3px 22px 3px 10px; }}
QToolButton[openbtn="true"]:hover {{ background: {c['hover']}; }}
QToolButton[openbtn="true"]::menu-button {{ border-left: 1px solid {c['border']}; width: 18px; }}
QToolButton[paneitem="true"] {{ text-align: left; padding: 8px 8px; border-radius: 6px; font-size: 13px; }}
QToolButton[paneitem="true"]:checked {{ background: {c['accent_soft']}; color: {c['text']}; }}
QToolButton[panehandle="true"] {{ border-radius: 0; background: {c['alt']}; border-left: 1px solid {c['border']}; padding: 0; }}
QFrame[toolspane="true"] {{ background: {c['panel']}; border-left: 1px solid {c['border']}; }}
QFrame[toolspane="true"] QWidget {{ background: transparent; }}
QFrame[toolspane="true"] QLineEdit {{ background: {c['alt']}; }}
QLabel[toolname="true"] {{ font-size: 14px; font-weight: 600; padding: 0 12px 0 6px; }}
QPushButton {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 7px; padding: 6px 14px; color: {c['text']}; }}
QPushButton:hover {{ background: {c['hover']}; }}
QPushButton:pressed {{ background: {c['pressed']}; }}
QPushButton:default, QPushButton[accent="true"] {{ background: {c['accent']}; color: {c['accent_text']}; border-color: {c['accent']}; }}
QPushButton:disabled {{ color: {c['icon_disabled']}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit, QDateEdit {{
    background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 7px; padding: 4px 7px;
    color: {c['text']}; selection-background-color: {c['accent']}; selection-color: {c['accent_text']}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {c['accent']}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: {_image("chevron-down", c['icon'])}; width: 16px; height: 16px; }}
QComboBox::down-arrow:disabled {{ image: {_image("chevron-down", c['icon_disabled'])}; }}
QCheckBox::indicator, QGroupBox::indicator, QListView::indicator, QTreeView::indicator, QTableView::indicator {{
    width: 14px; height: 14px; border: 1px solid {box}; border-radius: 4px; background: {c['panel']}; }}
QCheckBox::indicator:hover, QListView::indicator:hover, QTreeView::indicator:hover {{ border-color: {c['accent']}; }}
QCheckBox::indicator:checked, QGroupBox::indicator:checked, QListView::indicator:checked, QTreeView::indicator:checked,
QTableView::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: {_image("check-bold", c['accent_text'])}; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {box}; border-radius: 8px; background: {c['panel']}; }}
QRadioButton::indicator:hover {{ border-color: {c['accent']}; }}
QRadioButton::indicator:checked {{ border-color: {c['accent']};
    background: qradialgradient(cx: 0.5, cy: 0.5, radius: 0.5, fx: 0.5, fy: 0.5,
                                stop: 0 {c['accent']}, stop: 0.55 {c['accent']}, stop: 0.65 {c['panel']}, stop: 1 {c['panel']}); }}
QRadioButton::indicator:disabled {{ border-color: {c['border']}; background: {c['alt']}; }}
QCheckBox::indicator:disabled {{ border-color: {c['border']}; background: {c['alt']}; }}
QCheckBox::indicator:checked:disabled {{ background: {c['icon_disabled']}; border-color: {c['icon_disabled']}; }}
QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['border']}; selection-background-color: {c['accent_soft']}; selection-color: {c['text']}; outline: none; }}
QTabWidget::pane {{ border: none; }}
QTabBar {{ background: {c['window']}; }}
QTabBar::tab {{ background: transparent; padding: 7px 10px 7px 12px; margin: 4px 1px 0 1px; border: 1px solid transparent; border-bottom: none;
    border-top-left-radius: 8px; border-top-right-radius: 8px; color: {c['dim']}; max-width: 260px; }}
QTabBar::tab:selected {{ background: {c['panel']}; color: {c['text']}; border-color: {c['border']}; }}
QTabBar::tab:hover:!selected {{ background: {c['hover']}; }}
QListView, QTreeView, QTreeWidget, QListWidget, QTableView, QTableWidget {{ background: {c['panel']}; border: none; outline: none; color: {c['text']}; }}
QListView::item:selected, QTreeView::item:selected, QTableView::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; border-radius: 5px; }}
QListView::item:hover, QTreeView::item:hover {{ background: {c['hover']}; border-radius: 5px; }}
QHeaderView::section {{ background: {c['alt']}; border: none; border-bottom: 1px solid {c['border']}; padding: 5px; color: {c['dim']}; }}
QStatusBar {{ background: {c['panel']}; border-top: 1px solid {c['border']}; color: {c['dim']}; }}
QStatusBar::item {{ border: none; }}
QSplitter::handle {{ background: {c['border']}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar::handle {{ background: {c['border']}; border-radius: 4px; min-height: 30px; min-width: 30px; margin: 2px; }}
QScrollBar::handle:hover {{ background: {c['dim']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QGroupBox {{ border: 1px solid {c['border']}; border-radius: 8px; margin-top: 14px; padding: 10px 8px 8px 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {c['dim']}; }}
QCheckBox, QRadioButton, QLabel {{ color: {c['text']}; }}
QLabel[dim="true"] {{ color: {c['dim']}; }}
QLabel[heading="true"] {{ font-size: 18px; font-weight: 600; }}
QLabel[subheading="true"] {{ font-size: 13px; font-weight: 600; color: {c['dim']}; }}
QProgressBar {{ border: 1px solid {c['border']}; border-radius: 6px; background: {c['alt']}; text-align: center; height: 14px; color: {c['text']}; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 5px; }}
QFrame[card="true"] {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame[rail="true"] {{ background: {c['panel']}; border-right: 1px solid {c['border']}; }}
QFrame[ribbon="true"] {{ background: {c['panel']}; border-bottom: 1px solid {c['border']}; }}
QFrame[findbar="true"] {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 10px; }}
QWidget[sidepanel="true"] {{ background: {c['panel']}; }}
"""
