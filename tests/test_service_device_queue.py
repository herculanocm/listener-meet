"""Testes da Etapa 2 da F6.6 (critérios 2 e 6): fila dos aparelhos, 503 com descarte e responsividade sob reabertura."""
from __future__ import annotations

import io
import json
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from listener.service import ServiceRuntime, ServiceServer, devices_api
from listener.service.device_liveness import DeviceLivenessLoop
from listener.service.device_queue import (
    ACTION_TIMEOUT_S, READ_TIMEOUT_S, WAKE_INTERVAL_S, DeviceQueue, DeviceQueueTimeoutError,
)
from listener.service.media_stream import StreamBody
from listener.service.server import _RequestHandler
from listener.store import Store
from tests.fake_platform import MIC, FakePlatform

TEST_AUTH = "unit-device-queue-key"


def _req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {TEST_AUTH}"}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server.base_url}{path}", data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class _ThreadTrackingPlatform(FakePlatform):
    """Anota a thread de toda chamada de leitura, troca ou abertura de aparelho (critério 2)."""

    def __init__(self, tmp: Path) -> None:
        super().__init__(tmp)
        self.device_calls: list[tuple[str, int]] = []
        self.keep_awake_calls: list[tuple[bool, int]] = []
        self.reopen_entered = threading.Event()
        self.reopen_release = threading.Event()
        self.mic_opened = threading.Event()
        self.block_next_mic_open = False

    def keep_awake(self, on: bool) -> bool:
        self.keep_awake_calls.append((bool(on), threading.get_ident()))
        return super().keep_awake(on)

    def _mark(self, name: str) -> None:
        self.device_calls.append((name, threading.get_ident()))

    def list_input_devices(self) -> Any:
        self._mark("list_input_devices")
        return super().list_input_devices()

    def default_input_device(self) -> Any:
        self._mark("default_input_device")
        return super().default_input_device()

    def audio_endpoints(self, refresh_names: bool = False) -> Any:
        self._mark("audio_endpoints")
        return super().audio_endpoints(refresh_names)

    def default_output_id(self) -> str | None:
        self._mark("default_output_id")
        return super().default_output_id()

    def refresh_audio_devices(self, own_streams: int = 0, release: Any = None) -> bool:
        self._mark("refresh_audio_devices")
        return super().refresh_audio_devices(own_streams, release)

    def open_mic(self, device: Any, sample_rate: int, on_audio: Any, on_error: Any = None, strict: bool = False) -> Any:
        self._mark("open_mic")
        self.mic_opened.set()
        if self.block_next_mic_open:
            self.block_next_mic_open = False
            self.reopen_entered.set()
            self.reopen_release.wait(timeout=10.0)
        return super().open_mic(device, sample_rate, on_audio, on_error, strict)

    def open_system_loopback(self, on_audio: Any, on_error: Any = None, output_id: str | None = None) -> Any:
        self._mark("open_system_loopback")
        return super().open_system_loopback(on_audio, on_error, output_id)


def _wait_event(pred: Any, timeout_s: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return bool(pred())


def _wait_saving_event(q: queue.Queue[Any], t_start: float, timeout_s: float = 1.0) -> float | None:
    deadline = t_start + timeout_s
    while time.monotonic() < deadline:
        try:
            msg = q.get(timeout=0.05)
        except queue.Empty:
            continue
        if msg is not None and msg.event == "recording.state" and msg.data.get("state") == "saving":
            return (time.monotonic() - t_start) * 1000.0
    return None


def _drain_queue(q: queue.Queue[Any]) -> None:
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return


def test_all_device_reads_switches_and_reopens_run_only_on_device_thread(tmp_path: Path) -> None:
    """Critério 2: nenhuma chamada de leitura, troca ou reabertura de aparelho roda fora da thread dos aparelhos."""
    store = Store(tmp_path / "db")
    plat = _ThreadTrackingPlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    rt.device_liveness = DeviceLivenessLoop(interval_s=0.02, runner=rt._run_device_step)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    http_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    http_thread.start()
    try:
        code, devs = _req(server, "GET", "/api/devices")
        assert code == 200 and len(devs["outputs"]) == 1
        code, _ = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})
        assert code == 200
        code, sw = _req(server, "POST", "/api/recording/devices", {"mic_device_id": MIC.id, "source_kind": "system", "output_id": ""})
        assert code == 200 and sw["ok"] is True

        plat.pump(0.5)
        mic = next(s for s in reversed(plat.mic_streams) if s.started and not s.stopped)
        plat.fail_ids = {MIC.id}
        mic.die()
        plat.pump(1.1)
        assert _wait_event(lambda: "L" in rt.recording_snapshot()["lost_channels"])
        plat.fail_ids = set()
        plat.pump(5.1)
        assert _wait_event(lambda: len(plat.mic_streams) >= 3)

        owner_tid = rt.device_queue.thread_ident
        assert owner_tid is not None and owner_tid != threading.get_ident()
        assert len(plat.device_calls) >= 6
        wrong = [(name, tid) for name, tid in plat.device_calls if tid != owner_tid]
        assert wrong == [], f"chamadas de aparelho fora da thread dona ({owner_tid}): {wrong}"
        _req(server, "POST", "/api/recording/stop")
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        http_thread.join(timeout=2.0)


