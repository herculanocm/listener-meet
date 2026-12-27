"""`JobRunner`: um job do começo ao fim (F2 itens 9 a 12), lendo e escrevendo só no banco.

Ordem (P1): diarizar R (embeddings na mesma passagem, com relógio próprio) -> casar perfis (clusters gravados: a revisão já pode abrir) ->
transcrever R -> transcrever L -> segmentos. Cada janela vira um artefato logo depois de calculada; na retomada, os `idx` presentes são
pulados (perda máxima: uma janela). Entre janelas e dentro delas (`window_hook`, PF-01): heartbeat, vigia de progresso (F6.19),
cancelamento cooperativo e lease da gravação, com a pausa fora do `wall_s`. Nunca há transação em volta de computação. As etapas de
áudio, alinhamento e transporte de decisões moram em `runner_reprocess.py` (F6.19: `<= 400` L).
F6.31: com `pipeline.parallel_streams > 1`, vozes (diarizar, casar, vetor do usuário), Whisper do R e Whisper do L rodam em
faixas paralelas (`pipeline/lanes.py`) e os segmentos esperam as três; com `1`, a ordem acima, em série.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any, override

from ..config.defaults import SPECS
from ..config.language import meeting_language, whisper_code
from ..log import get_logger
from ..model import ClusterStatus, EventType, JobKind, JobStatus, JobStep, MeetingStatus
from ..store import Store
from ..store.jobs import JobRow
from ..store.segments import ClusterRow
from . import no_diarization
from .base import PermanentError, PipelineDeps
from .echo_gate import EchoGate, EchoStats, describe, merge_stats, stats_from_json
from .jobbase import (DEFAULT_STALL_TIMEOUT_S, LEASE_POLL_S, BaseJobRunner, Clock, JobCancelledError,
                      SetPriority, Sleep, StepTiming)
from .lanes import LANE_L, LANE_R, LANE_T, VOICES, LanePlan, LaneState, lane_order, plan_lanes
from .reprocess import target_language
from .runner_reprocess import (EMBED_L_ARTIFACT, HOOK_EVERY_TURNS, STITCH_ARTIFACT, TRANSPORT_MIN_COS,
                               USER_CLUSTER, _RunnerStepsMixin)
from .types import JobConfig, Turn, Word

log = get_logger("pipeline.runner")

STEP_WEIGHTS: dict[str, float] = {JobStep.DIARIZE: 0.45, JobStep.EMBED: 0.05, JobStep.MATCH: 0.0, JobStep.TRANSCRIBE_R: 0.33,
                                  JobStep.TRANSCRIBE_L: 0.15, JobStep.SEGMENTS: 0.02}
RTF_SEEDS: dict[str, float] = {JobStep.DIARIZE: 0.8, JobStep.EMBED: 0.05, JobStep.TRANSCRIBE_R: 0.67, JobStep.TRANSCRIBE_L: 0.67}
EMA_ALPHA = 0.3
PROMPT_WORDS_FIXED = 110          # ~150 tokens: sobra espaço para o contexto da janela anterior (o Whisper guarda 224)
PROMPT_WORDS_CONTEXT = 60
LANES_KEY = "lanes"               # F6.31: o plano das faixas no `timings_json` (não é etapa)
__all__ = [
    "EMBED_L_ARTIFACT", "HOOK_EVERY_TURNS", "STITCH_ARTIFACT", "TRANSPORT_MIN_COS", "USER_CLUSTER",
    "JobCancelledError", "JobRunner", "StepTiming", "build_prompt", "update_rtf",
]


def build_prompt(glossary: str, participants: str | None, title: str | None, previous: Sequence[Word],
                 llm_glossary: str | None = None) -> str:
    """Prompt fixo (glossário da LLM primeiro, depois o fixo, participantes e título, sem termos repetidos) cortado a ~150
    tokens, mais as últimas ~60 palavras da janela anterior (F3A-12: o mais específico sobrevive ao corte)."""
    terms: list[str] = []
    seen: set[str] = set()
    for source in (llm_glossary or "", glossary or ""):
        for term in (t.strip() for t in source.replace(";", ",").split(",")):
            if term and term.casefold() not in seen:
                seen.add(term.casefold())
                terms.append(term)
    fixed_parts = [p.strip() for p in (", ".join(terms), participants or "", title or "") if p and p.strip()]
    fixed = " ".join(" ".join(fixed_parts).split()[:PROMPT_WORDS_FIXED])
    context = " ".join(w.text.strip() for w in previous[-PROMPT_WORDS_CONTEXT:] if w.text.strip())
    return f"{fixed} {context}".strip() if fixed or context else ""


def update_rtf(rtf_json: str, timings: dict[str, StepTiming]) -> str:
    """Média móvel (alfa 0,3) do RTF por `etapa:modelo` (item 15): transcrição sobre a fala, o resto sobre a duração."""
    try:
        rtf: dict[str, float] = {k: float(v) for k, v in json.loads(rtf_json or "{}").items()}
    except (ValueError, TypeError, AttributeError):
        rtf = {}
    for step, t in timings.items():
        base = t.speech_s if step in (JobStep.TRANSCRIBE_R, JobStep.TRANSCRIBE_L) else t.audio_s
        if base <= 0 or t.wall_s <= 0:
            continue
        key = f"{step}:{t.model}"
        value = t.wall_s / base
        rtf[key] = round(EMA_ALPHA * value + (1 - EMA_ALPHA) * rtf[key], 4) if key in rtf else round(value, 4)
    return json.dumps(rtf, ensure_ascii=False)


class JobRunner(_RunnerStepsMixin, BaseJobRunner):
    step_weights = STEP_WEIGHTS

    def __init__(self, store: Store, deps: PipelineDeps, job: JobRow, *, config: JobConfig | None = None, now: Clock | None = None,
                 sleep: Sleep | None = None, heartbeat_s: float = 15.0, heartbeat_thread: bool = True, wait_poll_s: float = 5.0,
                 memory_rss: Callable[[], int | None] | None = None, set_priority: SetPriority | None = None,
                 lease_poll_s: float = LEASE_POLL_S, on_llm_enqueued: Callable[[], Any] | None = None,
                 stall_timeout_s: float | None = DEFAULT_STALL_TIMEOUT_S, on_stall: Callable[[str], None] | None = None):
        super().__init__(store, job, now=now, sleep=sleep, heartbeat_s=heartbeat_s, heartbeat_thread=heartbeat_thread,
                         wait_poll_s=wait_poll_s, memory_rss=memory_rss, set_priority=set_priority, lease_poll_s=lease_poll_s,
                         stall_timeout_s=stall_timeout_s, on_stall=on_stall)
        self.deps = deps
        self._explicit_config = config is not None
        self.config = config or JobConfig.from_json(job.get("config_json"))
        self.me: dict[str, Any] | None = None
        self.language: str | None = None                 # código do Whisper deste job (A-01)
        self.target_language = target_language(job)      # A-05: a troca de idioma pedida na reunião aberta
        self._on_llm_enqueued = on_llm_enqueued          # F5.28: lança o worker leve antes do `sync_text`
        self._plan: LanePlan | None = None               # F6.31: as faixas do job (None = em série)

    @property
    @override
    def respects_lease(self) -> bool:
        if self._explicit_config:
            return self.config.pause_on_record
        return bool(self.store.get(SPECS["pipeline.pause_on_record"]))

    @property
    @override
    def yields_cpu_on_record(self) -> bool:
        return True

    def _build_window_prompt(self, previous: Sequence[Word]) -> str:
        return build_prompt(self.config.glossary, self.meeting.get("expected_participants"), self.meeting.get("title"), previous,
                            self.meeting.get("glossary"))

    @override
    def _timings_dict(self) -> dict[str, Any]:
        """F5.16: sem diarização, a marca vai no `timings_json` e no `job_done` (`pipeline/no_diarization.py`)."""
        out = super()._timings_dict()
        deps = getattr(self, "deps", None)                       # a base grava antes de `deps` existir
        if deps is not None and not deps.diarization:
            out[no_diarization.KEY] = no_diarization.mark()
        with self._lock:
            merge_stats(self._echo_stats, out)                   # PF-07: os blocos do gate de eco do L, por etapa
        plan = getattr(self, "_plan", None)
        if plan is not None:
            out[LANES_KEY] = plan.as_dict()
        return out

    @override
    def _load_timings(self, text: str | None) -> None:
        super()._load_timings(text)
        self.timings.pop(no_diarization.KEY, None)               # a marca não é etapa: a retomada a refaz pelas dependências
        self.timings.pop(LANES_KEY, None)
        self._echo_stats: dict[str, EchoStats] = stats_from_json(text)      # PF-07: a retomada soma em cima das contagens gravadas

    @override
    def _end_step(self, step: JobStep, share: float = 1.0) -> None:
        super()._end_step(step, share)
        line = describe(self._echo_stats.get(str(step)))         # PF-07: a etapa passou pelo gate de eco do L
        if line:
            log.info("job %s etapa %s: %s", self.job_id, step, line)

    # ---------------------------------------------------------------- ciclo
    def run(self) -> JobStatus:
        meeting = self.store.get_meeting(self.meeting_id)
        if meeting is None:
            return self._fail(PermanentError("a reunião deste job não existe mais"), permanent=True)
        self.meeting = dict(meeting)
        self.language = self.target_language or whisper_code(meeting_language(self.store, self.meeting))
        self.me = dict(self.store.get_me() or {}) or None
        self._start_heartbeat()
        try:
            if self.kind == JobKind.EMBED_RANGE:
                from .embed_range import run_embed_range

                return run_embed_range(self, self.job)
            return self._execute()
        except JobCancelledError:
            return self._cancelled()
        except PermanentError as e:
            return self._fail(e, permanent=True)
        except Exception as e:  # qualquer falha da etapa vira `erro` com nova tentativa (item 11)
            return self._fail(e, permanent=False)
        finally:
            self._stop_heartbeat()

    @override
    def _execute(self) -> JobStatus:
        self.store.add_event(self.meeting_id, None, EventType.JOB_START,
                             {"job_id": self.job_id, "kind": str(self.kind), "attempts": self.job.get("attempts", 0),
                              "config": self.config.to_dict(), "language": self.language})
        self._log_language()
        if (not self.deps.diarization and self.kind == JobKind.REPROCESS                # F5.16: sem o token, não tira vozes
                and no_diarization.would_lose_voices(self.store, self.meeting_id, self.job_id)):
            raise PermanentError(no_diarization.REPROCESS_REFUSED)
        self._prepare()
        channels = ["R", "L"] if self.meeting.get("is_in_room") else ["R"]
        plan = plan_lanes(self.config, diarization=self.deps.diarization)
        if plan.parallel:
            clusters_by_channel, transcripts = self._run_lanes(plan, channels)
        else:
            clusters_by_channel = self._voices(channels)
            transcripts = {"R": self._transcribe("R", JobStep.TRANSCRIBE_R), "L": self._transcribe("L", JobStep.TRANSCRIBE_L)}
        self._segments(transcripts, clusters_by_channel, frozenset() if self.deps.diarization else frozenset(channels))
        return self._finish_ok()

    def _voices(self, channels: list[str], lanes: LaneState | None = None) -> dict[str, tuple[tuple[Turn, ...], dict[str, int],
                                                                                         list[ClusterRow]]]:
        """Diarizar e casar cada canal (clusters gravados: a revisão abre), depois o vetor do usuário no L."""
        clusters_by_channel: dict[str, tuple[tuple[Turn, ...], dict[str, int], list[ClusterRow]]] = {}
        for ch in channels if self.deps.diarization else ():                # F5.16: sem o token, sem diarização
            windows = self._diarize(ch, share=1.0 / len(channels))          # preset sala: o peso da etapa se divide (R2-20)
            clusters_by_channel[ch] = self._match(ch, windows)
        if lanes is not None:
            lanes.mark_voices_ready()
        if not self.deps.diarization:
            self._end_step(JobStep.DIARIZE)
            log.info("job %s: sem diarização (falta o token do Hugging Face): %s sem quem falou", self.job_id, "/".join(channels))
        elif "L" not in channels:
            self._embed_user_channel()
        self._end_step(JobStep.EMBED)
        self._end_step(JobStep.MATCH)
        return clusters_by_channel

    def _run_lanes(self, plan: LanePlan, channels: list[str]) -> tuple[dict[str, tuple[tuple[Turn, ...], dict[str, int],
                                                                                        list[ClusterRow]]], dict[str, list[Any]]]:
        """F6.31: as faixas do plano em threads próprias; sem diarização, as marcas de V saem antes, na thread do job."""
        self._plan = plan
        order = lane_order(plan, diarization=self.deps.diarization)
        if not self.deps.diarization:
            self._voices(channels)
        self._warm(order)
        state = LaneState(self, order)
        work: dict[str, Callable[[], Any]] = {
            VOICES: lambda: self._voices(channels, state),
            LANE_R: lambda: self._transcribe("R", JobStep.TRANSCRIBE_R),
            LANE_L: lambda: self._transcribe("L", JobStep.TRANSCRIBE_L),
            LANE_T: lambda: (self._transcribe("R", JobStep.TRANSCRIBE_R), self._transcribe("L", JobStep.TRANSCRIBE_L)),
        }
        log.info("job %s: faixas %s %s", self.job_id, "+".join(order), plan.as_dict())
        self._lanes = state
        try:
            out = state.run([(name, work[name]) for name in order])
        finally:
            self._done_weight = state.done_weight()
            self._lanes = None
        r, l_ = out[LANE_T] if LANE_T in out else (out[LANE_R], out[LANE_L])
        return out.get(VOICES, {}), {"R": r, "L": l_}

    def _warm(self, order: tuple[str, ...]) -> None:
        """F6.31: carrega os modelos na thread do job antes das faixas (torch e CTranslate2 sem import concorrente)."""
        adapters = [self.deps.diarizer(), self.deps.embedder()] if VOICES in order else []
        for adapter in [*adapters, self.deps.transcriber()]:
            load = getattr(adapter, "_load", None)
            if callable(load):
                load()

    def _log_language(self) -> None:
        if self.target_language is not None:
            source = "troca pedida na reunião; grava ao concluir"
        elif self.meeting.get("language"):
            source = "o da reunião"
        else:
            source = "a reunião não tinha idioma: gravado agora"
            self.store.meetings.set_language(self.meeting_id, self.language)
        log.info("job %s: transcrição em %s (%s)", self.job_id, self.language, source)

    def _pending_voices(self) -> bool:
        """Há voz do job por decidir (fora o `L` do usuário)? Decide se uma reunião `revisada` volta a `processada` (R2-11)."""
        return any(str(c["status"]) in (ClusterStatus.AMBIGUOUS, ClusterStatus.UNNAMED) and c.get("merged_into") is None
                   and not (c["channel"] == "L" and c["cluster"] == USER_CLUSTER)
                   for c in self.store.segments.list_clusters(self.meeting_id, self.job_id))

    @override
    def _finish_ok(self) -> JobStatus:
        self._done_weight = 1.0
        others = [c for c in self.store.segments.list_clusters(self.meeting_id) if int(c["job_id"]) != self.job_id]
        if self.kind == JobKind.REPROCESS or others:
            with self.store.transaction():
                self._transport_decisions(others)
                downgrade = self.kind == JobKind.REPROCESS and self._pending_voices()
                self.store.segments.swap_job(self.meeting_id, self.job_id, MeetingStatus.PROCESSED, downgrade_reviewed=downgrade)
                self._apply_language_change()
        else:
            with self.store.transaction():
                self.store.meetings.mark_processed(self.meeting_id, force=False)
                self._apply_language_change()
        self.store.jobs.delete_artifacts(self.job_id)
        self.store.jobs.finish(self.job_id, JobStatus.DONE, timings=self._timings_dict())
        self.store.set_setting("pipeline.rtf_json", update_rtf(self.store.get_setting("pipeline.rtf_json"), self.timings))
        self.store.add_event(self.meeting_id, None, EventType.JOB_DONE, {"job_id": self.job_id, "timings": self._timings_dict(),
                                                                          "llm_chain": True})   # F5.6 (A-12): a LLM vem depois
        log.info("job %s concluído: %s", self.job_id, self._timings_dict())
        self.status = JobStatus.DONE
        self._scrub_orphan_people()
        self._enqueue_llm()
        self._notify_llm_enqueued()                       # F5.28: esconde o boot do worker leve durante o `sync_text`
        self._index_after_pipeline()
        return JobStatus.DONE

    def _apply_language_change(self) -> None:
        if self.target_language is None:
            return
        if self.store.meetings.change_language(self.meeting_id, self.target_language, "usuario"):
            log.info("job %s: idioma da reunião %s: %s -> %s", self.job_id, self.meeting_id, self.meeting.get("language"),
                     self.target_language)

    def _index_after_pipeline(self) -> None:
        try:
            from ..rag.index import enqueue_index, sync_text
        except ImportError as e:
            log.warning("job %s: índice da busca indisponível: %s", self.job_id, e)
            return
        try:
            sync_text(self.store, self.meeting_id)
        except Exception as e:
            log.warning("job %s: trechos da busca não gravados (o job index refaz): %s", self.job_id, e)
        try:
            enqueue_index(self.store, self.meeting_id, "pipeline")
        except Exception as e:
            log.warning("job %s: não enfileirei o índice da busca: %s", self.job_id, e)

    def _enqueue_llm(self) -> None:
        try:
            from .llm_requests import after_pipeline

            after_pipeline(self.store, self.meeting_id, self.job_id, self.kind)
        except Exception as e:
            log.warning("job %s: não enfileirei o job de LLM: %s", self.job_id, e)

    def _notify_llm_enqueued(self) -> None:
        if self._on_llm_enqueued is None:
            return
        try:
            self._on_llm_enqueued()
        except Exception as e:
            log.warning("job %s: handoff antecipado para o worker leve falhou: %s", self.job_id, e)

    @override
    def _cancelled(self) -> JobStatus:
        clusters = self.store.segments.list_clusters(self.meeting_id, self.job_id)
        decided = any(str(c["status"]) in (ClusterStatus.CONFIRMED, ClusterStatus.IGNORED) or c.get("merged_into") is not None
                      for c in clusters if not (c["channel"] == "L" and c["cluster"] == USER_CLUSTER))
        with self.store.transaction():
            if decided:
                self.store.jobs.delete_artifacts(self.job_id, keep=(STITCH_ARTIFACT, str(JobStep.DIARIZE), EMBED_L_ARTIFACT))
            else:
                self.store.segments.delete_clusters(self.meeting_id, self.job_id)
                self.store.jobs.delete_artifacts(self.job_id)
        self.store.jobs.finish(self.job_id, JobStatus.CANCELLED, timings=self._timings_dict())
        self._event(EventType.JOB_CANCEL, {"job_id": self.job_id, "step": str(self._step or "")})
        log.info("job %s cancelado pelo usuário na etapa %s", self.job_id, self._step)
        self.status = JobStatus.CANCELLED
        return JobStatus.CANCELLED

    def _between_windows(self) -> None:
        self.checkpoint()

    def _echo_gate(self, channel: str, step: JobStep) -> EchoGate | None:
        if channel != "L" or self.meeting.get("is_in_room") or not self.config.echo_gate:
            return None
        self._timing(step)
        with self._lock:                                         # F6.31: V (embeddings) e L (Whisper) ao mesmo tempo
            stats = self._echo_stats.setdefault(str(step), EchoStats())
        return EchoGate(self.store, self.meeting_id, corr_min=self.config.echo_corr_min, silence_rms=self.config.silence_rms, stats=stats)

    def _prepare(self) -> None:
        def progress(message: str, fraction: float) -> None:
            self._touch_activity()
            self.store.jobs.set_progress(self.job_id, JobStep.DOWNLOAD, 0.0)
            log.info("job %s: %s (%.0f %%)", self.job_id, message, fraction * 100)
        self._step = JobStep.DOWNLOAD
        self.deps.prepare(progress)
        self._step = None
