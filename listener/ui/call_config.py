"""Reexportação compatível da configuração de detecção (`listener/detect/call_config.py`) para a UI legada."""
from __future__ import annotations

from ..detect.call_config import (APPS, BROWSER_AFTER, BROWSER_ROW, ENABLED, KEYS, OFF, OTHER_APPS, REMIND, SECONDS,
                                  AppRow, app_name, app_rows, exe_set, join, label_for, lists_from, names,
                                  params_from, read_raw, silence_names, values_from)

__all__ = [
    "APPS", "BROWSER_AFTER", "BROWSER_ROW", "ENABLED", "KEYS", "OFF", "OTHER_APPS", "REMIND", "SECONDS", "AppRow",
    "app_name", "app_rows", "exe_set", "join", "label_for", "lists_from", "names", "params_from", "read_raw",
    "silence_names", "values_from",
]