def test_pause_mute_mark_and_stop_respond_under_five_second_blocked_reopen(tmp_path: Path) -> None:
    """Critério 6: sob reabertura presa 5 s, `pause`/`mute`/`mark` <= 500 ms, `SAVING` <= 500 ms e fim <= 1 s após soltar."""
    store = Store(tmp_path / "db")
    plat = _ThreadTrackingPlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    rt.device_liveness = DeviceLivenessLoop(interval_s=0.02, runner=rt._run_device_step)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    http_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    http_thread.start()
    q = rt.bus.subscribe()
    try:
        assert _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})[0] == 200
        plat.pump(0.5)
        mic = next(s for s in reversed(plat.mic_streams) if s.started and not s.stopped)
        plat.block_next_mic_open = True
        mic.die()
        plat.pump(1.1)
        assert plat.reopen_entered.wait(timeout=3.0), "reabertura simulada não entrou no bloqueio"

        t_reopen_start = time.monotonic()
        for path, body in (("/api/recording/pause", None), ("/api/recording/mute", None), ("/api/recording/mark", {"note": "ok"})):
            t0 = time.monotonic()
            assert _req(server, "POST", path, body)[0] == 200
            assert (time.monotonic() - t0) * 1000.0 <= 500.0

        _drain_queue(q)
        stop_res: list[tuple[int, float]] = []
        t_stop_req = time.monotonic()
        stop_thread = threading.Thread(
            target=lambda: stop_res.append((_req(server, "POST", "/api/recording/stop")[0], time.monotonic())),
            daemon=True,
        )
        stop_thread.start()

        saving_ms = _wait_saving_event(q, t_stop_req)
        assert saving_ms is not None and saving_ms <= 500.0, f"SAVING demorou {saving_ms}"

        time.sleep(max(0.0, 5.0 - (time.monotonic() - t_reopen_start)))
        t_release = time.monotonic()
        plat.reopen_release.set()
        stop_thread.join(timeout=3.0)
        assert not stop_thread.is_alive() and len(stop_res) == 1 and stop_res[0][0] == 200
        assert (stop_res[0][1] - t_release) * 1000.0 <= 1000.0
    finally:
        plat.reopen_release.set()
        rt.bus.unsubscribe(q)
        server.shutdown()
        server.server_close()
        rt.shutdown()
        http_thread.join(timeout=2.0)


