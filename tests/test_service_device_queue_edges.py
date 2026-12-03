"""Testes de borda da fila dos aparelhos e `test_mic_and_echo` (F6.6, rodada de revisão D-151)."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from listener.service import ServiceRuntime, devices_api
from listener.service.device_queue import DeviceQueue, DeviceQueueTimeoutError
from listener.store import Store
from tests.fake_platform import FakePlatform


class _StopCountingStream:
    """Envolve um handle fake para contar `stop()` e anotar as threads que o chamaram."""

    def __init__(self, inner: Any, *, slow_stop_s: float = 0.0, stop_entered: threading.Event | None = None) -> None:
        self._inner = inner
        self._slow_stop_s = slow_stop_s
        self._stop_entered = stop_entered
        self.stop_tids: list[int] = []
        self._lock = threading.Lock()

    @property
    def sample_rate(self) -> int:
        return int(self._inner.sample_rate)

    @property
    def stopped(self) -> bool:
        return bool(self._inner.stopped)

    def start(self) -> None:
        self._inner.start()

    def stop(self) -> None:
        if self._stop_entered is not None:
            self._stop_entered.set()
        if self._slow_stop_s > 0:
            time.sleep(self._slow_stop_s)
        with self._lock:
            self.stop_tids.append(threading.get_ident())
        self._inner.stop()


def test_mic_and_echo_timeout_in_flight_closes_handles_on_device_thread_without_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Timeout in-flight em `_open_test_handles` fecha `mic` e `r` na thread da fila sem vazar streams."""
    monkeypatch.setattr(devices_api, "ACTION_TIMEOUT_S", 0.12)
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    open_entered, open_release = threading.Event(), threading.Event()
    wrapped_mics: list[_StopCountingStream] = []
    wrapped_outs: list[_StopCountingStream] = []
    real_open_mic = plat.open_mic
    real_open_sys = plat.open_system_loopback

    def _slow_mic(device: Any, sample_rate: int, on_audio: Any, on_error: Any = None, strict: bool = False) -> Any:
        open_entered.set()
        open_release.wait(timeout=5.0)
        h = _StopCountingStream(real_open_mic(device, sample_rate, on_audio, on_error, strict))
        wrapped_mics.append(h)
        return h

    def _track_sys(on_audio: Any, on_error: Any = None, output_id: str | None = None) -> Any:
        h = _StopCountingStream(real_open_sys(on_audio, on_error, output_id))
        wrapped_outs.append(h)
        return h

    plat.open_mic = _slow_mic  # type: ignore[method-assign]
    plat.open_system_loopback = _track_sys  # type: ignore[method-assign]
    rt = ServiceRuntime(store, plat)
    try:
        with pytest.raises(DeviceQueueTimeoutError):
            devices_api.test_mic_and_echo(rt, {"seconds": 0.2, "check_echo": True})
        assert open_entered.is_set()

        open_release.set()
        # Sincroniza com a fila para garantir que `_open_test_handles` terminou e fechou os handles abandonados.
        assert rt.device_queue.call(lambda: "ok", timeout_s=2.0) == "ok"
        owner_tid = rt.device_queue.thread_ident
        assert owner_tid is not None
        assert len(wrapped_mics) == 1 and wrapped_mics[0].stopped and wrapped_mics[0].stop_tids == [owner_tid]
        assert len(wrapped_outs) == 1 and wrapped_outs[0].stopped and wrapped_outs[0].stop_tids == [owner_tid]
    finally:
        open_release.set()
        rt.shutdown()


def test_mic_and_echo_close_timeout_fallback_stops_each_handle_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Se o fechamento na fila estourar `ACTION_TIMEOUT_S` já em curso, o fallback não chama `stop()` em duplicidade."""
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    stop_entered = threading.Event()
    wrapped_mics: list[_StopCountingStream] = []
    real_open_mic = plat.open_mic

    def _slow_stop_mic(device: Any, sample_rate: int, on_audio: Any, on_error: Any = None, strict: bool = False) -> Any:
        h = _StopCountingStream(
            real_open_mic(device, sample_rate, on_audio, on_error, strict),
            slow_stop_s=0.35, stop_entered=stop_entered,
        )
        wrapped_mics.append(h)
        return h

    plat.open_mic = _slow_stop_mic  # type: ignore[method-assign]
    rt = ServiceRuntime(store, plat)
    monkeypatch.setattr(devices_api, "ACTION_TIMEOUT_S", 0.12)
    try:
        res = devices_api.test_mic_and_echo(rt, {"seconds": 0.2, "check_echo": False})
        assert res["ok"] is True
        assert stop_entered.is_set()
        assert rt.device_queue.call(lambda: "ok", timeout_s=2.0) == "ok"
        assert len(wrapped_mics) == 1 and wrapped_mics[0].stopped and len(wrapped_mics[0].stop_tids) == 1
    finally:
        rt.shutdown()


def test_device_queue_post_reports_false_on_drain_and_logs_exceptions(caplog: pytest.LogCaptureFixture) -> None:
    """`post()` retorna False ao ser drenado por `stop()` ou em exceção (com log), e True quando conclui."""
    q = DeviceQueue()
    q.start_background()
    try:
        ran: list[str] = []
        assert q.post(lambda: ran.append("ok"), wait_s=1.0) is True
        assert ran == ["ok"]

        with caplog.at_level(logging.WARNING, logger="listener.service.device_queue"):
            def _boom() -> None:
                raise RuntimeError("falha-post")

            assert q.post(_boom, wait_s=1.0) is False
            assert q.call(lambda: q.post(_boom, wait_s=0.0), timeout_s=1.0) is False
        warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 2 and all("RuntimeError" in m for m in warnings)

        entered, release = threading.Event(), threading.Event()

        def _hold() -> None:
            entered.set()
            release.wait(timeout=3.0)

        holder = threading.Thread(target=lambda: q.call(_hold, timeout_s=3.0), daemon=True)
        holder.start()
        assert entered.wait(timeout=2.0)
        posted_ran = False
        post_result: list[bool] = []

        def _never() -> None:
            nonlocal posted_ran
            posted_ran = True

        poster = threading.Thread(target=lambda: post_result.append(q.post(_never, wait_s=2.0)), daemon=True)
        poster.start()
        time.sleep(0.05)
        stopper = threading.Thread(target=q.stop, daemon=True)
        stopper.start()
        poster.join(timeout=1.0)
        release.set()
        holder.join(timeout=2.0)
        stopper.join(timeout=2.0)

        assert not poster.is_alive() and post_result == [False] and posted_ran is False
    finally:
        q.stop()
