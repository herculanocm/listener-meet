"""Montagem de configuração e criação da reunião ao iniciar uma gravação no serviço local (extraído de `runtime.py`)."""
from __future__ import annotations

import json
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from ..config import language
from ..config.defaults import SPECS
from ..model import SourceKind
from .series_api import parse_optional_series_id

if TYPE_CHECKING:
    from ..platform.base import AudioDevice
    from .runtime import ActiveSession, ServiceRuntime


def build_record_config(rt: ServiceRuntime, payload: dict[str, Any]) -> tuple[AudioDevice | None, Any, str, str | None, Any]:
    from ..capture.recorder import RecordConfig, SourceSpec
    from ..platform.base import AudioDevice

    raw_mic = payload.get("mic_device_id")
    raw_str = str(raw_mic) if raw_mic is not None else None
    # "follow" ou vazio preserva `mic_device=None` no Recorder para acompanhar trocas do padrão do Windows (A-20).
    mic = rt._find_mic(raw_str, allow_follow_none=True)
    if mic is None and raw_str and raw_str != "follow":
        mic = AudioDevice(raw_str, "", "", 1, 0)
    src_kind = str(payload.get("source_kind") or SourceKind.SYSTEM)
    src = SourceSpec(
        kind=src_kind, pid=int(payload["source_pid"]) if payload.get("source_pid") else None,
        exe=str(payload.get("source_exe") or ""), output_id=str(payload.get("output_id") or ""),
        label=str(payload.get("source_label") or ("Sistema inteiro" if src_kind == SourceKind.SYSTEM else "App")),
    )
    lang = str(payload.get("language") or language.default_language(rt.store))
    title = str(payload.get("title") or "").strip() or None
    cfg = RecordConfig(mic_device=mic, source=src, chunk_seconds=float(rt.store.get(SPECS["capture.chunk_seconds"])))
    errors = cfg.validate()
    if errors:
        raise ValueError("; ".join(errors))
    return mic, src, lang, title, cfg


def device_snapshot_fields(rec: Any, mic_label: str) -> dict[str, Any]:
    """Campos de dispositivos da gravação para o snapshot HTTP/SSE (sem chamadas de plataforma/COM)."""
    return {
        "mic_device_id": "follow" if rec.mic_device is None else rec.mic_device.id,
        "mic_open_id": rec.mic_open_id,
        "mic_label": mic_label or ("Padrão do sistema" if rec.mic_device is None else (rec.mic_device.name or "Microfone")),
        "source_kind": str(rec.source.kind),
        "source_pid": rec.source.pid,
        "output_id": rec.source.output_id,
        "output_open_id": rec.output_open_id,
    }


def create_session_meeting(rt: ServiceRuntime, payload: dict[str, Any], src: Any, lang: str, title: str | None) -> int:
    raw_ids = payload.get("expected_people_ids")
    pids = sorted({int(x) for x in raw_ids if isinstance(x, int) and not isinstance(x, bool)}) if isinstance(raw_ids, list) else []
    expected_json = json.dumps(pids) if pids else None
    series_id = parse_optional_series_id(payload.get("series_id"))
    mid = rt.store.create_meeting(
        title=title, platform=src.exe or src.kind,
        preset_id=int(payload["preset_id"]) if payload.get("preset_id") else None,
        expected_participants=str(payload.get("participants") or "").strip() or None,
        is_in_room=bool(payload.get("is_in_room", False)),
        glossary=str(payload.get("glossary") or "").strip() or None,
        expected_people_json=expected_json,
        language=lang, goal=str(payload.get("goal") or "").strip() or None,
        minutes_template=str(payload.get("minutes_template") or "").strip() or None,
        series_id=series_id,
    )
    raw_calls = payload.get("glossary_call_ids")
    if isinstance(raw_calls, list):
        for raw_cid in raw_calls:
            if isinstance(raw_cid, int) and not isinstance(raw_cid, bool):
                with suppress(Exception):
                    rt.store.llm_calls.set_meeting(raw_cid, mid)
    return mid


def rec_fields(sess: ActiveSession) -> dict[str, Any]:
    rec = sess.recorder
    snap = rec.snapshot
    source = rec.source
    warning = ""
    if snap.worker_failed:
        warning = "A captura de áudio parou. Encerre a gravação para manter os trechos salvos."
    elif source.system_fallback and "R" not in snap.lost:
        warning = "O áudio do aplicativo ficou indisponível. A saída agora inclui o sistema inteiro."
    return {
        **snap.progress(), "capture_warning": warning, "source_kind": str(source.kind),
        "source_pid": source.pid, "source_label": source.label,
        "meeting_id": sess.meeting_id, "elapsed_s": round(rec.elapsed(), 2),
        "levels": {k: round(float(v), 4) for k, v in rec.levels().items()},
        "health": {k: str(v) for k, v in rec.health().items()},
        "lost_channels": sorted(snap.lost),
        "paused": bool(rec.paused), "muted": sess.mute.confirmed is True,
        "mute_warning": sess.mute.warning, "retry_unmute": sess.mute.pending is False, "markers": int(rec.markers),
    }
