"""F6.13: extração de print da tela e recorte de trecho `[t0_ms, t1_ms]` (texto citado, WAV, MP3 e MP4).

Reutiliza `screen_chapters.extract_frame_bytes`, `media/audio.py`, `media/video.py`, `media/pil_frames.py` e
`rag/export.py` em CPU pura (`CP14`), sem alterar o esquema SQLite (`CP3`). Arquivos temporários de MP3/MP4 morrem
sempre no `with TemporaryDirectory` (`CP9`). O log leva apenas `meeting_id`, tempos, formato, bytes e ms (nunca texto,
título ou nome de arquivo).
"""
from __future__ import annotations

import html
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from ..llm.prompts.common import stamp
from ..log import get_logger
from ..rag.export import fmt_date, safe_filename
from .audio import AudioFormat, AudioPlan, available_formats, blocks, gain_for, plan_audio, write_audio
from .audio_source import Chunks
from .cues import Cue, Speech, build_cues, screens, text_track
from .screen_chapters import extract_frame_bytes

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("media.clip")

MIN_CLIP_MS = 500
MAX_CLIP_MS = 600_000
FRAME_MIMES: dict[str, str] = {"png": "image/png", "jpeg": "image/jpeg"}
CLIP_MIMES: dict[str, str] = {"wav": "audio/wav", "mp3": "audio/mpeg", "mp4": "video/mp4"}


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} deve ser um número inteiro em ms")
    return value


def _meeting_title(meeting: Mapping[str, Any], meeting_id: int, *, fallback_prefix: str = "Reunião ") -> str:
    for key in ("title", "title_llm"):
        val = str(meeting.get(key) or "").strip()
        if val:
            return val
    return f"{fallback_prefix}{meeting_id}"


def validate_clip_range(t0_ms: int, t1_ms: int) -> tuple[int, int]:
    """Valida limites `[t0_ms, t1_ms]` do recorte síncrono (`500 ms..10 min`, rejeitando booleanos/floats/negativos)."""
    a = _require_int(t0_ms, "t0_ms")
    b = _require_int(t1_ms, "t1_ms")
    if a < 0 or b <= a:
        raise ValueError("o fim do recorte precisa ser maior que o início (não negativo)")
    span = b - a
    if span < MIN_CLIP_MS:
        raise ValueError("o recorte precisa ter ao menos 0,5 s (500 ms)")
    if span > MAX_CLIP_MS:
        raise ValueError("o recorte síncrono aceita no máximo 10 minutos")
    return a, b


