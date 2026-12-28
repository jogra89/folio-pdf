"""Themable icons (Material Design Icons via qtawesome). Bound widgets refresh on theme change."""
from __future__ import annotations

from functools import lru_cache

import qtawesome as qta
import shiboken6
from PySide6.QtGui import QIcon

_colors = {"normal": "#3d4149", "disabled": "#b4b7bd", "active": "#6d28d9"}
_bound: list[tuple[object, str]] = []
_cache: dict[tuple[str, str], QIcon] = {}


@lru_cache(maxsize=1)
def _icon_factory():
    # Folio only uses mdi6. An explicit font directory lets Qt load it in-process without
    # QtAwesome registering every bundled font with Windows during startup.
    directory, fonts = qta.get_fonts_info()
    font = next((name for name in fonts if name.startswith("materialdesignicons6-webfont-")), None)
    if font:
        charmap = font.removesuffix(".ttf").replace("-webfont-", "-webfont-charmap-") + ".json"
        try:
            return qta.IconicFont(("mdi6", font, charmap, directory)).icon
        except (OSError, qta.FontError):
            pass  # retain QtAwesome's Windows fallback when in-process registration is blocked
    return qta.icon


def icon(name: str, color: str | None = None) -> QIcon:
    key = (name, color or "")
    ic = _cache.get(key)
    if ic is None:
        ic = _icon_factory()("mdi6." + name, color=color or _colors["normal"],
                             color_disabled=_colors["disabled"], color_on=_colors["active"],
                             color_active=color or _colors["normal"])
        _cache[key] = ic
    return ic


def bind(obj, name: str):
    """Set obj's icon and keep it in sync with theme changes. Returns obj."""
    obj.setIcon(icon(name))
    _bound.append((obj, name))
    return obj


def set_colors(normal: str, disabled: str, active: str) -> None:
    _colors.update(normal=normal, disabled=disabled, active=active)
    _cache.clear()
    alive = []
    for obj, name in _bound:
        if shiboken6.isValid(obj):
            obj.setIcon(icon(name))
            alive.append((obj, name))
    _bound[:] = alive


def accent() -> str:
    return _colors["active"]
