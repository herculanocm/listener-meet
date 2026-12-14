"""`IndexJobRunner` (F5 item 5): o job `kind = index` no worker leve. Etapas `index_text` (trechos e FTS da reunião,
`rag.index.sync_text`) e `index_vectors` (os vetores que faltam do modelo ativo, `rag.index.fill_vectors`, com o progresso
por lote). Nunca espera a lease da gravação (um `index` parado seguraria todos os `llm` da fila leve, F5A-19). Sem embedder
pronto ou sem rede, conclui com o FTS e a nota "N trechos sem vetor: motivo" em `timings_json.index`, sem laço de
retentativa (a varredura da próxima abertura tenta de novo). Com os vetores automáticos desligados (`rag.auto_index`), só
o FTS, com a nota "vetores automáticos desligados", salvo o pedido forçado (`params_json.force`, "reindexar"). Dentro do
laço dos lotes só heartbeat e cancelamento, sem bloquear; a pausa manual da fila deixa os lotes no ar terminarem e espera
fora do laço (R5-04). Não grava `job_start`, `job_step` nem `job_done` em `events`:
o índice roda a cada edição e encheria a história da reunião; erro e cancelamento continuam lá.
F5.1 (A-06): com o embedder local, a lease da gravação (`pipeline.paused_until`, que só existe com `pause_on_record` ou com
o ao vivo) adia os vetores antes de cada lote: o job conclui com trechos e FTS, a nota "vetores adiados: gravando" e
`timings_json.index.deferred`, e a varredura ao parar ou cancelar a gravação completa (A-07); se a gravação parou antes de
o `concluído` ser gravado, o próprio job se põe de volta na fila (R10-05). O local que falha de passagem marca
`timings_json.index.retry` para a varredura (R10-04). Os pagos não esperam."""
from __future__ import annotations

import json
import time
from typing import Any, override

from ..config.defaults import SPECS
from ..llm.base import LLMProvider
from ..log import get_logger
from ..model import EventType, JobKind, JobStatus, JobStep, SummaryKind
from ..store import Store
from ..store.jobs import JobRow
from .base import PermanentError
from .jobbase import BaseJobRunner, JobCancelledError

log = get_logger("pipeline.index")

STEP_WEIGHTS: dict[str, float] = {JobStep.INDEX_TEXT: 0.1, JobStep.INDEX_VECTORS: 0.9}
_DIRTY_SQL = (
    "SELECT "
    "EXISTS (SELECT 1 FROM revisions WHERE entity IN ('meeting', 'cluster', 'summary', 'action', 'person') "
    "        AND julianday(created_at) >= julianday(?)) "
    "OR EXISTS (SELECT 1 FROM summaries WHERE meeting_id = ? AND kind IN (?, ?) "
    "           AND (julianday(created_at) >= julianday(?) OR text_edited IS NOT NULL)) "
    "OR EXISTS (SELECT 1 FROM action_items WHERE meeting_id = ? AND created_at IS NOT NULL "
    "           AND julianday(created_at) >= julianday(?)) "
    "OR EXISTS (SELECT 1 FROM llm_calls WHERE meeting_id = ? AND task IN ('revise', 'minutes', 'executive', 'title') "
    "           AND status = 'ok' AND julianday(created_at) >= julianday(?)) "
    "OR EXISTS (SELECT 1 FROM people WHERE julianday(updated_at) > julianday(?)) "
    "OR EXISTS (SELECT 1 FROM events WHERE meeting_id = ? AND type = ? AND julianday(created_at) >= julianday(?))"
)


