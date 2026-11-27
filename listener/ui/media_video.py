"""Reexportação compatível de `listener/media/video.py` para a UI legada."""
from __future__ import annotations

from ..media.video import (CODECS, REFRESH_MS, Pictures, _Muxer, _video_stream, frame_times, offline_video_threads,
                           pick_codec, video_available, write_pictures, write_video)

__all__ = ["CODECS", "REFRESH_MS", "Pictures", "_Muxer", "_video_stream", "frame_times", "offline_video_threads",
           "pick_codec", "video_available", "write_pictures", "write_video"]
