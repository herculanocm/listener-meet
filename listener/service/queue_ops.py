"""Operações da fila de processamento, índice e vigia do serviço local (Lote W1.4 / F6, sem Qt)."""
from __future__ import annotations

import threading
import time
from contextlib import suppress
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..config.defaults import SPECS
from ..log import get_logger
from ..model import HEAVY_JOB_KINDS, LIGHT_JOB_KINDS, AppState, JobKind, JobStatus, MeetingStatus
from ..platform.common import process

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

log = get_logger("service.queue")

LEASE_S = 600.0
WORKER_COOLDOWN_S = 60.0
WATCH_ACTIVE_S = 2.0
WATCH_IDLE_S = 8.0
PROGRESS_INTERVAL_S = 2.0  # F6.3 (1C.1, contrato 5): intervalo mínimo entre emissões de queue.progress
_TERMINAL_STATUSES = frozenset({str(JobStatus.DONE), str(JobStatus.ERROR), str(JobStatus.CANCELLED)})


def write_lease(rt: ServiceRuntime) -> None:
    """Sinaliza gravação em curso (renovada a cada 60 s): guia prioridade ociosa do worker pesado e pausa se habilitada."""
    until = (datetime.now().astimezone() + timedelta(seconds=LEASE_S)).isoformat(timespec="milliseconds")
    with suppress(Exception):
        rt.store.set_setting("pipeline.paused_until", until)


def clear_lease(rt: ServiceRuntime) -> None:
    with suppress(Exception):
        if rt.store.get_setting("pipeline.paused_until"):
            rt.store.set_setting("pipeline.paused_until", "")


def enqueue_processing(rt: ServiceRuntime, meeting_id: int, *, launch: bool = True) -> int | None:
    m = rt.store.get_meeting(meeting_id)
    if m is None or m.get("status") not in (MeetingStatus.RECORDED, MeetingStatus.INTERRUPTED):
        return None
    if not rt.store.get(SPECS["pipeline.auto_start"]):
        return None
    jid = rt.store.jobs.enqueue(meeting_id)
    if launch:
        launch_worker(rt, light=False)
    return jid


def enqueue_leftovers(rt: ServiceRuntime) -> int:
    """Enfileira reuniões gravadas/interrompidas sem nenhum job quando o processamento automático está ligado."""
    if not rt.store.get(SPECS["pipeline.auto_start"]):
        return 0
    count = 0
    for m in rt.store.meetings.list_by_status(MeetingStatus.RECORDED, MeetingStatus.INTERRUPTED):
        mid = int(m["id"])
        if not rt.store.jobs.for_meeting(mid):
            rt.store.jobs.enqueue(mid)
            count += 1
    if count:
        log.info("serviço: %d reunião(ões) pendente(s) entraram na fila", count)
    return count


def _worker_env_for(rt: ServiceRuntime, *, light: bool) -> dict[str, str]:
    from .recovery import service_lock_name

    env = process.worker_env(1 if light else rt.store.get(SPECS["pipeline.torch_threads"]))
    lock_name = service_lock_name(rt.store.base_dir)
    if rt.platform.instance_exists(lock_name):
        env[process.SERVICE_LOCK_ENV] = lock_name
    return env


def launch_worker(rt: ServiceRuntime, *, light: bool = False, force: bool = False) -> bool:
    kinds = LIGHT_JOB_KINDS if light else HEAVY_JOB_KINDS
    active = rt.store.jobs.active(kinds=kinds, due_only=True)
    pause_heavy = not light and rt.state != AppState.IDLE and bool(rt.store.get(SPECS["pipeline.pause_on_record"]))
    if not active or rt.store.get(SPECS["pipeline.paused_manual"]) or pause_heavy:
        return False
    if rt.store.jobs.held_fresh(kinds=kinds):
        return False
    last = rt._worker_spawned[light]
    if not force and last is not None and time.monotonic() - last < WORKER_COOLDOWN_S:
        return False
    try:
        pid = rt.platform.spawn_detached(
            process.worker_command(light=light, db_dir=rt.store.base_dir),
            _worker_env_for(rt, light=light),
        )
    except Exception as e:
        log.warning("serviço: worker%s não lançado: %s", " leve" if light else "", e)
        return False
    rt._worker_spawned[light] = time.monotonic()
    log.info("serviço: worker%s lançado (pid %s) para %d job(s) ativo(s)", " leve" if light else "", pid, len(active))
    return True


def kick_workers(rt: ServiceRuntime, *, force: bool = False) -> dict[str, bool]:
    """Tenta lançar os workers pesado e leve para os jobs ativos já devidos."""
    return {
        "heavy": launch_worker(rt, light=False, force=force),
        "light": launch_worker(rt, light=True, force=force),
    }


def enqueue_index(rt: ServiceRuntime, meeting_id: int, reason: str = "edit", *, now: bool = False) -> None:
    from ..rag.index import EDIT_DELAY_S, enqueue_index as enqueue_rag

    with suppress(Exception):
        enqueue_rag(rt.store, meeting_id, reason, delay_s=0.0 if now else EDIT_DELAY_S)
        launch_worker(rt, light=True)


def _done_toast_text(kind: str) -> str:
    if kind in (str(JobKind.MEETING), str(JobKind.REPROCESS)):
        return "Processamento concluído: vozes e transcrição prontas."
    if kind == str(JobKind.LLM):
        return "Tarefa de IA concluída."
    if kind == str(JobKind.EMBED_RANGE):
        return "Perfil de voz atualizado."
    return "Tarefa da fila concluída."