class IndexJobRunner(BaseJobRunner):
    step_weights = STEP_WEIGHTS

    def __init__(self, store: Store, job: JobRow, *, provider: LLMProvider | None = None, **kw: Any):
        self.info: dict[str, Any] = {}                       # antes do super(): `_load_timings` restaura a tentativa anterior
        super().__init__(store, job, **kw)
        self._provider_override = provider
        self._is_local_embed = False

    @property
    @override
    def respects_lease(self) -> bool:
        return False

    def _llm_waiting(self) -> bool:
        """F6.19: com embedder local em CPU, cede entre lotes quando há job `llm` pronto para rodar."""
        return self._is_local_embed and bool(self.store.jobs.active(kinds=(JobKind.LLM,), due_only=True))

    def _index_paused(self) -> bool:
        return self._paused() or self._llm_waiting()

    def _wait(self) -> None:
        """O `wait` de `fill_vectors`: o `checkpoint()` e, no embedder local, espera cooperativa até os jobs `llm` terminarem."""
        self.checkpoint()
        while self._llm_waiting():
            self.sleep(min(0.5, self.wait_poll_s))
            self._beat()
            self.checkpoint()

    def run(self) -> JobStatus:
        if self.store.get_meeting(self.meeting_id) is None:
            return self._fail(PermanentError("a reunião deste job não existe mais"), permanent=True)
        self._start_heartbeat()
        try:
            return self._execute()
        except JobCancelledError:
            return self._cancelled()
        except Exception as e:  # falha fora do embedder (banco, bug): `erro` com nova tentativa
            return self._fail(e, permanent=False)
        finally:
            self._stop_heartbeat()

    @override
    def _execute(self) -> JobStatus:
        from ..rag.index import AUTO_OFF, FillResult, auto_index_enabled, embedder_status, fill_vectors, is_local, sync_text

        self._enter(JobStep.INDEX_TEXT)
        t0 = time.perf_counter()
        if (ready_chunks := self._synced_for_pipeline()) is not None:
            self.info.update(chunks=ready_chunks, kept=ready_chunks, added=0, removed=0, moved=0)
            log.debug("job index %s (reunião %s): %d trecho(s) já sincronizado(s) pelo pipeline; pulando sync_text",
                      self.job_id, self.meeting_id, ready_chunks)
        else:
            synced = sync_text(self.store, self.meeting_id)
            self.info.update(chunks=synced.total, kept=synced.kept, added=synced.added, removed=synced.removed, moved=synced.moved)
        self._timing(JobStep.INDEX_TEXT).wall_s += time.perf_counter() - t0
        self._done_weight = STEP_WEIGHTS[JobStep.INDEX_TEXT]
        self.checkpoint()
        self._enter(JobStep.INDEX_VECTORS)
        t0 = time.perf_counter()
        if self.forced or auto_index_enabled(self.store):
            self._is_local_embed = is_local(embedder_status(self.store).model_key)
            filled = fill_vectors(self.store, self.meeting_id, provider=self._provider_override, check=self._beat,
                                  paused=self._index_paused, wait=self._wait,
                                  on_progress=lambda done, total: self._progress(JobStep.INDEX_VECTORS, done / max(1, total)),
                                  defer=self._recording)            # só o local consulta (A-06)
        else:                                                  # vetores automáticos desligados: o FTS já foi; os vetores, não
            key = embedder_status(self.store).model_key
            n = self.store.rag.count_missing(self.meeting_id, key) if key else self.store.rag.count_chunks(self.meeting_id)
            filled = FillResult(key, n, 0, n, AUTO_OFF)
        timing = self._timing(JobStep.INDEX_VECTORS, filled.model_key or "")
        timing.wall_s += time.perf_counter() - t0
        self.info.update(model=filled.model_key, wanted=filled.wanted, vectors=filled.written, missing=filled.missing,
                         calls=filled.calls, cost_usd=round(filled.cost_usd, 6), note=filled.note, deferred=filled.deferred,
                         retry=filled.retry)
        if filled.note:
            log.info("job index %s (reunião %s): %s", self.job_id, self.meeting_id, filled.note)
        return self._finish_ok()

    def _params(self) -> dict[str, Any]:
        try:
            params = json.loads(self.job.get("params_json") or "{}")
        except ValueError:
            return {}
        return params if isinstance(params, dict) else {}

    @property
    def forced(self) -> bool:
        """O pedido do usuário ("reindexar", L5): os vetores saem mesmo com os vetores automáticos desligados."""
        return bool(self._params().get("force"))

    def _synced_for_pipeline(self) -> int | None:
        """F5.28: com `reason == 'pipeline'` (não forçado), devolve o total de trechos se `rag_chunks` já está sincronizado
        para o `job_id` vigente sem revisões, edições nem atas/LLM posteriores; senão None (roda `sync_text`)."""
        if self.forced or self._params().get("reason") != "pipeline":
            return None
        job_id = self.store.segments.current_job_id(self.meeting_id)
        if job_id is None:
            return None
        row = self.store._q(
            "SELECT COUNT(*), MIN(created_at), SUM(CASE WHEN job_id = ? THEN 1 ELSE 0 END), "
            "MIN(COALESCE(title, '')), MAX(COALESCE(title, '')) FROM rag_chunks WHERE meeting_id = ?",
            (job_id, self.meeting_id),
        )[0]
        total, since, matching, min_title, max_title = int(row[0]), row[1], int(row[2] or 0), str(row[3] or ""), str(row[4] or "")
        if total <= 0 or matching != total or not since:
            return None
        m = self.store.get_meeting(self.meeting_id) or {}
        expected_title = str(m.get("title") or m.get("title_llm") or "")
        if min_title != expected_title or max_title != expected_title:
            return None
        dirty = self.store._q(_DIRTY_SQL, (since, self.meeting_id, str(SummaryKind.MINUTES), str(SummaryKind.EXECUTIVE), since,
                                           self.meeting_id, since, self.meeting_id, since, since, self.meeting_id,
                                           str(EventType.PROFILE_CONFIRM), since))[0][0]
        return None if dirty else total

    def _beat(self) -> None:
        """O que roda dentro do laço dos lotes: heartbeat e cancelamento, sem bloquear (R5-04)."""
        self._touch_activity()
        self.store.jobs.heartbeat(self.job_id)
        if self.store.jobs.cancel_requested(self.job_id):
            raise JobCancelledError

    def _recording(self) -> bool:
        """Com `pipeline.pause_on_record` ligado e lease de pé (A-06), o local adia vetores; desligado, segue em paralelo."""
        if not self.store.get(SPECS["pipeline.pause_on_record"]):
            return False
        return self._lease_active()

    def _enter(self, step: JobStep) -> None:
        """`_begin_step` sem o evento `job_step` (ver o docstring do módulo)."""
        self._touch_activity()
        self._step, self._share = step, 1.0
        self.store.jobs.set_progress(self.job_id, step, self._fraction(0.0), self._timings_dict())

    @override
    def _finish_ok(self) -> JobStatus:
        self._done_weight = 1.0
        self.store.jobs.finish(self.job_id, JobStatus.DONE, timings=self._timings_dict())
        log.info("job index %s concluído (reunião %s): %s", self.job_id, self.meeting_id, self.info)
        self.status = JobStatus.DONE
        if self.info.get("deferred"):
            self._requeue_if_stopped()
        return JobStatus.DONE

    def _requeue_if_stopped(self) -> None:
        """R10-05: a gravação pode ter parado entre a leitura da lease (antes do lote) e o `concluído` gravado: a varredura da
        parada rodou com este job ainda `rodando` e não o achou entre os adiados. Gravado o `concluído`, a lease é relida e,
        já sem gravação, o `index` volta à fila agora (gravar primeiro e conferir depois fecha a janela; uma varredura que
        também o ache não duplica: um pendente por reunião)."""
        if self._recording():
            return
        from ..rag.index import enqueue_index

        try:
            if enqueue_index(self.store, self.meeting_id, "sweep") is not None:
                log.info("reunião %s: a gravação acabou durante o índice; os vetores adiados voltaram à fila", self.meeting_id)
        except Exception as e:  # banco ocupado: a varredura da próxima parada ou abertura completa
            log.warning("reunião %s: não pus de volta na fila os vetores adiados: %s", self.meeting_id, e)

    @override
    def _timings_dict(self) -> dict[str, Any]:
        out = super()._timings_dict()
        out["index"] = dict(self.info)
        return out

    @override
    def _load_timings(self, text: str | None) -> None:
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            data = {}
        info = data.pop("index", None) if isinstance(data, dict) else None
        super()._load_timings(json.dumps(data) if data else None)
        if isinstance(info, dict):
            self.info.update(info)
