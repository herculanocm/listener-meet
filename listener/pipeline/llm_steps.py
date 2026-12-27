"""`LlmJobRunner` (F3, F6.19): o job `kind = llm` no worker leve (`IDENTIFY` paralelo a `REVISE -> MINUTES -> PARALLEL` e
semáforo global `global_sem`). Contexto/enfileiramento em `llm_context.py`; tarefas em `llm_tasks.py` (`<= 400` L cada)."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from typing import Any, override

from ..config.defaults import SPECS
from ..llm import prompts, redact
from ..llm.aio import watched
from ..llm.base import LlmError, LLMProvider, ProviderUnavailableError, classify_exception
from ..llm.costs import cost_usd, fmt_usd
from ..llm.jobconfig import LlmJobConfig
from ..llm.registry import build_provider
from ..llm.types import Completion, LlmTask, Message
from ..log import get_logger
from ..model import EventType, JobKind, JobStatus, JobStep, step_task
from ..store import Store
from ..store.jobs import JobRow
from . import summary_gate
from .jobbase import BaseJobRunner, Clock, JobCancelledError, Sleep
from .llm_context import (BLOCK_SHARE, DATE_RE, ESTIMATE, FIRST_GROUP, IDENTIFY_NEIGHBOURS, MAX_OUTPUT, NO_PROVIDER,
                          NO_SPEECH, OPTIONAL, PARALLEL, PENDING, REQUEST_ONLY, REVISE_BLOCK, REVISE_CONTEXT, SHORT_CHARS,
                          SIM_MIN, SIM_MIN_SHORT, STALE_TRANSCRIPT, STEP_TASK, STOPWORDS, TASK_ORDER, TASKS_AFTER_MEETING,
                          TASKS_AFTER_REPROCESS, WINDOW_SHARE, Context, accept_revision, auto_skip_reason, auto_tasks_for,
                          build_context, cancel_stale_llm_jobs, estimate_meeting_usd, estimate_steps, format_partial_failure,
                          insert_call_error, insert_call_ok, job_params, llm_config_snapshot, match_person, neighbourhood,
                          prepare_call_request, run_post_llm_hooks, tasks_of, validate_llm_job)
from .llm_hierarchical import split_blocks
from .llm_outcome import TaskOutcome, llm_timings
from .llm_tasks import _LlmTasksMixin
from .reprocess import target_language
from .visual_selection import Selection

log = get_logger("pipeline.llm")


def enqueue_llm_job(store: Store, meeting_id: int, tasks: Sequence[JobStep | str], parent_job_id: int | None = None,
                    *, auto: bool = False, requested: bool = False, mode: str | None = None,
                    include_screen: bool | None = None, screen_selection: Selection | None = None) -> int | None:
    """Job `llm` com a lista de tarefas; só com provedor ativo com chave. `parent_job_id` nulo = o vigente."""
    names = [str(t) for t in tasks]
    if not requested and {str(t) for t in REQUEST_ONLY} & set(names):
        log.warning("reunião %s: %s só a pedido (F5.6); nenhum job llm criado", meeting_id, ", ".join(names))
        return None
    if store.providers.active_with_key("llm") is None:
        log.info("reunião %s: sem provedor de LLM ativo com chave; nenhum job llm criado", meeting_id)
        return None
    parent = parent_job_id if parent_job_id is not None else store.segments.current_job_id(meeting_id)
    if parent is None:
        log.info("reunião %s: sem job de pipeline concluído; nenhum job llm criado", meeting_id)
        return None
    params: dict[str, Any] = {"tasks": names, "parent_job_id": int(parent), "auto": bool(auto)} | ({"mode": mode} if mode else {})
    if include_screen is not None:
        params["include_screen"] = bool(include_screen)
    if screen_selection is not None:
        params["screen_selection"] = screen_selection
    job_id = store.jobs.enqueue_if_meeting(meeting_id, JobKind.LLM, params)
    log.info("reunião %s: job llm %s (%s)", meeting_id, f"{job_id} enfileirado" if job_id else "não criado: excluída", ", ".join(names))
    return job_id


def enqueue_after_pipeline(store: Store, meeting_id: int, parent_job_id: int, kind: JobKind | str,
                           carried: Iterable[JobStep] = ()) -> int | None:
    """O núcleo depois do processamento (F5.6 A-05), conforme `llm.auto_tasks` e o tipo do job pai."""
    with store.transaction():
        manual = (cancel_stale_llm_jobs(store, meeting_id, parent_job_id) | set(carried)) - REQUEST_ONLY
        if target_language(store.jobs.get(parent_job_id)) is not None:
            manual |= set(TASKS_AFTER_MEETING)
            auto = False
            log.info("reunião %s, job %s: troca de idioma; o núcleo da LLM entra como pedido manual (A-06)", meeting_id, parent_job_id)
        else:
            auto = bool(store.get(SPECS["llm.auto_tasks"]))
        if not auto and not manual:
            return None
        if store.segments.count_segments(meeting_id, parent_job_id, with_text=True) == 0:
            log.info("reunião %s, job %s: nenhum job llm criado: %s", meeting_id, parent_job_id, NO_SPEECH)
            return None
        chosen = set(auto_tasks_for(store, meeting_id, kind) if auto else ()) | manual
        return enqueue_llm_job(store, meeting_id, [t for t in TASK_ORDER if t in chosen], parent_job_id, auto=auto)


def enqueue_test_job(store: Store, meeting_id: int | None = None) -> int | None:
    if meeting_id is None:
        meetings = store.list_meetings()
        if not meetings:
            return None
        meeting_id = int(meetings[0]["id"])
    return store.jobs.enqueue(meeting_id, JobKind.LLM, {"tasks": [str(JobStep.TEST)], "parent_job_id": None, "auto": False})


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
        self.tasks, self.auto, self.parent_job_id, self.config = validate_llm_job(
            self.store, self.meeting_id, self.job, self.config,
        )
        redact.GLOBAL.add(self.store.providers.key(self.config.provider_id))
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
        run_post_llm_hooks(self.store, self.meeting_id, self.job_id, self.outcomes, self._provider_override)
        return JobStatus.DONE

    def _fail_partial(self, failed: list[TaskOutcome]) -> JobStatus:
        message, permanent = format_partial_failure([step_task(o.step) for o in failed], failed)
        log.error("job llm %s: %s", self.job_id, message)
        self.store.jobs.finish(self.job_id, JobStatus.ERROR, error=message, timings=self._timings_dict(), count_attempt=not permanent)
        self.store.add_event(self.meeting_id, None, EventType.JOB_ERROR,
                             {"job_id": self.job_id, "kind": str(self.kind), "failed": [str(o.step) for o in failed], "error": message,
                              "permanent": permanent, "cost_usd": round(self.cost_usd, 6)})
        self.status = JobStatus.ERROR
        run_post_llm_hooks(self.store, self.meeting_id, self.job_id, self.outcomes, self._provider_override)
        return JobStatus.ERROR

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
        if not self.outcomes[JobStep.MINUTES].ok and job_params(self.job).get("screen_selection"):
            return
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
            else:
                await self.acheckpoint()
                async with asyncio.TaskGroup() as tg:
                    tg.create_task(self._run_step(JobStep.IDENTIFY, check=False))
                    tg.create_task(self._run_minutes_branch())
            if all(o.ok for o in self.outcomes.values()):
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
        if all(o.ok for o in self.outcomes.values()):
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
        req, model, version, digest, payload_req = prepare_call_request(
            self.config, self.ctx, task, messages, schema, cache_prefix=cache_prefix,
        )
        t0 = time.perf_counter()
        try:
            comp = await provider.complete(req)
        except Exception as e:
            err = classify_exception(e)
            self.calls += 1
            insert_call_error(self.store, self.meeting_id, self.parent_job_id, self.config, task, model, version,
                              digest, int((time.perf_counter() - t0) * 1000), err, strategy, payload_req)
            raise err from e
        cost = cost_usd(comp.usage, self._price(comp.model or model))
        self.cost_usd += cost or 0.0
        self.calls += 1
        call_id = insert_call_ok(self.store, self.meeting_id, self.parent_job_id, self.config, task, model, version,
                                 digest, comp, cost, strategy, payload_req)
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
