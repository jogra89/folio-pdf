"""Persistent preferences (QSettings, INI file in the user's AppData)."""
from __future__ import annotations

import json
import os

from PySide6.QtCore import QSettings

from folio import APP_NAME, APP_ORG

MAX_RECENT = 25
MAX_POSITIONS = 400


class Settings:
    def __init__(self, path: str | None = None):
        if path:
            self.q = QSettings(path, QSettings.IniFormat)
        else:
            self.q = QSettings(QSettings.IniFormat, QSettings.UserScope, APP_ORG, APP_NAME)

    # ---------------------------------------------------------------- generic
    def get(self, key: str, default=None):
        v = self.q.value(key, default)
        if isinstance(default, bool) and isinstance(v, str):
            return v.lower() in ("1", "true", "yes")
        if isinstance(default, int) and not isinstance(default, bool) and isinstance(v, str):
            try:
                return int(v)
            except ValueError:
                return default
        if isinstance(default, float) and isinstance(v, str):
            try:
                return float(v)
            except ValueError:
                return default
        return v

    def set(self, key: str, value) -> None:
        self.q.setValue(key, value)

    def get_json(self, key: str, default=None):
        raw = self.q.value(key)
        if not raw:
            return default
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return default

    def set_json(self, key: str, value) -> None:
        self.q.setValue(key, json.dumps(value, ensure_ascii=False))

    def sync(self) -> None:
        self.q.sync()

    # ----------------------------------------------------------------- recent
    def recent_files(self, existing_only: bool = True) -> list[str]:
        files = self.get_json("recent", []) or []
        return [f for f in files if not existing_only or os.path.exists(f)]

    def add_recent(self, path: str) -> None:
        path = os.path.abspath(path)
        files = [f for f in (self.get_json("recent", []) or [])
                 if os.path.normcase(f) != os.path.normcase(path)]
        files.insert(0, path)
        self.set_json("recent", files[:MAX_RECENT])

    def remove_recent(self, path: str) -> None:
        files = [f for f in (self.get_json("recent", []) or [])
                 if os.path.normcase(f) != os.path.normcase(path)]
        self.set_json("recent", files)

    def clear_recent(self) -> None:
        self.set_json("recent", [])

    # ---------------------------------------------------------- view states
    def view_state(self, path: str) -> dict | None:
        return (self.get_json("positions", {}) or {}).get(os.path.normcase(os.path.abspath(path)))

    def set_view_state(self, path: str, state: dict) -> None:
        pos = self.get_json("positions", {}) or {}
        key = os.path.normcase(os.path.abspath(path))
        pos.pop(key, None)
        pos[key] = state
        if len(pos) > MAX_POSITIONS:
            for k in list(pos)[: len(pos) - MAX_POSITIONS]:
                pos.pop(k, None)
        self.set_json("positions", pos)
