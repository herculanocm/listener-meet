"""F6.5 Etapa 1 (A, A2, A3; D-141): trava por pasta de banco, consulta do app antigo, recuperação na partida e U-217."""
from __future__ import annotations

import ast
import ctypes
import logging
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.config import bootstrap
from listener.model import JobKind, MeetingStatus
from listener.platform.win32 import taskbar
from listener.service import recovery
from listener.service import server as server_mod
from listener.service.events import EventBus
from listener.service.runtime import ServiceRuntime
from listener.store import Store
from tests.fake_platform import FakePlatform


def _make_runtime(tmp_path: Path, *, auto_start: bool = True, db_name: str = "db") -> tuple[ServiceRuntime, FakePlatform, Path]:
    db_dir = tmp_path / db_name
    plat = FakePlatform(tmp_path / "plat")
    store = Store(db_dir)
    store.set_setting("pipeline.auto_start", auto_start)
    return ServiceRuntime(store, plat), plat, db_dir


def _seed_active_meeting(store: Store, *, status: MeetingStatus = MeetingStatus.RECORDING, with_chunk: bool = True) -> int:
    mid = store.create_meeting("Reunião teste", "system", None, None)
    if with_chunk:
        pcm = (np.sin(np.linspace(0, 20, 16000)).astype(np.float32) * 0.2)
        store.insert_chunk(mid, "L", 0, 0, 16000, 16000, 0, encode_flac(pcm, 16000))
    if status != MeetingStatus.RECORDING:
        store.core.execute("UPDATE meetings SET status = ? WHERE id = ?", (status, mid))
    return mid


class _CaptureStdout:
    def __init__(self, on_write: Any) -> None:
        self._on_write = on_write
    def write(self, text: str) -> int:
        self._on_write(text)
        return len(text)
    def flush(self) -> None:
        return None


def _make_service_fakes(events: list[str]) -> tuple[type, type, type, type]:
    class _FakeStore:
        def __init__(self, path: Path) -> None:
            events.append("store")
            self.base_dir = path
        def get_setting(self, _k: str) -> str:
            return ""
        def default_log_path(self) -> Path:
            return self.base_dir / "logs" / "listener.log"
        def close_thread(self) -> None:
            return None

    class _FakeServer:
        base_url, token = "http://127.0.0.1:1", "tok"
        lifecycle = type("L", (), {"request_shutdown": lambda self: None})()
        def __init__(self, *_a: Any, **_k: Any) -> None:
            events.append("server_init")
        def serve_forever(self, **_k: Any) -> None:
            events.append("serve_forever")
        def server_close(self) -> None:
            events.append("server_close")

    class _FakeThread:
        def __init__(self, target: Any = None, name: str = "", **_k: Any) -> None:
            del target
            self._name = name
        def start(self) -> None:
            if self._name == "service-bg-start":
                events.append("bg_start")
        def join(self, timeout: float = 0.0) -> None:
            del timeout

    class _FakeRt:
        def __init__(self, store: Any, platform: Any) -> None:
            self.store, self.platform = store, platform
        def shutdown(self) -> None:
            events.append("shutdown")

    return _FakeStore, _FakeRt, _FakeServer, _FakeThread