class QueueWatcher:
    """Vigia leve da fila no serviço local: recupera sobras, relança workers e publica eventos SSE."""

    def __init__(self, rt: ServiceRuntime) -> None:
        self._rt = rt
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._seen_terminal: set[tuple[int, str]] = set()
        self._last_stamp: tuple[int, int] | None = None
        self._last_sig: tuple[tuple[int, str, str], ...] = ()
        self._last_progress: dict[int, float] = {}
        self._last_progress_at: float | None = None
        self._has_active = False

    def _seed_snapshot(self) -> None:
        jobs = self._rt.store.jobs.list_jobs(limit=50)
        for j in jobs:
            st = str(j.get("status") or "")
            if st in _TERMINAL_STATUSES:
                self._seen_terminal.add((int(j["id"]), st))
        active = self._rt.store.jobs.active()
        self._last_sig = self._active_signature(active)
        self._last_progress = {int(j["id"]): self._rounded_progress(j) for j in active}
        self._last_progress_at = None
        self._has_active = bool(active)
        self._last_stamp = self._rt.store.core.main_stamp()

    @staticmethod
    def _active_signature(active: list[Any]) -> tuple[tuple[int, str, str], ...]:
        """Assinatura para `queue.changed`: apenas (id, status, step), sem progresso (F6.3, 1C.1)."""
        return tuple(
            (int(j["id"]), str(j.get("status") or ""), str(j.get("step") or ""))
            for j in active
        )

    @staticmethod
    def _rounded_progress(job: Any) -> float:
        return round(float(job.get("progress") or 0.0), 3)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        with suppress(Exception):
            enqueue_leftovers(self._rt)
            self._seed_snapshot()
            kick_workers(self._rt, force=True)
        self._thread = threading.Thread(target=self._loop, name="service-queue-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None and t.is_alive():
            t.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop.wait(WATCH_ACTIVE_S if self._has_active else WATCH_IDLE_S):
            try:
                self.tick()
            except Exception as e:
                log.warning("serviço: vigia da fila falhou (%s)", type(e).__name__)

    def tick(self) -> None:
        stamp = self._rt.store.core.main_stamp()
        stamp_changed = stamp != self._last_stamp
        if not stamp_changed and not self._has_active:
            return
        self._last_stamp = stamp
        active = self._rt.store.jobs.active()
        sig = self._active_signature(active)
        jobs = self._rt.store.jobs.list_jobs(limit=50)
        new_terminal = [
            j for j in jobs
            if str(j.get("status") or "") in _TERMINAL_STATUSES and (int(j["id"]), str(j["status"])) not in self._seen_terminal
        ]
        if sig != self._last_sig or new_terminal:
            self._last_sig = sig
            shown_active = [j for j in active if str(j.get("kind") or "") != str(JobKind.INDEX)]
            self._rt.bus.publish("queue.changed", {"active_count": len(shown_active)})
        self._maybe_emit_progress(active)
        for j in sorted(new_terminal, key=lambda r: int(r["id"])):
            self._emit_terminal(j)
        self._has_active = bool(active)
        if active:
            kick_workers(self._rt)

    def _maybe_emit_progress(self, active: list[Any]) -> None:
        """Publica `queue.progress` no máximo a cada 2 s enquanto há job ativo com alteração de progresso (F6.3, 1C.1)."""
        current = {int(j["id"]): self._rounded_progress(j) for j in active}
        for stale_id in list(self._last_progress):
            if stale_id not in current:
                del self._last_progress[stale_id]
        if not active:
            return
        changed = False
        for jid, prog in current.items():
            prev = self._last_progress.get(jid)
            if prev is None:
                if prog == 0.0:
                    # Job recém-enfileirado em 0.0: já gera `queue.changed` e não consome a janela de 2 s.
                    self._last_progress[jid] = 0.0
                else:
                    changed = True
            elif prog != prev:
                changed = True
        if not changed:
            return
        now = time.monotonic()
        if self._last_progress_at is not None and (now - self._last_progress_at) < PROGRESS_INTERVAL_S:
            return
        self._rt.bus.publish("queue.progress", {
            "jobs": [
                {
                    "id": int(j["id"]),
                    "meeting_id": int(j["meeting_id"]),
                    "step": str(j.get("step") or ""),
                    "progress": current[int(j["id"])],
                }
                for j in active
            ],
        })
        self._last_progress = current
        self._last_progress_at = now

    def _emit_terminal(self, job: Any) -> None:
        jid = int(job["id"])
        mid = int(job["meeting_id"])
        kind = str(job.get("kind") or "")
        st = str(job.get("status") or "")
        self._seen_terminal.add((jid, st))
        if st == str(JobStatus.DONE):
            self._rt.bus.publish("meetings.changed", {"meeting_id": mid, "job_id": jid, "kind": kind})
            if kind != str(JobKind.INDEX):
                self._rt.bus.publish("toast", {"kind": "ready", "text": _done_toast_text(kind)})
        elif st == str(JobStatus.ERROR):
            self._rt.bus.publish("meetings.changed", {"meeting_id": mid, "job_id": jid, "kind": kind, "error": True})
            self._rt.bus.publish("toast", {"kind": "error", "text": "Erro no processamento da fila; veja Atividade & Custos."})
