"""Segunda opinião por áudio na identificação de falantes (F6.2, D-124, CP11, CP2).

Regras duras:
- Só atua quando `cfg.audio_second_opinion` está ligado e o modelo efetivamente usado por `LlmTask.IDENTIFY`
  (`cfg.strong_model` no provedor ativo) tem `Capability.AUDIO_IN` (`CP2`: provedores/modelos só-texto caem
  silenciosamente para texto sem erro).
- Guarda rígida `CP11`: aceita exclusivamente clusters `ambíguo` ou `sem_nome`, sem `merged_into`, e nunca o canal
  do usuário (`L`). Qualquer cluster `auto` ou `confirmado` é ignorado.
- Privacidade (`D-053`): rótulo estritamente neutro (`"voz <cluster>"`) e logs apenas com ids, contagens e bytes.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

from ..capture.audio import encode_flac, resample
from ..llm.jobconfig import LlmJobConfig
from ..llm.models_table import effective_capabilities, model_info
from ..llm.types import TASK_CLASS, AudioPart, Capability, LlmTask, ModelClass, ProviderKind
from ..log import get_logger
from ..model import ClusterStatus
from ..store.playback import decode_range
from .llm_audio import FLAC_PROVIDERS, encode_wav
from .runner import USER_CLUSTER

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("pipeline.identify_audio")

PENDING_STATUSES: frozenset[str] = frozenset({str(ClusterStatus.AMBIGUOUS), str(ClusterStatus.UNNAMED)})
USER_CLUSTER_LABELS: frozenset[str] = frozenset({USER_CLUSTER, "__user__", "ME"})
MIN_CLIP_MS = 2_000
FALLBACK_MIN_CLIP_MS = 1_000
MAX_CLIP_MS = 8_000
MAX_CLIPS = 6
TARGET_SR = 16_000


def supports_identify_audio(cfg: LlmJobConfig) -> bool:
    """True só com `audio_second_opinion` ligado e `Capability.AUDIO_IN` no modelo efetivo de `LlmTask.IDENTIFY` (CP2)."""
    if not cfg.audio_second_opinion or not cfg.provider_kind:
        return False
    try:
        kind = ProviderKind(str(cfg.provider_kind))
    except ValueError:
        return False
    strong = TASK_CLASS[LlmTask.IDENTIFY] == ModelClass.STRONG
    model = cfg.model_for(strong)
    if not model:
        return False
    return Capability.AUDIO_IN in effective_capabilities(kind, model_info(kind, model))


def pick_cluster_clip_range(
    cluster_id: int,
    segments: Sequence[Mapping[str, Any]],
    *,
    min_ms: int = MIN_CLIP_MS,
    max_ms: int = MAX_CLIP_MS,
) -> tuple[str, int, int] | None:
    """Seleciona o segmento mais longo do `cluster_id` em `segments` (sem query extra), recortado até `max_ms`."""
    if max_ms <= 0:
        return None
    floor_ms = max(1, min(int(min_ms), FALLBACK_MIN_CLIP_MS))
    target_cid = int(cluster_id)
    best_rank: tuple[bool, int, bool, int] | None = None
    best_seg: tuple[str, int, int] | None = None
    for seg in segments:
        cid = seg.get("cluster_id")
        if cid is None or int(cid) != target_cid:
            continue
        channel = str(seg.get("channel") or "").strip()
        if not channel:
            continue
        t0, t1 = int(seg.get("t_start_ms") or 0), int(seg.get("t_end_ms") or 0)
        dur = t1 - t0
        if dur < floor_ms:
            continue
        has_text = bool(str(seg.get("text") or "").strip())
        rank = (dur >= min_ms, dur, has_text, -t0)
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best_seg = (channel, t0, t1)
    if best_seg is None:
        return None
    channel, t0, t1 = best_seg
    dur = t1 - t0
    if dur > max_ms:
        margin = (dur - max_ms) // 2
        t0 = t0 + margin
        t1 = t0 + max_ms
    return channel, t0, t1


def _is_pending_cluster(cluster: Mapping[str, Any]) -> bool:
    """Guarda rígida CP11: só `ambíguo` ou `sem_nome`, sem mescla e nunca o canal do usuário."""
    if cluster.get("id") is None:
        return False
    if str(cluster.get("status") or "") not in PENDING_STATUSES:
        return False
    if cluster.get("merged_into") is not None:
        return False
    channel = str(cluster.get("channel") or "")
    label = str(cluster.get("cluster") or "").strip()
    if not label:
        return False
    return not (channel == "L" and label in USER_CLUSTER_LABELS)


def _encode_clip(samples: np.ndarray, sample_rate: int, kind: ProviderKind) -> tuple[bytes, str]:
    mono = np.asarray(samples, dtype=np.float32).reshape(-1)
    sr = int(sample_rate)
    if sr != TARGET_SR:
        mono = resample(mono, sr, TARGET_SR)
        sr = TARGET_SR
    if kind in FLAC_PROVIDERS:
        return encode_flac(mono, sr), "audio/flac"
    return encode_wav(mono, sr), "audio/wav"


def _decode_and_encode(
    store: Store,
    meeting_id: int,
    cluster_id: int,
    cluster_label: str,
    picked: tuple[str, int, int],
    kind: ProviderKind,
) -> AudioPart | None:
    channel, t0_ms, t1_ms = picked
    try:
        samples, sr = decode_range(store, meeting_id, channel, t0_ms, t1_ms)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as e:
        log.debug("reunião %s, cluster %s: falha ao decodificar áudio (%s)", meeting_id, cluster_id, type(e).__name__)
        return None
    if samples.size == 0 or sr <= 0:
        return None
    try:
        data, mime = _encode_clip(samples, sr, kind)
    except (OSError, RuntimeError, ValueError) as e:
        log.debug("reunião %s, cluster %s: falha ao codificar áudio (%s)", meeting_id, cluster_id, type(e).__name__)
        return None
    if not data:
        return None
    return AudioPart(data=data, mime=mime, label=f"voz {cluster_label}")


def build_pending_audio_parts(
    store: Store,
    meeting_id: int,
    pending: Sequence[Mapping[str, Any]],
    segments: Sequence[Mapping[str, Any]],
    cfg: LlmJobConfig,
    *,
    min_ms: int = MIN_CLIP_MS,
    max_clips: int = MAX_CLIPS,
    max_ms: int = MAX_CLIP_MS,
) -> tuple[tuple[AudioPart, ...], frozenset[str]]:
    """Extrai clipes curtos só de clusters pendentes sob `CP11` para a 2ª opinião por áudio (`F6.2`, `D-124`)."""
    if not supports_identify_audio(cfg) or max_clips <= 0 or max_ms <= 0:
        return (), frozenset()
    kind = ProviderKind(str(cfg.provider_kind))
    eligible = [c for c in pending if _is_pending_cluster(c)]
    eligible.sort(key=lambda c: (-int(c.get("speech_ms") or 0), int(c["id"])))
    parts: list[AudioPart] = []
    attached: set[str] = set()
    total_bytes = 0
    for cluster in eligible:
        if len(parts) >= max_clips:
            break
        cluster_label = str(cluster["cluster"]).strip()
        if cluster_label in attached:
            continue
        cid = int(cluster["id"])
        picked = pick_cluster_clip_range(cid, segments, min_ms=min_ms, max_ms=max_ms)
        if picked is None:
            continue
        part = _decode_and_encode(store, meeting_id, cid, cluster_label, picked, kind)
        if part is None:
            continue
        parts.append(part)
        attached.add(cluster_label)
        total_bytes += len(part.data)
    if parts:
        log.info("reunião %s: 2ª opinião por áudio com %d clipe(s) (%d bytes)", meeting_id, len(parts), total_bytes)
    else:
        log.debug("reunião %s: 2ª opinião por áudio sem clipes aproveitáveis (%d pendente(s))", meeting_id, len(eligible))
    return tuple(parts), frozenset(attached)
