"""Testes da fila, lançamento de workers com `--db`, vigia SSE e ponta a ponta real no serviço local (F6)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from listener.model import AppState, JobKind, JobStatus, MeetingStatus
from listener.platform.common import process
from listener.service import EventBus, ServiceRuntime, ServiceServer, queue_ops, recovery
from listener.store import Store
from tests.fake_platform import FakePlatform


def _subscribe(bus: EventBus) -> tuple[list[tuple[str, dict[str, Any]]], Any]:
    q = bus.subscribe()
    events: list[tuple[str, dict[str, Any]]] = []

    def _drain() -> list[tuple[str, dict[str, Any]]]:
        while not q.empty():
            ev = q.get_nowait()
            if ev is not None:
                events.append((ev.event, dict(ev.data)))
        return events

    return events, (q, _drain)


def test_worker_command_accepts_optional_db_dir(tmp_path: Path) -> None:
    assert process.worker_command() == [sys.executable, "-m", "listener", "--worker"]
    assert process.worker_command(light=True) == [sys.executable, "-m", "listener", "--worker", "--light"]
    assert process.worker_command(light=False, db_dir=tmp_path) == [
        sys.executable, "-m", "listener", "--worker", "--db", str(tmp_path),
    ]
    assert process.worker_command(light=True, db_dir=tmp_path) == [
        sys.executable, "-m", "listener", "--worker", "--light", "--db", str(tmp_path),
    ]


def test_stop_recording_transitions_to_idle_and_spawns_worker_with_db(store: Store, tmp_path: Path) -> None:
    store.upsert_me("Ana")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    try:
        started = rt.start_recording({"source_kind": "system"})
        assert rt.state == AppState.RECORDING
        summary = rt.stop_recording()
        assert rt.state == AppState.IDLE
        assert summary["job_id"] is not None
        assert any("--worker" in argv and "--db" in argv and str(store.base_dir) in argv for argv, _env in plat.spawned)
        job = store.jobs.get(int(summary["job_id"]))
        assert job is not None and int(job["meeting_id"]) == int(started["meeting_id"])
    finally:
        rt.shutdown()


def test_cancel_recording_relaunches_pending_heavy_worker(store: Store, tmp_path: Path) -> None:
    store.upsert_me("Ana")
    old_mid = store.create_meeting("Anterior", "teams", None, None)
    store.finish_meeting(old_mid, 2000, MeetingStatus.RECORDED)
    store.jobs.enqueue(old_mid)
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    try:
        rt.start_recording({"source_kind": "system"})
        plat.spawned.clear()
        rt.cancel_recording()
        assert rt.state == AppState.IDLE
        assert len(plat.spawned) == 1
        argv, _env = plat.spawned[0]
        assert "--worker" in argv and "--light" not in argv and str(store.base_dir) in argv
    finally:
        rt.shutdown()


def test_default_pause_on_record_is_false_and_launches_heavy_worker_during_recording(store: Store, tmp_path: Path) -> None:
    """Por padrão (`pipeline.pause_on_record = False`), gravar uma nova reunião escreve a lease (para prioridade IDLE)
    mas permite lançar o worker pesado para processar gravações anteriores em paralelo."""
    store.upsert_me("Ana")
    old_mid = store.create_meeting("Anterior", "teams", None, None)
    store.finish_meeting(old_mid, 2000, MeetingStatus.RECORDED)
    store.jobs.enqueue(old_mid)
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    try:
        rt.start_recording({"source_kind": "system"})
        assert rt.state == AppState.RECORDING
        assert store.get_setting("pipeline.paused_until") != ""
        assert rt.launch_worker(light=False) is True
        assert len(plat.spawned) == 1
        argv, _env = plat.spawned[0]
        assert "--worker" in argv and "--light" not in argv
    finally:
        rt.shutdown()


def test_pause_on_record_true_blocks_heavy_worker_and_toggling_off_launches_immediately(store: Store, tmp_path: Path) -> None:
    """Com `pipeline.pause_on_record = True`, o worker pesado fica retido durante gravação; desligar a opção em
    Configurações durante a gravação aplica na hora e lança o worker pendente."""
    from listener.service import settings_api

    store.upsert_me("Ana")
    store.set_setting("pipeline.pause_on_record", True)
    old_mid = store.create_meeting("Anterior", "teams", None, None)
    store.finish_meeting(old_mid, 2000, MeetingStatus.RECORDED)
    store.jobs.enqueue(old_mid)
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    try:
        rt.start_recording({"source_kind": "system"})
        assert rt.launch_worker(light=False) is False
        assert plat.spawned == []

        settings_api.update_settings(rt, {"settings": {"pipeline.pause_on_record": "False"}})
        assert len(plat.spawned) == 1
        argv, _env = plat.spawned[0]
        assert "--worker" in argv and "--light" not in argv
    finally:
        rt.shutdown()


def test_start_background_enqueues_leftovers_and_kicks_worker(store: Store, tmp_path: Path) -> None:
    store.upsert_me("Ana")
    mid = store.create_meeting("Sobra", "teams", None, None)
    store.finish_meeting(mid, 3000, MeetingStatus.RECORDED)
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    rt.start_background()
    try:
        jobs = store.jobs.for_meeting(mid)
        assert len(jobs) == 1 and jobs[0]["status"] == JobStatus.PENDING
        assert any("--worker" in argv and str(store.base_dir) in argv for argv, _env in plat.spawned)
    finally:
        rt.shutdown()


def test_queue_kick_endpoint_bypasses_cooldown(store: Store, tmp_path: Path) -> None:
    store.upsert_me("Ana")
    mid = store.create_meeting("Sem worker", "teams", None, None)
    store.finish_meeting(mid, 1000, MeetingStatus.RECORDED)
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    rt._worker_spawned[False] = time.monotonic()
    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    (ui_dir / "index.html").write_text("ok", encoding="utf-8")
    auth_val = "unit-session-key"
    server = ServiceServer(rt, port=0, token=auth_val, ui_dir=ui_dir)
    th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    try:
        req = urllib.request.Request(  # noqa: S310
            f"{server.base_url}/api/queue/kick", data=b"{}", method="POST",
            headers={"Authorization": f"Bearer {auth_val}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["launched"]["heavy"] is True
        assert payload["active_count"] == 1
        assert len(plat.spawned) == 1
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        th.join(timeout=2.0)


def test_queue_watcher_publishes_terminal_events(store: Store, tmp_path: Path) -> None:
    store.upsert_me("Ana")
    m1 = store.create_meeting("R1", "teams", None, None)
    store.finish_meeting(m1, 1000, MeetingStatus.RECORDED)
    jid1 = store.jobs.enqueue(m1)
    m2 = store.create_meeting("R2", "teams", None, None)
    store.finish_meeting(m2, 1000, MeetingStatus.RECORDED)
    jid2 = store.jobs.enqueue(m2)

    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    watcher = queue_ops.QueueWatcher(rt)
    watcher._seed_snapshot()
    events, (q, drain) = _subscribe(rt.bus)
    try:
        store.jobs.finish(jid1, JobStatus.DONE)
        store.jobs.finish(jid2, JobStatus.ERROR, error="falha simulada")
        watcher.tick()
        drain()
        names = [e for e, _ in events]
        assert "queue.changed" in names
        assert names.count("meetings.changed") == 2
        toasts = [d for e, d in events if e == "toast"]
        assert [t["kind"] for t in toasts] == ["ready", "error"]
        assert "R1" not in toasts[0]["text"] and "falha simulada" not in toasts[1]["text"]

        events.clear()
        watcher.tick()
        drain()
        assert events == []
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


class _SubprocPlatform(FakePlatform):
    def __init__(self, base: Path, spawned_procs: list[subprocess.Popen[bytes]]) -> None:
        super().__init__(base)
        self._spawned_procs = spawned_procs

    def spawn_detached(self, argv: list[str], env: Any = None) -> int:
        merged = {
            **os.environ,
            **dict(env or {}),
            "LISTENER_PIPELINE": "fake",
            "LISTENER_LLM": "fake",
        }
        cmd = [*argv, "--idle-exit", "2"] if "--worker" in argv else list(argv)
        p = subprocess.Popen(cmd, env=merged, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603
        self._spawned_procs.append(p)
        return int(p.pid)


def test_end_to_end_real_worker_subprocess_processes_voices(tmp_path: Path) -> None:
    db_dir = tmp_path / "db"
    spawned_procs: list[subprocess.Popen[bytes]] = []
    with Store(db_dir) as store:
        store.upsert_me("Ana")
        plat = _SubprocPlatform(tmp_path / "plat", spawned_procs)
        rt = ServiceRuntime(store, plat)
        watcher = queue_ops.QueueWatcher(rt)
        watcher._seed_snapshot()
        events, (q, drain) = _subscribe(rt.bus)
        try:
            started = rt.start_recording({"title": "E2E Fila", "source_kind": "system"})
            mid = int(started["meeting_id"])
            time.sleep(0.35)
            summary = rt.stop_recording()
            jid = int(summary["job_id"])
            assert spawned_procs, "worker subprocesso devia ter nascido após stop_recording"

            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                watcher.tick()
                with Store.open_readonly(db_dir) as ro:
                    row = ro.jobs.get(jid)
                    if row is not None and row["status"] == JobStatus.DONE:
                        clusters = ro.segments.list_clusters(mid)
                        meeting = ro.get_meeting(mid)
                        assert meeting is not None and meeting["status"] == MeetingStatus.PROCESSED
                        assert len(clusters) >= 1
                        break
                time.sleep(0.1)
            else:
                raise AssertionError(f"worker não concluiu job {jid} em 30 s")

            # F6.4 (E): fecha corrida se o worker concluiu entre o último tick() e o open_readonly acima
            watcher.tick()
            drain()
            assert any(e == "meetings.changed" and d.get("meeting_id") == mid for e, d in events)
            assert any(e == "toast" and d.get("kind") == "ready" for e, d in events)
            assert JobKind.MEETING == "meeting"
        finally:
            rt.bus.unsubscribe(q)
            rt.shutdown()
            for p in spawned_procs:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait(timeout=5)


def test_launch_worker_passes_service_lock_env_only_when_service_lock_exists(store: Store, tmp_path: Path) -> None:
    store.upsert_me("Ana")
    mid = store.create_meeting("Com ou sem trava", "teams", None, None)
    store.finish_meeting(mid, 1000, MeetingStatus.RECORDED)
    store.jobs.enqueue(mid)
    lock_name = recovery.service_lock_name(store.base_dir)
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    try:
        assert rt.launch_worker(light=False, force=True) is True
        assert process.SERVICE_LOCK_ENV not in plat.spawned[-1][1]

        plat.existing_instances.add(lock_name)
        assert rt.launch_worker(light=False, force=True) is True
        assert plat.spawned[-1][1].get(process.SERVICE_LOCK_ENV) == lock_name
    finally:
        rt.shutdown()
