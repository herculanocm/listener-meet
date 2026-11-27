"""Reexportação compatível de `listener/media/audio_source.py` para a UI legada."""
from __future__ import annotations

from ..media.audio_source import (CHUNKS_KEPT, EMPTY, GAIN, Chunks, audio_ms, audio_path_missing, decode_flac, meeting_ms,
                                  mix, next_pause, pause_intervals, position_ms, seek_target, skip_paused)

__all__ = ["CHUNKS_KEPT", "EMPTY", "GAIN", "Chunks", "audio_ms", "audio_path_missing", "decode_flac", "meeting_ms",
           "mix", "next_pause", "pause_intervals", "position_ms", "seek_target", "skip_paused"]