def _install_run_service_fakes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, events: list[str],
) -> FakePlatform:
    plat = FakePlatform(tmp_path / "plat")

    def _claim(name: str) -> bool:
        events.append("claim")
        plat.claims.append(name)
        return plat.instance_free

    def _on_stdout(text: str) -> None:
        if text.strip().startswith("{"):
            events.append("handshake")

    def _fake_recover(*_a: Any, **_k: Any) -> recovery.RecoveryReport:
        events.append("recover")
        return recovery.RecoveryReport(0, 0, 0, None, 0.0)

    store_cls, rt_cls, srv_cls, thr_cls = _make_service_fakes(events)
    monkeypatch.setattr(plat, "claim_instance", _claim)
    monkeypatch.setattr(server_mod, "_resolve_platform", lambda: plat)
    monkeypatch.setattr(server_mod, "attach_file", lambda *_a, **_k: events.append("attach_file"))
    monkeypatch.setattr(server_mod, "detach_file", lambda: events.append("detach_file"))
    for name, obj in (("Store", store_cls), ("ServiceRuntime", rt_cls), ("ServiceServer", srv_cls)):
        monkeypatch.setattr(server_mod, name, obj)
    monkeypatch.setattr(server_mod.threading, "Thread", thr_cls)
    monkeypatch.setattr(server_mod.sys, "stdout", _CaptureStdout(_on_stdout))
    monkeypatch.setattr(recovery, "recover_startup", _fake_recover)
    return plat


def test_service_lock_name_normalizes_case_dotdot_and_win32_83(tmp_path: Path) -> None:
    """B1: duas grafias da mesma pasta (maiúsculas, `a/../a` e 8.3 no Windows) dão exatamente o mesmo nome de trava."""
    folder = tmp_path / "Pasta Muito Longa F65"
    folder.mkdir()
    variants = [folder, Path(str(folder).upper()), folder / ".." / folder.name]
    if sys.platform == "win32":
        buf = ctypes.create_unicode_buffer(512)
        if ctypes.windll.kernel32.GetShortPathNameW(str(folder), buf, 512):
            variants.append(Path(buf.value))
    names = [recovery.service_lock_name(p) for p in variants]
    assert len(set(names)) == 1
    assert names[0].startswith(recovery.SERVICE_LOCK_PREFIX)
    assert len(names[0]) == len(recovery.SERVICE_LOCK_PREFIX) + recovery.SERVICE_LOCK_HEX
    assert folder.name.lower() not in names[0].lower()


