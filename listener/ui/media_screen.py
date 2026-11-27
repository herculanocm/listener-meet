"""Reexportação compatível de `listener/media/screen.py` para a UI legada."""
from __future__ import annotations

from ..media.screen import REFRESH_MS, Decode, FileClock, Read, ScreenState, Shot, moments, shots

__all__ = ["REFRESH_MS", "Decode", "FileClock", "Read", "ScreenState", "Shot", "moments", "shots"]
