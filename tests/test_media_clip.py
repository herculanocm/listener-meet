"""Testes F6.13 (Critério 1): `extract_screen_frame`, `clip_audio_plan`, `format_clip_quote`, `export_clip_bytes` e privacidade."""
from __future__ import annotations

import io
import logging
import tempfile
import wave
from pathlib import Path

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.media.audio import AudioPlan, available_formats
from listener.media.clip import (
    clip_audio_plan,
    clip_filename,
    export_clip_bytes,
    extract_screen_frame,
    format_clip_quote,
    validate_clip_range,
)
from listener.model import ClusterStatus, EventType, JobKind, JobStatus
from listener.store import Store
from listener.store.segments import ClusterInsert, SegmentInsert
from tests.test_screen_chapters import _seed_screen_meeting


def _seed_full_clip_meeting(store: Store) -> int:
    mid = _seed_screen_meeting(store)
    store.update_title(mid, "Segredo Confidencial <Alfa>")
    sr = 16000
    t = np.linspace(0, 15.0, sr * 15, endpoint=False, dtype=np.float32)
    tone = (0.25 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    for idx in range(3):
        sl = tone[idx * sr * 5 : (idx + 1) * sr * 5]
        store.audio.insert_chunk(mid, "L", idx, idx * 5000, len(sl), sr, 0, encode_flac(sl, sr))
    ana = store.people.create_person("Ana Silva", role="Tech Lead")
    job_id = store.jobs.enqueue(mid, JobKind.MEETING)
    store.jobs.finish(job_id, JobStatus.DONE)
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, job_id, "L", "SPK_0", 10_000, None, "wespeaker", ClusterStatus.CONFIRMED, person_id=ana),
    ])
    store.segments.insert_segments([
        SegmentInsert(mid, job_id, "L", 1000, 4500, "Vamos fechar a meta <b>Q4</b> hoje.", "whisper", "final",
                      cluster="SPK_0", cluster_id=cids["SPK_0"], person_id=ana),
        SegmentInsert(mid, job_id, "L", 9000, 13_500, "Segundo ponto fora da primeira janela.", "whisper", "final",
                      cluster="SPK_0", cluster_id=cids["SPK_0"], person_id=ana),
    ])
    return mid


def test_validate_clip_filename_and_audio_plan_preserves_internal_pauses() -> None:
    """Limites `500 ms..10 min`, rejeição de bool/float/inf, preservação do carimbo no nome e fatiamento com pausas."""
    assert validate_clip_range(1000, 6000) == (1000, 6000)
    for bad in ((-1, 1000), (5000, 5000), (5000, 5400), (0, 600_001)):
        with pytest.raises(ValueError):
            validate_clip_range(bad[0], bad[1])
    for bad_t in ((True, 2000), (float("inf"), 2000), (0, 1.5)):
        with pytest.raises(TypeError):
            validate_clip_range(bad_t[0], bad_t[1])  # type: ignore[arg-type]

    long_name = clip_filename({"title": "Reunião " + "Arquitetura " * 15}, 7, 130_000, 165_000, ".mp3")
    assert long_name.endswith("-02m10s-02m45s.mp3") and len(long_name) <= 105
    blank_name = clip_filename({"title": "   ", "title_llm": ""}, 7, 1000, 5000, ".mp3")
    assert blank_name == "reuniao-7-00m01s-00m05s.mp3"

    plan = AudioPlan(1, 16000, ("L",), ((0, 10_000), (15_000, 30_000)), ((10_000, 15_000),), 30_000)
    clipped = clip_audio_plan(plan, 5000, 20_000)
    assert clipped.spans == ((5000, 10_000), (15_000, 20_000))
    assert clipped.pauses == ((10_000, 15_000),)
    assert clipped.duration_ms == 10_000