def test_timeout_returns_503_and_discards_queued_task_while_in_flight_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prazo estourado responde 503; trabalho já em curso termina e pedido vencido na fila nunca roda depois."""
    monkeypatch.setattr(devices_api, "READ_TIMEOUT_S", 0.12)
    store = Store(tmp_path / "db")
    plat = _ThreadTrackingPlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    http_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    http_thread.start()
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    def _block() -> None:
        entered.set()
        release.wait(timeout=5.0)
        finished.set()

    try:
        rt.device_queue.start_background()
        blocker = threading.Thread(target=lambda: rt.device_queue.call(_block, timeout_s=5.0, label="bloqueio"), daemon=True)
        blocker.start()
        assert entered.wait(timeout=2.0)
        calls_before = len(plat.device_calls)

        code, body = _req(server, "GET", "/api/devices")
        assert code == 503 and "error" in body and "prazo" in body["error"].lower()

        release.set()
        blocker.join(timeout=2.0)
        assert finished.is_set()
        # Garante que a fila drenou e o pedido vencido foi descartado sem rodar depois
        assert rt.device_queue.call(lambda: "ok", timeout_s=1.0) == "ok"
        assert len(plat.device_calls) == calls_before
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        rt.shutdown()
        http_thread.join(timeout=2.0)


def test_device_queue_constants_and_real_service_subprocess_main_thread_shutdown(tmp_path: Path) -> None:
    """Contratos de prazo/acordar (3 s, 10 s, <= 200 ms) e subida/parada limpa em `--service --db <tmp>`."""
    assert READ_TIMEOUT_S == 3.0 and ACTION_TIMEOUT_S == 10.0 and WAKE_INTERVAL_S <= 0.2
    q = DeviceQueue()
    tid = q.start_background()
    assert q.call(threading.get_ident, timeout_s=1.0) == tid
    t0 = time.monotonic()
    q.stop()
    assert time.monotonic() - t0 < 0.5

    db_dir = tmp_path / "db-sub"
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "listener", "--service", "--db", str(db_dir), "--port", "0"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
    )
    try:
        assert proc.stdout is not None
        hs = json.loads(proc.stdout.readline().strip())
        url, tok = str(hs["url"]), str(hs["token"])
        hdr = {"Authorization": f"Bearer {tok}"}
        with urllib.request.urlopen(urllib.request.Request(f"{url}/api/devices", headers=hdr), timeout=10) as resp:  # noqa: S310
            assert resp.status == 200
            devs = json.loads(resp.read().decode("utf-8"))
            assert "mics" in devs and "outputs" in devs
        req_stop = urllib.request.Request(  # noqa: S310
            f"{url}/api/app/shutdown", data=b"{}", headers={**hdr, "Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req_stop, timeout=5) as resp:  # noqa: S310
            assert resp.status == 202
        assert proc.wait(timeout=15.0) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_mic_and_echo_sleep_does_not_block_concurrent_list_devices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`test_mic_and_echo` não segura `device_queue` durante o sleep: `GET /api/devices` concorrente responde 200 sem 503."""
    monkeypatch.setattr(devices_api, "READ_TIMEOUT_S", 0.25)
    store = Store(tmp_path / "db")
    plat = _ThreadTrackingPlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    http_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    http_thread.start()
    mic_res: list[tuple[int, dict[str, Any]]] = []
    try:
        tester = threading.Thread(
            target=lambda: mic_res.append(_req(server, "POST", "/api/recording/test-mic", {"seconds": 0.8, "check_echo": True})),
            daemon=True,
        )
        tester.start()
        assert plat.mic_opened.wait(timeout=2.0)

        t0 = time.monotonic()
        code, devs = _req(server, "GET", "/api/devices")
        elapsed = time.monotonic() - t0
        assert code == 200 and len(devs["outputs"]) == 1
        assert elapsed < 0.4, f"GET /api/devices esperou o sleep do teste de microfone ({elapsed:.3f} s)"

        tester.join(timeout=3.0)
        assert len(mic_res) == 1 and mic_res[0][0] == 200 and mic_res[0][1]["ok"] is True
        owner_tid = rt.device_queue.thread_ident
        assert owner_tid is not None
        assert all(tid == owner_tid for _, tid in plat.device_calls)
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        http_thread.join(timeout=2.0)


