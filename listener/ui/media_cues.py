"""Reexportação compatível de `listener/media/cues.py` para a UI legada."""
from __future__ import annotations

from ..media.cues import (CONTEXT_MS, HOLD_MS, IDLE, MAX_CHARS, MIN_CUE_MS, Cue, Screen, ScreenIndex, Speech,
                          TextSample, build_cues, caption_line, held_ends, screens, split_text, text_track)

__all__ = ["CONTEXT_MS", "HOLD_MS", "IDLE", "MAX_CHARS", "MIN_CUE_MS", "Cue", "Screen", "ScreenIndex", "Speech",
           "TextSample", "build_cues", "caption_line", "held_ends", "screens", "split_text", "text_track"]
