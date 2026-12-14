"""Pool concorrente do worker leve (`--worker --light`, F6.19): processa múltiplos `JobKind.LLM` de reuniões distintas em
paralelo compartilhando um semáforo global `llm.max_parallel`, enquanto mantém `JobKind.INDEX` num slot independente (`1`)
que nunca bloqueia novos jobs `LLM`."""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress

from ..config.defaults import SPECS
from ..log import get_logger
from ..model import LIGHT_JOB_KINDS, JobKind, JobStatus
from ..store import Store
from ..store.jobs import JobRow

log = get_logger("worker")

MAX_LLM_SLOTS = 4
MIN_LLM_SLOTS = 2
ACTIVE_INDEX_POLL_S = 0.5


def _run_pooled_job(store: Store, job: JobRow, *, execute: Callable[[Store, JobRow, threading.BoundedSemaphore], JobStatus | None],
                    global_sem: threading.BoundedSemaphore, wake: threading.Event) -> JobStatus | None:
    job_id = int(job["id"])
    try:
        log.info("job %s (reunião %s, %s) iniciado", job_id, job["meeting_id"], job.get("kind"))
        status = execute(store, job, global_sem)
        if status is not None:
            log.info("job %s terminou: %s", job_id, status)
    except Exception as e:
        log.exception("job %s: falha fora do runner; o worker segue para o próximo", job_id)
        status = JobStatus.ERROR
        with suppress(Exception):
            back = store.jobs.give_back(job_id, f"falha fora do runner: {type(e).__name__}")
            row = store.jobs.get(job_id)
            status = JobStatus.PENDING if back else (JobStatus(str(row["status"])) if row else JobStatus.ERROR)
        return status
    else:
        return status
    finally:
        with suppress(Exception):
            store.core.release_audio()
        with suppress(Exception):
            store.close_thread()
        wake.set()


def _reap_done(llm_futures: set[Future[JobStatus | None]],
               index_future: Future[JobStatus | None] | None) -> tuple[Future[JobStatus | None] | None, int]:
    done_count = 0
    for fut in [f for f in llm_futures if f.done()]:
        llm_futures.discard(fut)
        if fut.result() is not None:
            done_count += 1
    if index_future is not None and index_future.done():
        if index_future.result() is not None:
            done_count += 1
        index_future = None
    return index_future, done_count


def _claim_light_slots(
    store: Store, *, pid: int, llm_slots: int, pool: ThreadPoolExecutor,
    llm_futures: set[Future[JobStatus | None]], index_future: Future[JobStatus | None] | None,
    snapshot_fn: Callable[[], str], execute_fn: Callable[[Store, JobRow, threading.BoundedSemaphore], JobStatus | None],
    global_sem: threading.BoundedSemaphore, wake: threading.Event,
) -> tuple[Future[JobStatus | None] | None, bool]:
    claimed = False
    while len(llm_futures) < llm_slots:
        job = store.jobs.claim(pid, snapshot_fn, kinds=(JobKind.LLM,), max_running=llm_slots, distinct_meeting=True)
        if job is None:
            break
        claimed = True
        llm_futures.add(pool.submit(_run_pooled_job, store, job, execute=execute_fn, global_sem=global_sem, wake=wake))
    if index_future is None:
        idx_job = store.jobs.claim(pid, None, kinds=(JobKind.INDEX,), max_running=1)
        if idx_job is not None:
            claimed = True
            index_future = pool.submit(_run_pooled_job, store, idx_job, execute=execute_fn, global_sem=global_sem, wake=wake)
    return index_future, claimed


def _sleep_wake(wake: threading.Event, seconds: float) -> None:
    wake.wait(timeout=max(0.0, seconds))
    wake.clear()


def serve_light_pool(
    store: Store, *, idle_exit_s: float, poll_s: float, snapshot_fn: Callable[[], str],
    execute_fn: Callable[[Store, JobRow, threading.BoundedSemaphore], JobStatus | None],
    idle_hook: Callable[[Store], bool], service_exited_fn: Callable[[Callable[[], bool] | None], bool],
    alive_check: Callable[[], bool] | None = None, max_llm_jobs: int | None = None,
) -> int:
    """Loop contínuo do worker leve: slots `LLM` por reunião distinta + 1 slot `INDEX` desacoplado."""
    max_parallel = max(1, int(store.get(SPECS["llm.max_parallel"])))
    llm_slots = max(1, int(max_llm_jobs)) if max_llm_jobs is not None else max(MIN_LLM_SLOTS, min(MAX_LLM_SLOTS, max_parallel))
    global_sem, wake = threading.BoundedSemaphore(max_parallel), threading.Event()
    llm_futures: set[Future[JobStatus | None]] = set()
    index_future: Future[JobStatus | None] | None = None
    idle_since: float | None = None
    processed, pid = 0, os.getpid()
    with ThreadPoolExecutor(max_workers=llm_slots + 1, thread_name_prefix="light-job") as pool:
        while True:
            index_future, done_now = _reap_done(llm_futures, index_future)
            processed += done_now
            was_busy, waiting = (bool(llm_futures) or index_future is not None), bool(store.jobs.delayed(LIGHT_JOB_KINDS))
            index_future, claimed = _claim_light_slots(
                store, pid=pid, llm_slots=llm_slots, pool=pool, llm_futures=llm_futures, index_future=index_future,
                snapshot_fn=snapshot_fn, execute_fn=execute_fn, global_sem=global_sem, wake=wake,
            )
            if claimed:
                idle_since = None
            if llm_futures or index_future is not None:
                _sleep_wake(wake, min(poll_s, ACTIVE_INDEX_POLL_S) if index_future is not None and not llm_futures else poll_s)
                continue
            if was_busy or claimed:
                continue
            if idle_hook(store):
                break
            if waiting:
                idle_since = None
                _sleep_wake(wake, poll_s)
                continue
            if service_exited_fn(alive_check):
                log.info("worker: serviço encerrado e fila vazia; encerrando (%d job(s) processado(s))", processed)
                break
            now = time.monotonic()
            idle_since = idle_since if idle_since is not None else now
            if now - idle_since >= idle_exit_s:
                log.info("worker ocioso há %.0f s: encerrando (%d job(s) processado(s))", now - idle_since, processed)
                break
            _sleep_wake(wake, poll_s)
    return 0


def default_light_slots(store: Store) -> int:
    max_parallel = max(1, int(store.get(SPECS["llm.max_parallel"])))
    return max(MIN_LLM_SLOTS, min(MAX_LLM_SLOTS, max_parallel))


__all__ = ["default_light_slots", "serve_light_pool"]