def test_legacy_lock_name_matches_ui_instance_and_avoids_ui_import(tmp_path: Path) -> None:
    """B3: mesma fórmula de `listener/ui/instance.py:channel_name`, sem importar `listener.ui` em `recovery.py`."""
    from listener.ui.instance import channel_name

    for sub in ("cfg", "Config Com Espaço", "SUB/Pasta"):
        p = tmp_path / sub
        assert recovery.legacy_lock_name(p) == channel_name(p)
        assert recovery.legacy_lock_name(Path(str(p).upper())) == channel_name(p)
    tree = ast.parse(Path(recovery.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("listener.ui") for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("listener.ui") and (node.module or "") != "ui"


def test_recovery_marks_recording_and_paused_clears_lease_and_enqueues(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Critério 1, B4, B5, B6: `gravando` e `pausada` viram `interrompida`, limpa lease, enfileira e loga contagem sem PII."""
    rt, plat, db_dir = _make_runtime(tmp_path, auto_start=True)
    try:
        mid_rec = _seed_active_meeting(rt.store, status=MeetingStatus.RECORDING)
        mid_paused = _seed_active_meeting(rt.store, status=MeetingStatus.PAUSED)
        mid_gone = _seed_active_meeting(rt.store, status=MeetingStatus.RECORDING, with_chunk=False)
        rt.store.core.execute("UPDATE meetings SET status = ?, audio_file = ? WHERE id = ?",
                              (MeetingStatus.RECORDED, "listener-audio-ausente-secreto.db", mid_gone))
        rt.store.jobs.enqueue(mid_gone)
        rt.store.set_setting("pipeline.paused_until", "2099-01-01T00:00:00+00:00")
        with caplog.at_level(logging.INFO, logger="listener.service.recovery"):
            rep = recovery.recover_startup(rt, db_dir)
        assert (rep.interrupted, rep.enqueued, rep.missing_audio, rep.skipped_reason) == (2, 2, 1, None)
        assert rep.duration_ms >= 0.0
        assert (rt.store.get_meeting(mid_rec) or {})["status"] == MeetingStatus.INTERRUPTED
        assert (rt.store.get_meeting(mid_paused) or {})["status"] == MeetingStatus.INTERRUPTED
        assert int((rt.store.get_meeting(mid_rec) or {})["duration_ms"] or 0) > 0
        assert rt.store.get_setting("pipeline.paused_until") == ""
        assert len(rt.store.jobs.for_meeting(mid_rec)) == 1 and len(rt.store.jobs.for_meeting(mid_paused)) == 1
        assert rt.store.jobs.for_meeting(mid_rec)[0]["kind"] == str(JobKind.MEETING)
        assert not plat.spawned
        assert "listener-audio-ausente-secreto.db" not in caplog.text and str(db_dir) not in caplog.text
        assert any(r.levelno == logging.ERROR and "1 arquivo(s)" in r.message for r in caplog.records)
        msg = rt.bus.subscribe().get_nowait()
        assert msg is not None and msg.event == "toast" and msg.data["kind"] == "info"
        assert msg.data["text"] == "2 gravações interrompidas foram recuperadas e estão na fila."
    finally:
        rt.shutdown()


def test_recovery_with_auto_start_off_omits_queue_phrase_and_handles_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """B4 e B6: `auto_start=False` gera aviso sem trecho da fila; exceção na recuperação vai a `log.exception` e não trava."""
    rt, _plat, db_dir = _make_runtime(tmp_path, auto_start=False)
    try:
        mid = _seed_active_meeting(rt.store)
        rep = recovery.recover_startup(rt, db_dir)
        assert (rep.interrupted, rep.enqueued, rep.skipped_reason) == (1, 0, None)
        assert rt.store.jobs.for_meeting(mid) == []
        msg = rt.bus.subscribe().get_nowait()
        assert msg is not None and msg.data["text"] == "1 gravação interrompida foi recuperada."

        def _boom() -> int:
            raise RuntimeError("falha simulada")

        monkeypatch.setattr(rt.store, "mark_interrupted", _boom)
        with caplog.at_level(logging.ERROR, logger="listener.service.recovery"):
            rep_err = recovery.recover_startup(rt, db_dir)
        assert rep_err.skipped_reason == "error" and "falha simulada" in caplog.text
    finally:
        rt.shutdown()


def test_recovery_preserves_report_and_toast_when_missing_audio_files_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """D-142 (0.2): falha em `missing_audio_files` não derruba U-217 nem zera contadores já concluídos."""
    rt, _plat, db_dir = _make_runtime(tmp_path, auto_start=True)
    try:
        mid = _seed_active_meeting(rt.store)

        def _boom() -> list[str]:
            raise RuntimeError("falha simulada missing_audio")

        monkeypatch.setattr(rt.store, "missing_audio_files", _boom)
        with caplog.at_level(logging.ERROR, logger="listener.service.recovery"):
            rep = recovery.recover_startup(rt, db_dir)
        assert (rep.interrupted, rep.enqueued, rep.missing_audio, rep.skipped_reason) == (1, 1, 0, "error")
        assert (rt.store.get_meeting(mid) or {})["status"] == MeetingStatus.INTERRUPTED
        assert len(rt.store.jobs.for_meeting(mid)) == 1
        assert "falha simulada missing_audio" in caplog.text
        msg = rt.bus.subscribe().get_nowait()
        assert msg is not None and msg.event == "toast"
        assert msg.data["text"] == "1 gravação interrompida foi recuperada e está na fila."
    finally:
        rt.shutdown()


@pytest.mark.lento
def test_recording_started_after_startup_is_never_marked_interrupted_50_runs(tmp_path: Path) -> None:
    """Critério 2: em 50 partidas seguidas, uma gravação iniciada logo após a subida nunca vira `interrompida`."""
    for idx in range(50):
        rt, plat, db_dir = _make_runtime(tmp_path / f"run_{idx}", auto_start=True)
        try:
            rep = recovery.recover_startup(rt, db_dir)
            assert rep.interrupted == 0
            started = rt.start_recording({"title": f"r{idx}", "source_kind": "system", "live_enabled": False})
            mid = int(started["meeting_id"])
            plat.pump(0.3)
            assert (rt.store.get_meeting(mid) or {})["status"] == MeetingStatus.RECORDING
            rt.stop_recording()
            assert (rt.store.get_meeting(mid) or {})["status"] == MeetingStatus.RECORDED
        finally:
            rt.shutdown()


def test_run_service_order_lock_before_store_and_recovery_before_bg_and_serve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """T2 (Critério 2 + B2 + B4): valida a ordem exata em `run_service` e a saída antecipada quando a trava está presa."""
    events: list[str] = []
    plat = _install_run_service_fakes(tmp_path, monkeypatch, events)

    assert server_mod.run_service(tmp_path / "db1") == 0
    assert events[:7] == ["claim", "store", "server_init", "handshake", "attach_file", "recover", "bg_start"]
    assert events.index("bg_start") < events.index("serve_forever")

    events.clear()
    plat.instance_free = False
    busy_dir = tmp_path / "pasta-ocupada-secreta"
    with caplog.at_level(logging.WARNING, logger="listener.service.recovery"):
        code = server_mod.run_service(busy_dir)
    assert code == recovery.EXIT_ALREADY_RUNNING and events == ["claim"]
    assert not busy_dir.exists()
    assert str(busy_dir) not in caplog.text and busy_dir.name not in caplog.text


def test_event_bus_pending_toast_delivers_once_and_discards_on_close() -> None:
    """Critério 8 (assinante tardio sem sleep) e B6: retém até 1º `subscribe()`, ganha `id`, entra em `recent_toasts`."""
    bus = EventBus()
    text = "1 gravação interrompida foi recuperada e está na fila."
    assert bus.publish_when_subscribed("toast", {"kind": "info", "text": text}) is None
    assert bus.recent_toasts() == []

    q1 = bus.subscribe()
    first = q1.get_nowait()
    assert first is not None and first.event == "toast" and isinstance(first.data["id"], int) and first.data["id"] >= 1
    assert first.data["text"] == text
    assert len(bus.recent_toasts()) == 1 and bus.recent_toasts()[0]["id"] == first.data["id"]

    q2 = bus.subscribe()
    assert q2.empty()

    seq = bus.publish_when_subscribed("toast", {"kind": "info", "text": "imediato"})
    assert seq is not None and q1.get_nowait() is not None and q2.get_nowait() is not None

    bus2 = EventBus()
    bus2.publish_when_subscribed("toast", {"kind": "info", "text": "descartar"})
    bus2.close()
    assert bus2.recent_toasts() == []
    assert bus2.subscribe().get_nowait() is None


def test_second_service_fake_leaves_active_recording_and_lease_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Critério 9 (`FakePlatform`): 2º serviço na mesma pasta sai com código próprio sem tocar reunião nem lease."""
    rt, _plat, db_dir = _make_runtime(tmp_path, auto_start=True)
    try:
        started = rt.start_recording({"title": "em curso", "source_kind": "system", "live_enabled": False})
        mid = int(started["meeting_id"])
        lease = rt.store.get_setting("pipeline.paused_until")
        assert lease

        plat2 = FakePlatform(tmp_path / "plat2")
        plat2.instance_free = False
        out: list[str] = []
        monkeypatch.setattr(server_mod, "_resolve_platform", lambda: plat2)
        monkeypatch.setattr(server_mod.sys, "stdout", _CaptureStdout(out.append))
        assert server_mod.run_service(db_dir) == recovery.EXIT_ALREADY_RUNNING
        assert out == []
        assert (rt.store.get_meeting(mid) or {})["status"] == MeetingStatus.RECORDING
        assert rt.store.get_setting("pipeline.paused_until") == lease
    finally:
        rt.shutdown()


def test_legacy_app_running_skips_same_dir_only_and_win32_error_is_conservative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """Critério 10 e B3: app antigo vivo pula só na mesma pasta; erro na consulta Win32 conta como existente."""
    legacy_dir = tmp_path / "banco-padrao"
    legacy_dir.mkdir()
    plat = FakePlatform(tmp_path / "plat")
    bootstrap.write_db_dir(plat.config_dir(), legacy_dir)
    plat.existing_instances.add(recovery.legacy_lock_name(plat.config_dir()))

    store1 = Store(legacy_dir)
    rt1 = ServiceRuntime(store1, plat)
    try:
        mid = _seed_active_meeting(store1)
        store1.set_setting("pipeline.paused_until", "2099-01-01T00:00:00+00:00")
        rep = recovery.recover_startup(rt1, legacy_dir / ".." / legacy_dir.name)
        assert (rep.interrupted, rep.enqueued, rep.skipped_reason) == (0, 0, "legacy_app_running")
        assert (store1.get_meeting(mid) or {})["status"] == MeetingStatus.RECORDING
        assert store1.get_setting("pipeline.paused_until") == "2099-01-01T00:00:00+00:00"
        assert rt1.bus.subscribe().empty()
    finally:
        rt1.shutdown()

    other_dir = tmp_path / "outra-pasta"
    store2 = Store(other_dir)
    store2.set_setting("pipeline.auto_start", True)
    plat.checked_instances.clear()
    rt2 = ServiceRuntime(store2, plat)
    try:
        mid2 = _seed_active_meeting(store2)
        rep2 = recovery.recover_startup(rt2, other_dir)
        assert plat.checked_instances == []
        assert (rep2.interrupted, rep2.enqueued, rep2.skipped_reason) == (1, 1, None)
        assert (store2.get_meeting(mid2) or {})["status"] == MeetingStatus.INTERRUPTED
    finally:
        rt2.shutdown()

    if sys.platform == "win32":
        monkeypatch.setattr(taskbar, "_kernel32", lambda: (_ for _ in ()).throw(OSError("falha simulada")))
        with caplog.at_level(logging.WARNING, logger="listener.platform.win32.taskbar"):
            assert taskbar.Win32Taskbar().instance_exists("listener-meet-qualquer") is True
        assert "assumindo ocupada" in caplog.text


def _kill_process_tree(pid: int) -> None:
    """Encerra a árvore inteira no Windows (lançador do `.venv` + neto Python real, D-142)."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], stdout=subprocess.DEVNULL,  # noqa: S603, S607
                       stderr=subprocess.DEVNULL, check=False, timeout=10.0)


def _run_with_tree_timeout(argv: list[str], *, timeout: float) -> tuple[int, str, str]:
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)  # noqa: S603
    try:
        out, err = proc.communicate(timeout=timeout)
        return int(proc.returncode), out, err
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc.pid)
        with suppress(OSError):
            proc.kill()
        with suppress(Exception):
            proc.communicate(timeout=5.0)
        raise


def test_run_with_tree_timeout_kills_process_tree_on_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    """D-142 (0.3): ao estourar o prazo, encerra a árvore do processo pelo PID antes de propagar `TimeoutExpired`."""
    killed: list[int] = []

    class _StuckProc:
        pid, returncode, calls = 42424, None, 0
        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired(cmd=["python"], timeout=timeout or 0.0)
            return "", ""
        def kill(self) -> None:
            killed.append(-self.pid)

    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: _StuckProc())
    monkeypatch.setattr(sys.modules[__name__], "_kill_process_tree", killed.append)
    with pytest.raises(subprocess.TimeoutExpired):
        _run_with_tree_timeout(["python"], timeout=0.1)
    assert killed == [42424, -42424]


@pytest.mark.lento
@pytest.mark.skipif(sys.platform != "win32", reason="mutex Win32 real só roda no Windows")
def test_real_second_service_exits_busy_without_handshake_or_files(tmp_path: Path) -> None:
    """Critério 9 (T3, processos reais no Windows): 2º `--service --db` sai com código próprio, sem handshake nem arquivos."""
    db_dir = tmp_path / "db-real-busy"
    db_dir.mkdir()
    lock_name = recovery.service_lock_name(db_dir)
    holder_code = (
        "import sys; from listener.platform.win32.platform import Win32Platform; "
        f"ok = Win32Platform().claim_instance({lock_name!r}); "
        "print('OK' if ok else 'FAIL', flush=True); sys.stdin.read()"
    )
    holder = subprocess.Popen([sys.executable, "-c", holder_code], stdin=subprocess.PIPE,  # noqa: S603
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "OK"
        assert taskbar.Win32Taskbar().instance_exists(lock_name) is True
        t0 = time.perf_counter()
        argv = [sys.executable, "-m", "listener", "--service", "--db", str(db_dir), "--port", "0"]
        code, stdout, _stderr = _run_with_tree_timeout(argv, timeout=30.0)
        dt = time.perf_counter() - t0
        assert code == recovery.EXIT_ALREADY_RUNNING and stdout.strip() == "" and list(db_dir.iterdir()) == [] and dt < 30.0
    finally:
        if holder.stdin is not None:
            holder.stdin.close()
        try:
            holder.wait(timeout=10.0)
        except subprocess.TimeoutExpired:
            _kill_process_tree(holder.pid)
            with suppress(Exception):
                holder.wait(timeout=5.0)
    assert taskbar.Win32Taskbar().instance_exists(lock_name) is False


@pytest.mark.lento
@pytest.mark.skipif(sys.platform != "win32", reason="mutex Win32 real só roda no Windows")
def test_real_mutex_not_inherited_by_detached_child_after_parent_dies(tmp_path: Path) -> None:
    """Critério 11 (T4, processos reais no Windows): filho lançado via `spawn_detached` não herda a trava ao pai morrer."""
    db_dir = tmp_path / "db-real-inherit"
    db_dir.mkdir()
    lock_name = recovery.service_lock_name(db_dir)
    sentinel = tmp_path / "keep_alive.flag"
    started = tmp_path / "child_started.txt"
    exited = tmp_path / "child_exited.txt"
    sentinel.write_text("1", encoding="utf-8")

    child_code = (
        "import os, time; from pathlib import Path; "
        f"Path({str(started)!r}).write_text(str(os.getpid()), encoding='utf-8'); "
        f"s = Path({str(sentinel)!r}); end = time.monotonic() + 25.0; "
        "exec('while s.exists() and time.monotonic() < end: time.sleep(0.05)'); "
        f"Path({str(exited)!r}).write_text('done', encoding='utf-8')"
    )
    parent_code = (
        "import sys; from listener.platform.win32.platform import Win32Platform; "
        "p = Win32Platform(); "
        f"assert p.claim_instance({lock_name!r}); "
        f"p.spawn_detached([sys.executable, '-c', {child_code!r}]); "
        "sys.exit(0)"
    )
    try:
        parent = subprocess.run([sys.executable, "-c", parent_code], capture_output=True, text=True, timeout=20.0, check=False)  # noqa: S603
        assert parent.returncode == 0, parent.stderr
        deadline = time.monotonic() + 15.0
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert started.exists() and not exited.exists()

        reclaim_code = (
            "from listener.platform.win32.platform import Win32Platform; "
            f"print('CLAIMED' if Win32Platform().claim_instance({lock_name!r}) else 'BUSY', flush=True)"
        )
        reclaim = subprocess.run([sys.executable, "-c", reclaim_code], capture_output=True, text=True, timeout=20.0, check=False)  # noqa: S603
        assert reclaim.returncode == 0 and reclaim.stdout.strip() == "CLAIMED", reclaim.stderr
        assert not exited.exists()
    finally:
        sentinel.unlink(missing_ok=True)
        deadline = time.monotonic() + 5.0
        while started.exists() and not exited.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
