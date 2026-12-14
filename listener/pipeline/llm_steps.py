"""`LlmJobRunner` (F3, F6.19): o job `kind = llm` no worker leve (`IDENTIFY` paralelo a `REVISE -> MINUTES -> PARALLEL` e
semáforo global `global_sem`). Contexto/enfileiramento em `llm_context.py`; tarefas em `llm_tasks.py` (`<= 400` L cada)."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, override

from ..llm import feedback_learn, prompts, redact
from ..llm.aio import watched
from ..llm.base import LlmError, LLMProvider, ProviderUnavailableError, classify_exception
from ..llm.costs import cost_usd, fmt_usd
from ..llm.jobconfig import LlmJobConfig
from ..llm.registry import build_provider
from ..llm.schema import schema_hash
from ..llm.types import TASK_CLASS, TASK_REASONING, Completion, LlmTask, Message, ModelClass, Request
from ..log import get_logger
from ..model import EventType, JobStatus, JobStep, LlmCallStatus, step_task
from ..store import Store
from ..store.jobs import JobRow
from ..store.llm_calls import LlmCallInsert
from . import summary_gate
from .jobbase import BaseJobRunner, Clock, JobCancelledError, Sleep
from .llm_context import (BLOCK_SHARE, DATE_RE, ESTIMATE, FIRST_GROUP, IDENTIFY_NEIGHBOURS, MAX_OUTPUT, NO_PROVIDER,
                          NO_SPEECH, OPTIONAL, PARALLEL, PENDING, REQUEST_ONLY, REVISE_BLOCK, REVISE_CONTEXT, SHORT_CHARS,
                          SIM_MIN, SIM_MIN_SHORT, STALE_TRANSCRIPT, STEP_TASK, STOPWORDS, TASK_ORDER, TASKS_AFTER_MEETING,
                          TASKS_AFTER_REPROCESS, WINDOW_SHARE, Context, accept_revision, auto_skip_reason, auto_tasks_for,
                          build_context, cancel_stale_llm_jobs, enqueue_after_pipeline, enqueue_llm_job, enqueue_test_job,
                          estimate_meeting_usd, estimate_steps, job_params, llm_config_snapshot, match_person, neighbourhood,
                          tasks_of)
from .llm_hierarchical import split_blocks
from .llm_outcome import TaskOutcome, llm_timings
from .llm_tasks import _LlmTasksMixin

log = get_logger("pipeline.llm")


def _all_cancelled(eg: BaseExceptionGroup[BaseException]) -> bool:
    return all(_all_cancelled(e) if isinstance(e, BaseExceptionGroup) else isinstance(e, JobCancelledError)
               for e in eg.exceptions)


class LlmJobRunner(_LlmTasksMixin, BaseJobRunner):
    def __init__(self, store: Store, job: JobRow, *, provider: LLMProvider | None = None, config: LlmJobConfig | None = None,
                 now: Clock | None = None, sleep: Sleep | None = None, heartbeat_s: float = 15.0, heartbeat_thread: bool = True,
                 wait_poll_s: float = 5.0, memory_rss: Callable[[], int | None] | None = None,
                 global_sem: threading.BoundedSemaphore | None = None):
        self.cost_usd = 0.0                              # antes do super(): `_load_timings` restaura as tentativas anteriores
        self.calls = 0
        super().__init__(store, job, now=now, sleep=sleep, heartbeat_s=heartbeat_s, heartbeat_thread=heartbeat_thread,
                         wait_poll_s=wait_poll_s, memory_rss=memory_rss, stall_timeout_s=None)
        self._provider_override = provider
        self.config: LlmJobConfig = config or LlmJobConfig()
        self.tasks: list[JobStep] = []
        self._speakers = ""
        self.parent_job_id: int = 0
        self.auto = False
        self.outcomes: dict[JobStep, TaskOutcome] = {}
        self.estimated_usd: float | None = None
        self._skipped: dict[str, str] = {}
        self._done_steps: set[JobStep] = set()
        self._prices: list[Any] = []
        self._sem: asyncio.Semaphore | None = None
        self._global_sem = global_sem
        self._provider: LLMProvider | None = None
        self.ctx: Context | None = None
        self._last_call_id: int | None = None
        self._transcript_token_count = 0

    @property
    @override
    def respects_lease(self) -> bool:
        return False

    def run(self) -> JobStatus:
        if self.store.get_meeting(self.meeting_id) is None:
            return self._fail(ProviderUnavailableError("a reunião deste job não existe mais"), permanent=True)
        self._start_heartbeat()
        try:
            return self._execute()
        except JobCancelledError:
            return self._cancelled()
        except BaseExceptionGroup as eg:
            if _all_cancelled(eg):
                return self._cancelled()
            return self._fail(eg, permanent=False)
        except LlmError as e:
            return self._fail(e, permanent=e.permanent)
        except Exception as e:
            return self._fail(e, permanent=False)
        finally:
            self._stop_heartbeat()

    @override
    def _execute(self) -> JobStatus:
        params = job_params(self.job)
        self.tasks = [t for t in TASK_ORDER if t in tasks_of(self.job)]
        self.auto = bool(params.get("auto"))
        parent = params.get("parent_job_id")
        if parent is None:
            parent = self.store.segments.current_job_id(self.meeting_id)
        if any(t != JobStep.TEST for t in self.tasks):
            if parent is None:
                raise ProviderUnavailableError("a reunião ainda não foi processada: sem transcrição para a IA")
            if (int(parent) != self.store.segments.current_job_id(self.meeting_id)
                    or not self.store.segments.count_segments(self.meeting_id, int(parent), with_text=True)):
                raise LlmError(STALE_TRANSCRIPT, permanent=True)
        self.parent_job_id = int(parent or 0)
        if not self.config.ready:
            self.config = LlmJobConfig.for_job(self.store, self.job, self.tasks)
        if not self.config.ready:
            self.config = LlmJobConfig.from_store(self.store)
        if not self.config.ready:
            raise ProviderUnavailableError("nenhum provedor de IA ativo com modelo: escolha um nas Configurações (LLM)")
        redact.GLOBAL.add(self.store.providers.key(self.config.provider_id))
        if not self.tasks:
            raise ProviderUnavailableError("job llm sem tarefas")
        self.store.add_event(self.meeting_id, None, EventType.JOB_START,
                             {"job_id": self.job_id, "kind": str(self.kind), "tasks": [str(t) for t in self.tasks],
                              "parent_job_id": self.parent_job_id, "provider": self.config.provider_id, "fast": self.config.fast_model,
                              "strong": self.config.strong_model, "attempts": self.job.get("attempts", 0)})
        self._done_steps = {t for t in self.tasks if 0 in self.store.jobs.artifact_indexes(self.job_id, t)}
        self._prices = self.store.providers.list_prices(self.config.provider_kind or None)
        if any(t != JobStep.TEST for t in self.tasks):
            self.ctx = ctx = build_context(self.store, self.meeting_id, self.parent_job_id)
            self._speakers = summary_gate.rows_digest(ctx.segments, ctx.people, ctx.clusters, self.parent_job_id, key="t_start_ms")
        asyncio.run(watched(self._run_tasks()))
        failed = [o for o in self.outcomes.values() if not o.ok]
        return self._fail_partial(failed) if failed else self._finish_ok()

    @override
    def _finish_ok(self) -> JobStatus:
        self.store.jobs.delete_artifacts(self.job_id)
        self.store.jobs.finish(self.job_id, JobStatus.DONE, timings=self._timings_dict())
        self.store.add_event(self.meeting_id, None, EventType.JOB_DONE,
                             {"job_id": self.job_id, "kind": str(self.kind), "tasks": [str(t) for t in self.tasks], "calls": self.calls,
                              "cost_usd": round(self.cost_usd, 6), "skipped": dict(self._skipped)})
        log.info("job llm %s concluído: %d chamada(s), %s%s", self.job_id, self.calls, fmt_usd(self.cost_usd),
                 f"; puladas: {', '.join(self._skipped)}" if self._skipped else "")
        self.status = JobStatus.DONE
        self._scrub_orphan_people()
        self._enqueue_index()
        self._maybe_update_minutes_memo()
        return JobStatus.DONE

    def _maybe_update_minutes_memo(self) -> None:
        if JobStep.MINUTES not in self.outcomes or self.store.jobs.cancel_requested(self.job_id):
            return
        try:
            if feedback_learn.minutes_memo_due(self.store):
                feedback_learn.run_minutes_memo(self.store, provider=self._provider_override)
        except Exception as e:
            log.debug("job llm %s: atualização de minutes.memo ignorada (%s)", self.job_id, type(e).__name__)

    def _fail_partial(self, failed: list[TaskOutcome]) -> JobStatus:
        names = [step_task(o.step) for o in failed]
        first = failed[0].error or "falha"
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " e " + names[-1]
        message = redact.GLOBAL.redact(f"{joined} falhou: {first}" if len(names) == 1 else f"{joined} falharam: {first}")
        permanent = all(o.permanent for o in failed)
        log.error("job llm %s: %s", self.job_id, message)
        self.store.jobs.finish(self.job_id, JobStatus.ERROR, error=message, timings=self._timings_dict(), count_attempt=not permanent)
        self.store.add_event(self.meeting_id, None, EventType.JOB_ERROR,
                             {"job_id": self.job_id, "kind": str(self.kind), "failed": [str(o.step) for o in failed], "error": message,
                              "permanent": permanent, "cost_usd": round(self.cost_usd, 6)})
        self.status = JobStatus.ERROR
        self._enqueue_index()
        return JobStatus.ERROR

    def _enqueue_index(self) -> None:
        if not any(o.ok and not o.skipped and o.step != JobStep.TEST for o in self.outcomes.values()):
            return
        try:
            from ..rag.index import enqueue_index

            enqueue_index(self.store, self.meeting_id, "llm")
        except Exception as e:
            log.warning("job llm %s: não enfileirei o índice da busca: %s", self.job_id, e)

    @override
    def _error_text(self, e: BaseException) -> str:
        return redact.GLOBAL.redact(super()._error_text(e))

    @override
    def _timings_dict(self) -> dict[str, Any]:
        return {**super()._timings_dict(), "llm": llm_timings(self.outcomes, self._skipped, self.cost_usd, self.estimated_usd, self.calls)}

    @override
    def _load_timings(self, text: str | None) -> None:
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            data = {}
        llm = data.pop("llm", None) if isinstance(data, dict) else None
        super()._load_timings(json.dumps(data) if data else None)
        if isinstance(llm, dict):
            self.cost_usd, self.calls = float(llm.get("cost_usd") or 0.0), int(llm.get("calls") or 0)

    async def _pause_or_stopping(self) -> bool:
        self._touch_activity()
        self.store.jobs.heartbeat(self.job_id)
        if self.store.jobs.cancel_requested(self.job_id):
            return True
        waited = False
        while self._paused():
            if not waited:
                waited = self._waiting()
            await asyncio.to_thread(self.sleep, self.wait_poll_s)
            self._touch_activity()
            self.store.jobs.heartbeat(self.job_id)
            if self.store.jobs.cancel_requested(self.job_id):
                return True
        if waited:
            self.store.jobs.set_status(self.job_id, JobStatus.RUNNING, self._step)
        return False

    async def _run_minutes_branch(self) -> None:
        if JobStep.REVISE in self.tasks:
            await self._run_step(JobStep.REVISE, check=False)
        if await self._pause_or_stopping():
            return
        rev = self.outcomes.get(JobStep.REVISE)
        if rev is not None and rev.ok and not rev.skipped:
            self.ctx = build_context(self.store, self.meeting_id, self.parent_job_id)
        await self._run_step(JobStep.MINUTES, check=False)
        if await self._pause_or_stopping():
            return
        after = [s for s in PARALLEL if s in self.tasks]
        if after:
            async with asyncio.TaskGroup() as tg:
                for s in after:
                    tg.create_task(self._run_step(s, check=False))

    async def _run_tasks(self) -> None:
        cfg = self.config
        self._sem = asyncio.Semaphore(max(1, cfg.max_parallel))
        own = self._provider_override is None
        provider = self._provider_override or build_provider(self.store, cfg.provider_id)[0]
        self._provider = provider
        try:
            await self._plan_costs()
            if JobStep.TEST in self.tasks:
                await self._run_step(JobStep.TEST)
            if JobStep.MINUTES not in self.tasks:
                has_summary = JobStep.EXECUTIVE in self.tasks or JobStep.PRE_SUMMARY in self.tasks
                await self._run_group([s for s in FIRST_GROUP if s in self.tasks and (s != JobStep.TITLE or not has_summary)])
                await self._run_group([s for s in PARALLEL if s in self.tasks and (s != JobStep.TITLE or has_summary)])
            elif JobStep.IDENTIFY not in self.tasks:
                await self.acheckpoint()
                await self._run_minutes_branch()
                await self.acheckpoint()
            else:
                await self.acheckpoint()
                async with asyncio.TaskGroup() as tg:
                    tg.create_task(self._run_step(JobStep.IDENTIFY, check=False))
                    tg.create_task(self._run_minutes_branch())
                await self.acheckpoint()
        finally:
            if own:
                await provider.aclose()

    async def _run_group(self, steps: list[JobStep]) -> None:
        if not steps:
            return
        await self.acheckpoint()
        async with asyncio.TaskGroup() as tg:
            for s in steps:
                tg.create_task(self._run_step(s, check=False))
        await self.acheckpoint()

    async def _run_step(self, step: JobStep, check: bool = True) -> None:
        if check:
            await self.acheckpoint()
        if str(step) in self._skipped:
            self.outcomes[step] = TaskOutcome(step, True, skipped=self._skipped[str(step)])
            self._advance(step)
            return
        if step in self._done_steps:
            self.outcomes[step] = TaskOutcome(step, True)
            self._advance(step)
            return
        if self._step != step:
            self._step = step
            self.store.add_event(self.meeting_id, None, EventType.JOB_STEP, {"job_id": self.job_id, "step": str(step)})
        self.store.jobs.set_progress(self.job_id, step, self._done_fraction(), self._timings_dict())
        t0 = time.perf_counter()
        try:
            await TASK_FN[step](self)
            self.store.jobs.put_artifact(self.job_id, step, 0, b"ok")
            self.outcomes[step] = TaskOutcome(step, True)
        except JobCancelledError:
            raise
        except LlmError as e:
            log.warning("job llm %s: tarefa %s falhou: %s", self.job_id, step, redact.GLOBAL.redact(str(e)))
            self.outcomes[step] = TaskOutcome(step, False, redact.GLOBAL.redact(str(e)), e.permanent)
        except Exception as e:
            log.exception("job llm %s: tarefa %s falhou", self.job_id, step)
            self.outcomes[step] = TaskOutcome(step, False, redact.GLOBAL.redact(f"{type(e).__name__}: {e}"))
        self._timing(step, self.config.fast_model).wall_s += time.perf_counter() - t0
        self._advance(step)

    def _done_fraction(self) -> float:
        return round(len(self.outcomes) / max(1, len(self.tasks)), 4)

    def _advance(self, step: JobStep) -> None:
        self.store.jobs.set_progress(self.job_id, step, self._done_fraction(), self._timings_dict())

    @asynccontextmanager
    async def _acquire_slot(self) -> AsyncIterator[None]:
        if self._provider is None or self._sem is None:
            raise LlmError("runner sem provedor")
        async with self._sem:
            if self._global_sem is None:
                yield
                return
            await asyncio.to_thread(self._global_sem.acquire)
            try:
                yield
            finally:
                self._global_sem.release()

    async def _call(self, task: LlmTask, messages: tuple[Message, ...], schema: dict | None, *, strategy: str = "direct",
                    cache_prefix: bool = False) -> tuple[Completion, int]:
        async with self._acquire_slot():
            return await self._call_locked(task, messages, schema, strategy=strategy, cache_prefix=cache_prefix)

    async def _call_if_active(self, task: LlmTask, messages: tuple[Message, ...], schema: dict | None, *, strategy: str = "direct",
                              cache_prefix: bool = False) -> tuple[Completion, int] | None:
        if self.store.jobs.cancel_requested(self.job_id):
            return None
        async with self._acquire_slot():
            if self.store.jobs.cancel_requested(self.job_id):
                return None
            return await self._call_locked(task, messages, schema, strategy=strategy, cache_prefix=cache_prefix)

    async def _call_locked(self, task: LlmTask, messages: tuple[Message, ...], schema: dict | None, *, strategy: str = "direct",
                           cache_prefix: bool = False) -> tuple[Completion, int]:
        provider = self._provider
        if provider is None:
            raise LlmError("runner sem provedor")
        strong = TASK_CLASS[task] == ModelClass.STRONG
        model = self.config.model_for(strong)
        req = Request(task, model, messages, schema, temperature=0.2, max_output_tokens=MAX_OUTPUT.get(task, 4096),
                      reasoning=TASK_REASONING[task], timeout_s=240.0 if strong else 120.0, cache_prefix=cache_prefix)
        payload_req = ([{"role": str(m.role), "text": m.text, "audio": [a.label for a in m.audio],
                         **({"images": [img.describe() for img in m.images]} if m.images else {})} for m in messages]
                       if self.config.store_payloads else None)
        tpl_sfx = self._ctx().template_version_suffix if task == LlmTask.MINUTES and self.ctx is not None else ""
        version, digest = self.config.version(task) + tpl_sfx, (schema_hash(schema) if schema else None)
        t0 = time.perf_counter()
        try:
            comp = await provider.complete(req)
        except Exception as e:
            err = classify_exception(e)
            latency = int((time.perf_counter() - t0) * 1000)
            self.calls += 1
            self.store.llm_calls.insert(LlmCallInsert(self.meeting_id, self.parent_job_id, str(task), self.config.provider_id, model,
                                                      version, digest, 0, 0, 0, 0, None, latency, LlmCallStatus.ERROR,
                                                      redact.GLOBAL.redact(str(err)), strategy, payload_req, None),
                                        store_payloads=self.config.store_payloads)
            raise err from e
        cost = cost_usd(comp.usage, self._price(comp.model or model))
        self.cost_usd += cost or 0.0
        self.calls += 1
        payload_resp = ({"text": comp.text, "data": comp.data, "finish": comp.finish, "raw_id": comp.raw_id}
                        if self.config.store_payloads else None)
        u = comp.usage
        call_id = self.store.llm_calls.insert(LlmCallInsert(self.meeting_id, self.parent_job_id, str(task), self.config.provider_id,
                                                            comp.model or model, version, digest, u.input_tokens, u.output_tokens,
                                                            u.cached_tokens, u.audio_tokens, cost, comp.latency_ms, LlmCallStatus.OK, None,
                                                            strategy, payload_req, payload_resp), store_payloads=self.config.store_payloads)
        self._last_call_id = call_id
        return comp, call_id

    def _ctx(self) -> Context:
        if self.ctx is None:
            raise LlmError("contexto da reunião não carregado")
        return self.ctx


TASK_FN: dict[JobStep, Callable[[LlmJobRunner], Awaitable[None]]] = {
    JobStep.TEST: LlmJobRunner._task_test, JobStep.IDENTIFY: LlmJobRunner._task_identify, JobStep.MINUTES: LlmJobRunner._task_minutes,
    JobStep.EXECUTIVE: LlmJobRunner._task_executive, JobStep.PRE_SUMMARY: LlmJobRunner._task_pre_summary,
    JobStep.TITLE: LlmJobRunner._task_title, JobStep.REVISE: LlmJobRunner._task_revise,
}

__all__ = ["BLOCK_SHARE", "DATE_RE", "ESTIMATE", "FIRST_GROUP", "IDENTIFY_NEIGHBOURS", "MAX_OUTPUT", "NO_PROVIDER",
           "NO_SPEECH", "OPTIONAL", "PARALLEL", "PENDING", "REQUEST_ONLY", "REVISE_BLOCK", "REVISE_CONTEXT", "SHORT_CHARS",
           "SIM_MIN", "SIM_MIN_SHORT", "STALE_TRANSCRIPT", "STEP_TASK", "STOPWORDS", "TASKS_AFTER_MEETING",
           "TASKS_AFTER_REPROCESS", "TASK_FN", "TASK_ORDER", "WINDOW_SHARE", "Context", "LlmJobRunner", "accept_revision",
           "auto_skip_reason", "auto_tasks_for", "build_context", "cancel_stale_llm_jobs", "enqueue_after_pipeline",
           "enqueue_llm_job", "enqueue_test_job", "estimate_meeting_usd", "estimate_steps", "job_params",
           "llm_config_snapshot", "match_person", "neighbourhood", "prompts", "split_blocks", "tasks_of"]