def test_extract_screen_frame_png_jpeg_gap_and_invalid(tmp_path: Path) -> None:
    """PNG/JPEG válidos em múltiplos pedaços, `LookupError` fora de pedaço e `ValueError` em formato/tempo inválidos."""
    with Store(tmp_path / "db") as s:
        mid = _seed_screen_meeting(s)
        png, mime_p, w, h = extract_screen_frame(s, mid, 10_000, fmt="png")
        assert mime_p == "image/png" and png.startswith(b"\x89PNG") and (w, h) == (320, 180)
        jpg, mime_j, _, _ = extract_screen_frame(s, mid, 80_000, fmt="jpeg")
        assert mime_j == "image/jpeg" and jpg.startswith(b"\xff\xd8")

        with pytest.raises(LookupError):
            extract_screen_frame(s, mid, 40_000)
        with pytest.raises(LookupError):
            extract_screen_frame(s, 99999, 0)
        with pytest.raises(ValueError):
            extract_screen_frame(s, mid, -10)
        with pytest.raises(ValueError):
            extract_screen_frame(s, mid, 0, fmt="webp")
        with pytest.raises(ValueError):
            extract_screen_frame(s, mid, 0, fmt="")
        with pytest.raises(TypeError):
            extract_screen_frame(s, mid, float("inf"))  # type: ignore[arg-type]


def test_format_clip_quote_escapes_html_and_reports_screen_availability(tmp_path: Path) -> None:
    """Citação U-029 formata texto/HTML escapado e informa `has_screen_frame`/`frame_t_ms` sem importar PyAV."""
    with Store(tmp_path / "db") as s:
        mid = _seed_full_clip_meeting(s)
        q = format_clip_quote(s, mid, 0, 6000)
        assert q["segments_count"] == 1
        assert "Segredo Confidencial <Alfa>" in q["text"]
        assert "Ana Silva (Tech Lead): Vamos fechar a meta <b>Q4</b> hoje." in q["text"]
        assert "&lt;Alfa&gt;" in q["html"] and "&lt;b&gt;Q4&lt;/b&gt;" in q["html"]
        assert q["has_screen_frame"] is True and q["frame_t_ms"] == 0

        q_gap = format_clip_quote(s, mid, 40_000, 45_000)
        assert q_gap["segments_count"] == 0 and q_gap["text"] == "" and q_gap["has_screen_frame"] is False


def test_export_clip_bytes_wav_mp3_mp4_cleans_temp_and_protects_log_privacy(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    """Exporta WAV, MP3 e MP4 válidos (com tela e sem tela), limpa temporários (`CP9`) e não vaza PII no log."""
    caplog.set_level(logging.INFO, logger="listener.media.clip")
    before_tmps = set(Path(tempfile.gettempdir()).glob("listener-clip-*"))
    with Store(tmp_path / "db") as s:
        mid = _seed_full_clip_meeting(s)
        s.add_event(mid, 5000, EventType.PAUSE, {})
        s.add_event(mid, 6000, EventType.RESUME, {})

        wav_bytes, wav_mime, wav_name = export_clip_bytes(s, mid, 1000, 7000, fmt="wav")
        assert wav_mime == "audio/wav" and wav_name.endswith(".wav") and wav_bytes.startswith(b"RIFF")
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            assert wf.getnchannels() == 1 and wf.getframerate() == 16000
            assert 4.5 <= wf.getnframes() / wf.getframerate() <= 5.5   # 6 s menos 1 s de pausa

        if any(f.key == "mp3" for f in available_formats()):
            mp3_bytes, mp3_mime, mp3_name = export_clip_bytes(s, mid, 1000, 4000, fmt="mp3")
            assert mp3_mime == "audio/mpeg" and mp3_name.endswith(".mp3") and len(mp3_bytes) > 512

        with pytest.raises(ValueError):
            export_clip_bytes(s, mid, 0, 4000, fmt="")

        mp4_bytes, mp4_mime, mp4_name = export_clip_bytes(s, mid, 2000, 12_000, fmt="mp4")
        assert mp4_mime == "video/mp4" and mp4_name.endswith(".mp4") and b"ftyp" in mp4_bytes[:32]
        assert b"tx3g" in mp4_bytes   # faixa mov_text alinhada com t0_ms > 0 e pausa interna [5000..6000]

        # MP4 só com legendas (após apagar tela) também funciona
        s.screen.delete_for_meeting(mid)
        mp4_plain, _, _ = export_clip_bytes(s, mid, 0, 4000, fmt="mp4")
        assert b"ftyp" in mp4_plain[:32]

    after_tmps = set(Path(tempfile.gettempdir()).glob("listener-clip-*"))
    assert after_tmps <= before_tmps
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "Segredo" not in logged and "Confidencial" not in logged and "Ana Silva" not in logged and "meta" not in logged
