"""Reexportação compatível de `listener/media/text.py` para a UI legada."""
from __future__ import annotations

from ..media.text import ASS_HEADER, CODEC, TextTrack, ass_text, text_track_available

__all__ = ["ASS_HEADER", "CODEC", "TextTrack", "ass_text", "text_track_available"]
