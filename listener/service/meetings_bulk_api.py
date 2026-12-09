"""Exclusão segura unitária e ações em massa na tela Reuniões (F6.15, D-168, CP3, CP5, CP9)."""
from __future__ import annotations

import threading
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from ..log import get_logger
from ..model import AppState
from ..pipeline import delete as delete_mod
from ..pipeline.reprocess import RECORDING, request_reprocess
from ..store.screen_chapters import meeting_lock
from .lifecycle import JsonReply
from .series_api import parse_optional_series_id

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

log = get_logger("service.meetings_bulk")

MAX_BULK_MEETINGS = 200
VALID_BULK_ACTIONS = frozenset({"delete", "set_series", "reprocess", "delete_screen"})
SCREEN_RECORDING_TEXT = "A reunião está sendo gravada: pare a gravação antes de apagar a tela."
REPROCESS_RECORDING_TEXT = "A reunião ainda está sendo gravada: reprocesse depois de parar."


class _SpaceReclaimWorker:
    """Executa `free_pending` em thread daemon única, sem sobreposição, encerrável em `shutdown`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._rerun = False
        self._closed = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def schedule(self, rt: ServiceRuntime) -> None:
        with self._lock:
            if self._closed:
                return
            self._stop.clear()
            if self._running:
                self._rerun = True
                return
            self._running = True
            self._thread = threading.Thread(
                target=self._run, args=(rt,), name="service-space-reclaim", daemon=True,
            )
            self._thread.start()

    def _run(self, rt: ServiceRuntime) -> None:
        try:
            while not self._stop.is_set():
                try:
                    delete_mod.free_pending(
                        rt.store,
                        recording=lambda: rt.state != AppState.IDLE,
                        should_stop=self._stop.is_set,
                    )
                except Exception as exc:
                    log.warning("serviço: falha ao liberar espaço em segundo plano (%s)", type(exc).__name__)
                with self._lock:
                    if not self._rerun or self._stop.is_set():
                        self._rerun = False
                        self._running = False
                        return
                    self._rerun = False
        finally:
            with self._lock:
                self._running = False
                self._rerun = False
            rt.store.close_thread()

    def stop(self, timeout_s: float = 2.0, *, permanent: bool = False) -> None:
        with self._lock:
            if permanent:
                self._closed = True
            self._rerun = False
            self._stop.set()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout_s)


_RECLAIMERS_LOCK = threading.Lock()
_RECLAIMERS: WeakKeyDictionary[ServiceRuntime, _SpaceReclaimWorker] = WeakKeyDictionary()


def _reclaimer_for(rt: ServiceRuntime) -> _SpaceReclaimWorker:
    with _RECLAIMERS_LOCK:
        worker = _RECLAIMERS.get(rt)
        if worker is None:
            worker = _SpaceReclaimWorker()
            _RECLAIMERS[rt] = worker
        return worker


def schedule_space_reclaim(rt: ServiceRuntime) -> None:
    """Agenda `free_pending` em segundo plano sem travar a resposta HTTP."""
    _reclaimer_for(rt).schedule(rt)


def stop_space_reclaim(rt: ServiceRuntime, timeout_s: float = 2.0, *, permanent: bool = False) -> None:
    """Interrompe e aguarda o worker de liberação de espaço ao desligar o serviço."""
    with _RECLAIMERS_LOCK:
        worker = _RECLAIMERS.get(rt)
    if worker is not None:
        worker.stop(timeout_s=timeout_s, permanent=permanent)


def is_active_session_meeting(rt: ServiceRuntime, meeting_id: int) -> bool:
    """Verdadeiro enquanto a reunião for a sessão ativa do serviço (`RECORDING`, `PAUSED` ou `SAVING`)."""
    with rt._lock:
        sess = rt._session
        return sess is not None and sess.meeting_id == meeting_id


def delete_one_meeting(
    rt: ServiceRuntime,
    meeting_id: int,
    *,
    wait_s: float = delete_mod.WAIT_RUNNING_S,
    should_stop: delete_mod.Check | None = None,
) -> delete_mod.DeleteOutcome:
    """Recusa sessão ativa/gravando, cancela jobs ativos, espera até `wait_s` e exclui sob `meeting_lock`."""
    if rt.store.get_meeting(meeting_id) is None:
        return delete_mod.DeleteOutcome(meeting_id, False, delete_mod.GONE_TEXT)
    if is_active_session_meeting(rt, meeting_id) or delete_mod.refusal(rt.store, meeting_id) is not None:
        log.info("serviço: reunião %s não pode ser excluída (gravando)", meeting_id)
        return delete_mod.DeleteOutcome(meeting_id, False, delete_mod.RECORDING_TEXT)
    stop_fn = should_stop or (lambda: False)
    cancelled, running = delete_mod.cancel_jobs(rt.store, meeting_id)
    if running:
        _left, more = delete_mod.wait_jobs(rt.store, meeting_id, wait_s, should_stop=stop_fn)
        cancelled += more
    if stop_fn():
        return delete_mod.DeleteOutcome(meeting_id, False, delete_mod.STOPPED_TEXT, cancelled)
    with meeting_lock(rt.store, meeting_id):
        if rt.store.get_meeting(meeting_id) is None:
            return delete_mod.DeleteOutcome(meeting_id, False, delete_mod.GONE_TEXT, cancelled)
        if is_active_session_meeting(rt, meeting_id) or delete_mod.refusal(rt.store, meeting_id) is not None:
            log.info("serviço: reunião %s não pode ser excluída (gravando)", meeting_id)
            return delete_mod.DeleteOutcome(meeting_id, False, delete_mod.RECORDING_TEXT, cancelled)
        rt.store.delete_meeting(meeting_id)
    log.info("serviço: reunião %s excluída (%d job(s) cancelado(s))", meeting_id, cancelled)
    return delete_mod.DeleteOutcome(meeting_id, True, "", cancelled)


def delete_single_meeting(rt: ServiceRuntime, meeting_id: int) -> Any:
    """Handler de `DELETE /api/meetings/{id}` alinhado a `pipeline/delete.py` (404/409/200)."""
    outcome = delete_one_meeting(rt, meeting_id)
    if not outcome.deleted:
        if outcome.message == delete_mod.GONE_TEXT:
            raise KeyError(f"reunião {meeting_id} não encontrada")
        return JsonReply(HTTPStatus.CONFLICT, {"error": outcome.message})
    schedule_space_reclaim(rt)
    rt.bus.publish("meetings.changed", {"deleted_id": meeting_id})
    if outcome.cancelled > 0:
        rt.bus.publish("queue.changed", {"deleted_id": meeting_id})
    return {"deleted": True, "id": meeting_id, "cancelled_jobs": outcome.cancelled}


def _delete_screen_item(rt: ServiceRuntime, meeting_id: int) -> tuple[bool, str, int, int]:
    row = rt.store.get_meeting(meeting_id)
    if row is None:
        return False, delete_mod.GONE_TEXT, 0, 0
    if is_active_session_meeting(rt, meeting_id) or str(row.get("status") or "") in RECORDING:
        return False, SCREEN_RECORDING_TEXT, 0, 0
    with meeting_lock(rt.store, meeting_id):
        if rt.store.get_meeting(meeting_id) is None:
            return False, delete_mod.GONE_TEXT, 0, 0
        res = rt.store.screen.delete_for_meeting(meeting_id)
        rt.store.screen_chapters.delete_for_meeting(meeting_id)
    return True, "", res.chunks, res.data_bytes


def delete_single_screen(rt: ServiceRuntime, meeting_id: int) -> Any:
    """Handler de `DELETE /api/meetings/{id}/screen` com guarda de gravação e espaço em segundo plano."""
    ok, msg, chunks, size = _delete_screen_item(rt, meeting_id)
    if not ok:
        if msg == delete_mod.GONE_TEXT:
            raise KeyError(f"reunião {meeting_id} não encontrada")
        return JsonReply(HTTPStatus.CONFLICT, {"error": msg})
    if chunks > 0:
        schedule_space_reclaim(rt)
    rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return {"deleted": True, "chunks": chunks, "bytes": size}


def _parse_meeting_ids(raw: Any) -> list[int]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("informe ao menos uma reunião em meeting_ids")
    seen: set[int] = set()
    ids: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise ValueError("meeting_ids deve conter apenas inteiros positivos")
        if item not in seen:
            seen.add(item)
            ids.append(item)
    if len(ids) > MAX_BULK_MEETINGS:
        raise ValueError(f"limite máximo de {MAX_BULK_MEETINGS} reuniões por operação em massa")
    return ids


def _bulk_delete(rt: ServiceRuntime, ids: list[int]) -> tuple[list[dict[str, Any]], list[int], int]:
    results: list[dict[str, Any]] = []
    deleted_ids: list[int] = []
    total_cancelled = 0
    for mid in ids:
        try:
            out = delete_one_meeting(rt, mid)
        except Exception as exc:
            log.exception("serviço: falha ao excluir reunião %s", mid)
            results.append({"meeting_id": mid, "ok": False, "message": f"Falha ao excluir ({type(exc).__name__})."})
            continue
        total_cancelled += out.cancelled
        if out.deleted:
            deleted_ids.append(mid)
            results.append({"meeting_id": mid, "ok": True, "cancelled_jobs": out.cancelled})
        else:
            results.append({"meeting_id": mid, "ok": False, "message": out.message})
    if deleted_ids:
        schedule_space_reclaim(rt)
        rt.bus.publish("meetings.changed", {"deleted_ids": deleted_ids})
        if total_cancelled > 0:
            rt.bus.publish("queue.changed", {"deleted_ids": deleted_ids})
    return results, deleted_ids, len(ids) - len(deleted_ids)


def _bulk_set_series(rt: ServiceRuntime, ids: list[int], body: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    if "series_id" not in body:
        raise ValueError("informe series_id para mover ou remover da série")
    sid = parse_optional_series_id(body.get("series_id"))
    if sid is not None and rt.store.series.get(sid) is None:
        raise ValueError(f"série {sid} não encontrada")
    results: list[dict[str, Any]] = []
    changed_ids: list[int] = []
    for mid in ids:
        if rt.store.get_meeting(mid) is None:
            results.append({"meeting_id": mid, "ok": False, "message": delete_mod.GONE_TEXT})
            continue
        try:
            changed = rt.store.meetings.set_series(mid, sid)
        except Exception as exc:
            log.exception("serviço: falha ao vincular reunião %s à série %s", mid, sid)
            results.append({"meeting_id": mid, "ok": False, "message": f"Falha ao atualizar série ({type(exc).__name__})."})
            continue
        if changed:
            changed_ids.append(mid)
        results.append({"meeting_id": mid, "ok": True, "changed": changed, "series_id": sid})
    if changed_ids:
        rt.bus.publish("series.changed", {"series_id": sid, "meeting_ids": changed_ids})
        rt.bus.publish("meetings.changed", {"meeting_ids": changed_ids, "series_id": sid})
    failed = sum(1 for r in results if not r["ok"])
    return results, failed


def _bulk_reprocess(rt: ServiceRuntime, ids: list[int]) -> tuple[list[dict[str, Any]], int]:
    results: list[dict[str, Any]] = []
    enqueued_ids: list[int] = []
    for mid in ids:
        if is_active_session_meeting(rt, mid):
            results.append({"meeting_id": mid, "ok": False, "message": REPROCESS_RECORDING_TEXT})
            continue
        try:
            res = request_reprocess(rt.store, mid)
        except Exception as exc:
            log.exception("serviço: falha ao enfileirar reprocessamento da reunião %s", mid)
            results.append({"meeting_id": mid, "ok": False, "message": f"Falha ao reprocessar ({type(exc).__name__})."})
            continue
        if res.job_id is not None:
            enqueued_ids.append(mid)
            results.append({"meeting_id": mid, "ok": True, "job_id": res.job_id, "message": res.message})
        else:
            results.append({"meeting_id": mid, "ok": False, "message": res.message})
    if enqueued_ids:
        rt.launch_worker(light=False, force=True)
        rt.bus.publish("queue.changed", {"meeting_ids": enqueued_ids})
        rt.bus.publish("meetings.changed", {"meeting_ids": enqueued_ids})
    failed = sum(1 for r in results if not r["ok"])
    return results, failed


def _bulk_delete_screen(rt: ServiceRuntime, ids: list[int]) -> tuple[list[dict[str, Any]], int]:
    results: list[dict[str, Any]] = []
    changed_ids: list[int] = []
    reclaim = False
    for mid in ids:
        try:
            ok, msg, chunks, size = _delete_screen_item(rt, mid)
        except Exception as exc:
            log.exception("serviço: falha ao apagar tela da reunião %s", mid)
            results.append({"meeting_id": mid, "ok": False, "message": f"Falha ao apagar tela ({type(exc).__name__})."})
            continue
        if not ok:
            results.append({"meeting_id": mid, "ok": False, "message": msg})
            continue
        if chunks > 0:
            reclaim = True
            changed_ids.append(mid)
        results.append({"meeting_id": mid, "ok": True, "chunks": chunks, "bytes": size, "skipped": chunks == 0})
    if reclaim:
        schedule_space_reclaim(rt)
    if changed_ids:
        rt.bus.publish("meetings.changed", {"meeting_ids": changed_ids})
    failed = sum(1 for r in results if not r["ok"])
    return results, failed


def bulk_meetings_action(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """Despacha `POST /api/meetings/bulk` processando item a item sem abortar o lote."""
    action = str(body.get("action") or "").strip()
    if action not in VALID_BULK_ACTIONS:
        raise ValueError("ação em massa inválida")
    ids = _parse_meeting_ids(body.get("meeting_ids"))
    if action == "delete":
        results, _deleted, failed = _bulk_delete(rt, ids)
    elif action == "set_series":
        results, failed = _bulk_set_series(rt, ids, body)
    elif action == "reprocess":
        results, failed = _bulk_reprocess(rt, ids)
    else:
        results, failed = _bulk_delete_screen(rt, ids)
    succeeded = len(ids) - failed
    log.info("serviço: ação em massa %s (%d/%d ok, %d falha(s))", action, succeeded, len(ids), failed)
    return {
        "action": action,
        "total": len(ids),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


__all__ = [
    "MAX_BULK_MEETINGS",
    "VALID_BULK_ACTIONS",
    "bulk_meetings_action",
    "delete_one_meeting",
    "delete_single_meeting",
    "delete_single_screen",
    "is_active_session_meeting",
    "schedule_space_reclaim",
    "stop_space_reclaim",
]