def _stamp_slug(t_ms: int) -> str:
    s = max(0, int(t_ms) // 1000)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}h{m:02d}m{sec:02d}s" if h else f"{m:02d}m{sec:02d}s"


def clip_filename(meeting: Mapping[str, Any], meeting_id: int, t0_ms: int, t1_ms: int, ext: str) -> str:
    title = _meeting_title(meeting, meeting_id, fallback_prefix="reuniao-")
    suffix = ext if ext.startswith(".") else f".{ext}"
    stamp_part = f"-{_stamp_slug(t0_ms)}-{_stamp_slug(t1_ms)}"
    base = safe_filename(title, limit=max(16, 100 - len(stamp_part)))
    return f"{base}{stamp_part}{suffix}"


def extract_screen_frame(
    store: Store,
    meeting_id: int,
    t_ms: int,
    *,
    fmt: str = "png",
    max_side: int = 1920,
) -> tuple[bytes, str, int, int]:
    """Extrai o quadro mais próximo `<= t_ms` em PNG ou JPEG; `LookupError` sem reunião ou sem tela no instante."""
    t_val = _require_int(t_ms, "t_ms")
    if t_val < 0:
        raise ValueError("t_ms inválido")
    if not isinstance(fmt, str):
        raise TypeError("formato de imagem deve ser texto (png ou jpeg)")
    fmt_norm = fmt.strip().lower()
    if fmt_norm not in FRAME_MIMES:
        raise ValueError(f"formato de imagem inválido: {fmt_norm} (use png ou jpeg)")
    if store.get_meeting(meeting_id) is None:
        raise LookupError(f"reunião {meeting_id} não encontrada")
    t0 = time.perf_counter()
    res = extract_frame_bytes(store, meeting_id, t_val, fmt=fmt_norm, max_side=max_side)
    if res is None:
        raise LookupError("não há quadro de tela gravado neste instante")
    data, w, h = res
    ms = round((time.perf_counter() - t0) * 1000, 1)
    log.info("reunião %s: quadro %s extraído em %d ms (%d bytes, %.1f ms)", meeting_id, fmt_norm, t_val, len(data), ms)
    return data, FRAME_MIMES[fmt_norm], w, h


def clip_audio_plan(plan: AudioPlan, t0_ms: int, t1_ms: int) -> AudioPlan:
    """Fatia `AudioPlan.spans` e `pauses` para o intervalo `[t0_ms, t1_ms]` preservando pausas internas."""
    a, b = validate_clip_range(t0_ms, t1_ms)
    spans = tuple((lo, hi) for s0, s1 in plan.spans if (lo := max(s0, a)) < (hi := min(s1, b)))
    pauses: list[tuple[int, int | None]] = []
    for p0, p1 in plan.pauses:
        end = b if p1 is None else min(p1, b)
        start = max(p0, a)
        if start < end:
            pauses.append((start, end))
    end_ms = spans[-1][1] if spans else b
    return AudioPlan(plan.meeting_id, plan.rate, plan.channels, spans, tuple(pauses), end_ms)


def _find_frame_time(chunks: Sequence[Mapping[str, Any]], t0_ms: int, t1_ms: int) -> int | None:
    """Devolve `t0_ms` se há tela nele, senão o início do primeiro pedaço dentro de `[t0_ms, t1_ms]`, ou `None`."""
    for i, c in enumerate(chunks):
        s, e = int(c["t_start_ms"]), int(c["t_end_ms"])
        if s <= t0_ms < e or (i == len(chunks) - 1 and t0_ms == e):
            return t0_ms
    for c in chunks:
        s, e = int(c["t_start_ms"]), int(c["t_end_ms"])
        if e > t0_ms and s < t1_ms:
            return max(t0_ms, s)
    return None


def format_clip_quote(store: Store, meeting_id: int, t0_ms: int, t1_ms: int) -> dict[str, Any]:
    """Formata o recorte da transcrição no padrão `U-029` (texto + HTML escapado) e indica quadro de tela disponível."""
    from ..pipeline import review

    a, b = validate_clip_range(t0_ms, t1_ms)
    m = store.get_meeting(meeting_id)
    if m is None:
        raise LookupError(f"reunião {meeting_id} não encontrada")
    rows = review.transcript_rows(store, meeting_id, prefer_llm=True)
    picked = [r for r in rows if (r.t_end_ms > a and r.t_start_ms < b) or r.t_start_ms == a]
    title = _meeting_title(m, meeting_id)
    when = fmt_date(m.get("started_at"))
    date_part = f" ({when})" if when else ""
    header_plain = f"{title}{date_part} [{stamp(a)}-{stamp(b)}]"
    header_html = f"<i>{html.escape(title)}</i>{html.escape(date_part)} [{stamp(a)}-{stamp(b)}]"
    plain_lines: list[str] = []
    html_lines: list[str] = []
    for r in picked:
        who = f"{r.name} ({r.role})" if r.role else r.name
        body = " ".join(r.shown_text.split())
        plain_lines.append(f"[{stamp(r.t_start_ms)}] {who}: {body}")
        html_lines.append(f"[{stamp(r.t_start_ms)}] <b>{html.escape(who)}</b>: {html.escape(body)}")
    plain = f"{header_plain}\n" + "\n".join(plain_lines) if plain_lines else ""
    rich = f"<p>{header_html}<br>" + "<br>".join(html_lines) + "</p>" if html_lines else ""
    frame_t = _find_frame_time(store.screen.list_chunks(meeting_id), a, b)
    return {
        "text": plain,
        "html": rich,
        "segments_count": len(picked),
        "has_screen_frame": frame_t is not None,
        "frame_t_ms": frame_t,
    }


def _noop_tick(_stage: str, _fraction: float) -> bool:
    return False


def _wav_clip_bytes(store: Store, clipped: AudioPlan) -> bytes:
    from ..service.media_storage import pcm_to_wav_bytes

    chunks = Chunks(store, clipped.meeting_id, clipped.rate)
    parts = [x for x in blocks(clipped, chunks) if x.size]
    if not parts:
        return pcm_to_wav_bytes(np.zeros(0, dtype=np.float32), clipped.rate)
    merged = np.concatenate(parts)
    gain = gain_for(float(np.max(np.abs(merged))))
    if gain != 1.0:
        merged = merged * np.float32(gain)
    return pcm_to_wav_bytes(merged, clipped.rate)


def _mp3_clip_bytes(store: Store, clipped: AudioPlan) -> bytes:
    mp3_fmt: AudioFormat | None = next((f for f in available_formats() if f.key == "mp3"), None)
    if mp3_fmt is None:
        raise ValueError("exportação MP3 indisponível neste ambiente")
    with tempfile.TemporaryDirectory(prefix="listener-clip-") as tmpdir:
        target = Path(tmpdir) / "clip.mp3"
        write_audio(store, clipped, target, mp3_fmt, _noop_tick)
        return target.read_bytes()


def _clip_cues(store: Store, meeting_id: int, clipped: AudioPlan, t0_ms: int, t1_ms: int) -> list[Cue]:
    from .guards import speeches_for

    raw = speeches_for(store, meeting_id, prefer_llm=True)
    windowed = [
        Speech(max(t0_ms, s.t_start_ms), min(t1_ms, s.t_end_ms), s.name, s.role, s.text, s.color)
        for s in raw if s.t_end_ms > t0_ms and s.t_start_ms < t1_ms
    ]
    if not windowed or not clipped.spans:
        return []
    first_start = clipped.spans[0][0]
    lead: list[tuple[int, int | None]] = [(0, first_start)] if first_start > 0 else []
    inner = [(max(a, first_start), b) for a, b in clipped.pauses if b is None or b > first_start]
    return build_cues(windowed, [*lead, *inner], clipped.duration_ms)


def _mp4_clip_bytes(store: Store, meeting: Mapping[str, Any], clipped: AudioPlan, t0_ms: int, t1_ms: int) -> bytes:
    from ..screen_rec.segment import decode_segment
    from .pil_frames import BAND_H, COMP_SIZE, PilFrameRenderer, _PilScreenPictures
    from .video import offline_video_threads, video_available, write_pictures, write_video

    if not video_available():
        raise ValueError("exportação MP4 indisponível (PyAV ausente)")
    mid = clipped.meeting_id
    all_chunks = store.screen.list_chunks(mid)
    overlapping = [c for c in all_chunks if int(c["t_end_ms"]) > t0_ms and int(c["t_start_ms"]) < t1_ms]
    cues = _clip_cues(store, mid, clipped, t0_ms, t1_ms)
    if not overlapping and not cues:
        raise ValueError("o trecho não tem tela gravada nem transcrição para gerar vídeo MP4")
    timeline = screens(cues, clipped.duration_ms)
    heading = _meeting_title(meeting, mid)
    date_str = fmt_date(meeting.get("started_at"))
    captions = text_track(cues, clipped.duration_ms) if cues else ()
    with tempfile.TemporaryDirectory(prefix="listener-clip-") as tmpdir:
        target = Path(tmpdir) / "clip.mp4"
        if overlapping:
            band = PilFrameRenderer("", "", cues, size=(COMP_SIZE[0], BAND_H), band_mode=True)
            full = PilFrameRenderer(heading, date_str, cues, size=COMP_SIZE, scale=1.5)
            pictures = _PilScreenPictures(
                timeline, overlapping, clipped.spans, lambda idx: store.screen.get_chunk(mid, idx), decode_segment, band, full,
            )
            write_pictures(store, clipped, pictures, target, _noop_tick, COMP_SIZE, captions, threads=offline_video_threads())
        else:
            renderer = PilFrameRenderer(heading, date_str, cues)
            write_video(store, clipped, timeline, renderer.render, target, _noop_tick, (renderer.width, renderer.height),
                        captions, threads=offline_video_threads())
        return target.read_bytes()


def export_clip_bytes(store: Store, meeting_id: int, t0_ms: int, t1_ms: int, *, fmt: str = "mp3") -> tuple[bytes, str, str]:
    """Exporta o recorte `[t0_ms, t1_ms]` em WAV, MP3 ou MP4 devolvendo `(bytes, mime, filename)` (CP9)."""
    a, b = validate_clip_range(t0_ms, t1_ms)
    if not isinstance(fmt, str):
        raise TypeError("formato de recorte deve ser texto (mp3, wav ou mp4)")
    fmt_norm = fmt.strip().lower()
    if fmt_norm not in CLIP_MIMES:
        raise ValueError(f"formato de recorte inválido: {fmt_norm} (use mp3, wav ou mp4)")
    meeting = store.get_meeting(meeting_id)
    if meeting is None:
        raise LookupError(f"reunião {meeting_id} não encontrada")
    plan = plan_audio(store, meeting_id)
    if plan is None or plan.frames <= 0:
        raise LookupError("esta reunião não tem áudio gravado")
    clipped = clip_audio_plan(plan, a, b)
    if clipped.frames <= 0:
        raise ValueError("não há áudio gravado no intervalo selecionado")
    t_start = time.perf_counter()
    if fmt_norm == "wav":
        data = _wav_clip_bytes(store, clipped)
    elif fmt_norm == "mp3":
        data = _mp3_clip_bytes(store, clipped)
    else:
        data = _mp4_clip_bytes(store, meeting, clipped, a, b)
    elapsed_ms = round((time.perf_counter() - t_start) * 1000, 1)
    log.info("reunião %s: recorte %s [%d..%d ms] exportado (%d bytes, %.1f ms)", meeting_id, fmt_norm, a, b, len(data), elapsed_ms)
    return data, CLIP_MIMES[fmt_norm], clip_filename(meeting, meeting_id, a, b, f".{fmt_norm}")


__all__ = [
    "CLIP_MIMES",
    "FRAME_MIMES",
    "MAX_CLIP_MS",
    "MIN_CLIP_MS",
    "clip_audio_plan",
    "clip_filename",
    "export_clip_bytes",
    "extract_screen_frame",
    "format_clip_quote",
    "validate_clip_range",
]
