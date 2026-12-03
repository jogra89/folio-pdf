"""Themable icons (Material Design Icons via qtawesome). Bound widgets refresh on theme change."""
from __future__ import annotations

import qtawesome as qta
import shiboken6
from PySide6.QtGui import QIcon

_colors = {"normal": "#3d4149", "disabled": "#b4b7bd", "active": "#6d28d9"}
_bound: list[tuple[object, str]] = []
_cache: dict[tuple[str, str], QIcon] = {}


def icon(name: str, color: str | None = None) -> QIcon:
    key = (name, color or "")
    ic = _cache.get(key)
    if ic is None:
        ic = qta.icon("mdi6." + name, color=color or _colors["normal"],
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
