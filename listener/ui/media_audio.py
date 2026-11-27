"""Reexportação compatível de `listener/media/audio.py` para a UI legada."""
from __future__ import annotations

from ..media.audio import (BLOCK_MS, CEILING, FORMATS, PEAK, WRITE, WRITE_FAILED, AudioFormat, AudioPlan,
                           ExportCancelledError, MediaWriteError, Tick, available_formats, blocks, format_for, gain_for,
                           measure_peak, mixed_blocks, plan_audio, sound_spans, step, write_audio)

__all__ = ["BLOCK_MS", "CEILING", "FORMATS", "PEAK", "WRITE", "WRITE_FAILED", "AudioFormat", "AudioPlan",
           "ExportCancelledError", "MediaWriteError", "Tick", "available_formats", "blocks", "format_for", "gain_for",
           "measure_peak", "mixed_blocks", "plan_audio", "sound_spans", "step", "write_audio"]
