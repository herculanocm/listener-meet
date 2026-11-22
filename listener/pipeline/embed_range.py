"""Job `JobKind.EMBED_RANGE` (F6, D-120): extrai o vetor de voz de um trecho livre `[t0_ms, t1_ms)` gravado no banco e
grava como amostra `EmbeddingSource.ENROLL` no perfil da pessoa, sem alterar segmentos, clusters nem status da reunião."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from ..capture.audio import resample
from ..log import get_logger
from ..model import EmbeddingSource, EventType, JobKind, JobStatus, JobStep
from ..store.jobs import JobRow
from ..store.playback import decode_range
from .base import PermanentError
from .profiles import invalidate_profile_cache, voice_settings
from .types import SAMPLE_RATE

if TYPE_CHECKING:
    from .runner import JobRunner

log = get_logger("pipeline.embed_range")

MIN_RANGE_MS = 500
VALID_CHANNELS = frozenset({"R", "L"})


@dataclass(frozen=True, slots=True)
class EmbedRangeParams:
    person_id: int
    meeting_id: int
    channel: str
    t0_ms: int
    t1_ms: int


def parse_params(job: JobRow) -> EmbedRangeParams:
    """Valida `params_json` do job `embed_range`; levanta `PermanentError` se faltar campo ou o intervalo for inválido."""
    raw = job.get("params_json")
    try:
        data: Any = json.loads(raw) if raw else None
    except ValueError as e:
        raise PermanentError(f"parâmetros de trecho livre inválidos: {e}") from e
    if not isinstance(data, dict):
        raise PermanentError("parâmetros de trecho livre ausentes")
    try:
        person_id = int(data["person_id"])
        t0_ms = int(data["t0_ms"])
        t1_ms = int(data["t1_ms"])
        meeting_id = int(data.get("meeting_id") or job["meeting_id"])
    except (KeyError, TypeError, ValueError) as e:
        raise PermanentError(f"parâmetros de trecho livre incompletos: {e}") from e
    channel = str(data.get("channel") or "").upper()
    if channel not in VALID_CHANNELS:
        raise PermanentError(f"canal inválido para trecho livre: {channel!r} (use 'R' ou 'L')")
    if t0_ms < 0 or t1_ms <= t0_ms:
        raise PermanentError("intervalo de tempo inválido: o fim precisa ser maior que o início")
    if t1_ms - t0_ms < MIN_RANGE_MS:
        raise PermanentError(f"trecho curto demais: selecione ao menos {MIN_RANGE_MS} ms")
    return EmbedRangeParams(person_id, meeting_id, channel, t0_ms, t1_ms)


def _decode_segment(runner: JobRunner, params: EmbedRangeParams) -> tuple[np.ndarray, int]:
    samples, sr = decode_range(runner.store, params.meeting_id, params.channel, params.t0_ms, params.t1_ms)
    if sr != SAMPLE_RATE and samples.size:
        samples = resample(samples, sr, SAMPLE_RATE)
        sr = SAMPLE_RATE
    useful_ms = (len(samples) * 1000.0 / sr) if sr > 0 else 0.0
    if not samples.size or useful_ms < MIN_RANGE_MS or not np.any(samples):
        raise PermanentError("não há áudio útil suficiente neste trecho para cadastrar a voz")
    return samples, sr


def _compute_embedding(runner: JobRunner, params: EmbedRangeParams) -> tuple[str, np.ndarray]:
    samples, sr = _decode_segment(runner, params)
    embedder = runner.deps.embedder()
    timing = runner._timing(JobStep.EMBED, embedder.model)
    t0 = time.perf_counter()
    vec = np.asarray(embedder.embed(samples, sr), dtype=np.float32).reshape(-1)
    timing.wall_s += time.perf_counter() - t0
    dur_s = (params.t1_ms - params.t0_ms) / 1000.0
    timing.audio_s += dur_s
    timing.speech_s += dur_s
    if not vec.size or not np.all(np.isfinite(vec)) or not np.any(vec):
        raise PermanentError("o modelo de voz não retornou um vetor válido para este trecho")
    return embedder.model, vec


def run_embed_range(runner: JobRunner, job: JobRow) -> JobStatus:
    """Executa um job `EMBED_RANGE`: decodifica `[t0_ms, t1_ms)`, calcula o embedding e cadastra na pessoa."""
    params = parse_params(job)
    meeting = runner.store.get_meeting(params.meeting_id)
    if meeting is None:
        raise PermanentError("a reunião do trecho não existe mais")
    if runner.store.people.get_person(params.person_id) is None:
        raise PermanentError("a pessoa escolhida não existe mais")
    runner._event(EventType.JOB_START, {"job_id": runner.job_id, "kind": str(JobKind.EMBED_RANGE),
                                        "person_id": params.person_id, "channel": params.channel,
                                        "t0_ms": params.t0_ms, "t1_ms": params.t1_ms})
    runner.checkpoint()
    runner._begin_step(JobStep.EMBED)
    model, vec = _compute_embedding(runner, params)
    ref_cos, max_refs = voice_settings(runner.store)
    runner.store.profiles.confirm(params.person_id, model, vec, params.meeting_id, platform=meeting.get("platform"),
                                  source=EmbeddingSource.ENROLL, ref_cos=ref_cos, max_refs=max_refs)
    invalidate_profile_cache(runner.store, (params.person_id,))
    runner._event(EventType.PROFILE_CONFIRM, {"job_id": runner.job_id, "person_id": params.person_id, "channel": params.channel,
                                              "t0_ms": params.t0_ms, "t1_ms": params.t1_ms, "source": str(EmbeddingSource.ENROLL)})
    runner._end_step(JobStep.EMBED)
    runner.store.jobs.finish(runner.job_id, JobStatus.DONE, timings=runner._timings_dict())
    runner._event(EventType.JOB_DONE, {"job_id": runner.job_id, "kind": str(JobKind.EMBED_RANGE),
                                       "timings": runner._timings_dict()})
    runner.status = JobStatus.DONE
    log.info("job %s (embed_range): amostra cadastrada para pessoa %s (reunião %s, canal %s, %d ms)",
             runner.job_id, params.person_id, params.meeting_id, params.channel, params.t1_ms - params.t0_ms)
    return JobStatus.DONE


__all__ = ["MIN_RANGE_MS", "EmbedRangeParams", "parse_params", "run_embed_range"]
