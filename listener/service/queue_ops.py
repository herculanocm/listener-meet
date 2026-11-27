"""Operações da fila de processamento e índice da busca para o `ServiceRuntime` (Lote W1.4, sem Qt)."""
from __future__ import annotations

import time
from contextlib import suppress
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from ..config.defaults import SPECS
from ..log import get_logger
from ..model import HEAVY_JOB_KINDS, LIGHT_JOB_KINDS, AppState, MeetingStatus
from ..platform.common import process

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

log = get_logger("service.queue")

LEASE_S = 600.0
WORKER_COOLDOWN_S = 60.0


def write_lease(rt: ServiceRuntime) -> None:
    if not rt.live.has_live_child() and not rt.store.get(SPECS["pipeline.pause_on_record"]):
        return
    until = (datetime.now().astimezone() + timedelta(seconds=LEASE_S)).isoformat(timespec="milliseconds")
    with suppress(Exception):
        rt.store.set_setting("pipeline.paused_until", until)


def clear_lease(rt: ServiceRuntime) -> None:
    with suppress(Exception):
        if rt.store.get_setting("pipeline.paused_until"):
            rt.store.set_setting("pipeline.paused_until", "")


def enqueue_processing(rt: ServiceRuntime, meeting_id: int) -> int | None:
    m = rt.store.get_meeting(meeting_id)
    if m is None or m.get("status") not in (MeetingStatus.RECORDED, MeetingStatus.INTERRUPTED):
        return None
    if not rt.store.get(SPECS["pipeline.auto_start"]):
        return None
    jid = rt.store.jobs.enqueue(meeting_id)
    launch_worker(rt, light=False)
    return jid


def launch_worker(rt: ServiceRuntime, *, light: bool = False) -> bool:
    kinds = LIGHT_JOB_KINDS if light else HEAVY_JOB_KINDS
    active = rt.store.jobs.active(kinds=kinds, due_only=True)
    if not active or rt.store.get(SPECS["pipeline.paused_manual"]) or (not light and rt.state != AppState.IDLE):
        return False
    if rt.store.jobs.held_fresh(kinds=kinds):
        return False
    last = rt._worker_spawned[light]
    if last is not None and time.monotonic() - last < WORKER_COOLDOWN_S:
        return False
    try:
        rt.platform.spawn_detached(process.worker_command(light=light),
                                   process.worker_env(1 if light else rt.store.get(SPECS["pipeline.torch_threads"])))
    except Exception as e:
        log.warning("serviço: worker%s não lançado: %s", " leve" if light else "", e)
        return False
    rt._worker_spawned[light] = time.monotonic()
    return True


def enqueue_index(rt: ServiceRuntime, meeting_id: int, reason: str = "edit", *, now: bool = False) -> None:
    from ..rag.index import EDIT_DELAY_S, enqueue_index as enqueue_rag

    with suppress(Exception):
        enqueue_rag(rt.store, meeting_id, reason, delay_s=0.0 if now else EDIT_DELAY_S)
        launch_worker(rt, light=True)