def test_keep_awake_on_and_off_run_on_same_device_thread_for_stop_cancel_and_start_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`keep_awake(True)` e `keep_awake(False)` rodam na mesma thread (`device_queue`), evitando vazamento de ES_SYSTEM_REQUIRED."""
    store = Store(tmp_path / "db")
    plat = _ThreadTrackingPlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    http_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    http_thread.start()
    try:
        assert _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})[0] == 200
        assert _req(server, "POST", "/api/recording/stop")[0] == 200
        assert _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})[0] == 200
        assert _req(server, "POST", "/api/recording/cancel")[0] == 200

        def _boom(_self: Any) -> None:
            raise RuntimeError("falha simulada ao iniciar gravador")

        monkeypatch.setattr("listener.capture.recorder.Recorder.start", _boom)
        assert _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})[0] == 500

        owner_tid = rt.device_queue.thread_ident
        assert owner_tid is not None and owner_tid != threading.get_ident()
        assert plat.keep_awake_calls == [
            (True, owner_tid), (False, owner_tid),
            (True, owner_tid), (False, owner_tid),
            (True, owner_tid), (False, owner_tid),
        ]
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        http_thread.join(timeout=2.0)


def test_send_stream_does_not_append_503_json_when_device_queue_times_out_mid_stream() -> None:
    """Após `end_headers()`, erro da `device_queue` no stream fecha a conexão sem concatenar cabeçalhos HTTP 503."""
    def _broken_range(_start: int, _end: int) -> Any:
        yield b"abc"
        raise DeviceQueueTimeoutError("fila ocupada")

    body = StreamBody(content_type="audio/wav", total=10, etag='"v1"', iter_range=_broken_range)
    handler = _RequestHandler.__new__(_RequestHandler)
    handler.headers = {}  # type: ignore[assignment]
    handler.requestline = "GET /api/meetings/1/audio HTTP/1.1"
    handler.request_version = "HTTP/1.1"
    handler.close_connection = False
    handler.wfile = io.BytesIO()
    handler._send_stream(body)

    raw = handler.wfile.getvalue()
    assert handler.close_connection is True
    assert raw.startswith(b"HTTP/1.1 200 ") and raw.endswith(b"abc")
    assert b"503" not in raw and b"fila ocupada" not in raw


def test_device_queue_concurrent_start_background_spawns_single_worker_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chamadas concorrentes a `start_background()` criam exatamente uma thread `service-devices`."""
    created: list[str] = []
    real_thread = threading.Thread

    def _counting_thread(*args: Any, **kwargs: Any) -> threading.Thread:
        if kwargs.get("name") == "service-devices":
            created.append("service-devices")
        return real_thread(*args, **kwargs)

    monkeypatch.setattr("listener.service.device_queue.threading.Thread", _counting_thread)
    for _ in range(3):
        created.clear()
        q = DeviceQueue()
        barrier = threading.Barrier(8)
        tids: list[int] = []
        tids_lock = threading.Lock()

        def _worker(dq: DeviceQueue = q, bar: threading.Barrier = barrier, out: list[int] = tids, lk: threading.Lock = tids_lock) -> None:
            bar.wait()
            tid = dq.start_background()
            with lk:
                out.append(tid)

        threads = [real_thread(target=_worker, daemon=True) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=3.0)
        q.stop()
        assert len(created) == 1 and len(tids) == 8 and len(set(tids)) == 1


def test_device_queue_call_racing_with_stop_fails_immediately_without_waiting_timeout() -> None:
    """`call()` concorrente com `stop()` falha imediatamente com `DeviceQueueTimeoutError` sem esperar `timeout_s`."""
    q = DeviceQueue()
    entered, release = threading.Event(), threading.Event()

    def _hold() -> None:
        entered.set()
        release.wait(timeout=3.0)

    q.start_background()
    holder = threading.Thread(target=lambda: q.call(_hold, timeout_s=3.0), daemon=True)
    holder.start()
    assert entered.wait(timeout=2.0)

    errors: list[tuple[type[BaseException], float]] = []

    def _caller() -> None:
        t0 = time.monotonic()
        try:
            q.call(lambda: "never", timeout_s=5.0, label="corrida")
        except BaseException as exc:
            errors.append((type(exc), time.monotonic() - t0))

    waiter = threading.Thread(target=_caller, daemon=True)
    waiter.start()
    time.sleep(0.05)
    t_stop = time.monotonic()
    stopper = threading.Thread(target=q.stop, daemon=True)
    stopper.start()
    waiter.join(timeout=1.0)
    release.set()
    holder.join(timeout=2.0)
    stopper.join(timeout=2.0)

    assert not waiter.is_alive() and len(errors) == 1
    assert errors[0][0] is DeviceQueueTimeoutError
    assert time.monotonic() - t_stop < 1.0 and errors[0][1] < 0.8
