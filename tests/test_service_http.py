"""Testes HTTP de conexão SQLite por requisição e Nagle/TCP_NODELAY no serviço (F6.3, 0A.1, 0A.2)."""
from __future__ import annotations

import http.client
import json
import queue
import statistics
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.model import MeetingStatus
from listener.service import ServiceRuntime, ServiceServer, server as server_mod
from listener.store import Store
from tests.fake_platform import FakePlatform

TEST_AUTH = "unit-http-key"


@pytest.fixture
def svc(store: Store, tmp_path: Path) -> Iterator[tuple[ServiceServer, Store]]:
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield server, store
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def _host_port(server: ServiceServer) -> tuple[str, int]:
    raw_host, port = server.server_address[0], int(server.server_address[1])
    host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)
    return host, port


def test_each_tcp_connection_closes_its_sqlite_connection(svc: tuple[ServiceServer, Store]) -> None:
    """F6.3 (0A.1): 300 conexões TCP novas não deixam conexões SQLite presas por thread."""
    server, store = svc
    host, port = _host_port(server)
    headers = {"Authorization": f"Bearer {TEST_AUTH}", "Connection": "close"}
    for _ in range(300):
        conn = http.client.HTTPConnection(host, port, timeout=5.0)
        try:
            conn.request("GET", "/api/status", headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            assert resp.status == 200 and json.loads(raw.decode("utf-8"))["ok"] is True
        finally:
            conn.close()
    deadline = time.monotonic() + 2.0
    while len(store.core._conns) > 8 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(store.core._conns) <= 8


def test_small_json_reply_in_keep_alive_is_fast(svc: tuple[ServiceServer, Store]) -> None:
    """F6.3 (0A.2): `TCP_NODELAY` evita a espera de Nagle + ACK atrasado em keep-alive."""
    server, _store = svc
    host, port = _host_port(server)
    headers = {"Authorization": f"Bearer {TEST_AUTH}"}
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    samples: list[float] = []
    try:
        conn.request("GET", "/api/status", headers=headers)
        warm = conn.getresponse()
        warm.read()
        assert warm.status == 200
        for _ in range(20):
            t0 = time.perf_counter()
            conn.request("GET", "/api/status", headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            samples.append(time.perf_counter() - t0)
            assert resp.status == 200 and json.loads(raw.decode("utf-8"))["ok"] is True
    finally:
        conn.close()
    assert statistics.median(samples) < 0.015


def test_preflight_answers_max_age(svc: tuple[ServiceServer, Store]) -> None:
    """F6.3 (0A.5): preflight OPTIONS devolve 204 e `Access-Control-Max-Age: 7200` para origem local."""
    server, _store = svc
    host, port = _host_port(server)
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        conn.request("OPTIONS", "/api/status", headers={"Origin": "http://127.0.0.1:5173"})
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 204
        assert resp.getheader("Access-Control-Max-Age") == "7200"
    finally:
        conn.close()


def _http_json(url: str, method: str, path: str) -> tuple[int, dict[str, object]]:
    host, port = url.removeprefix("http://").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=5.0)
    try:
        conn.request(method, path, headers={"Authorization": f"Bearer {TEST_AUTH}"})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def test_first_request_does_not_wait_for_background_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F6.3 (0A.3) / F6.4 (E): `run_service` responde `/api/status` antes de `rt.start_background()` ser solto."""
    bg_started, release_bg, bg_done = threading.Event(), threading.Event(), threading.Event()
    handshakes: queue.Queue[dict[str, object]] = queue.Queue()

    class _HandshakeCapture:
        def write(self, text: str) -> int:
            for line in text.splitlines():
                if line.strip().startswith("{"):
                    handshakes.put(json.loads(line))
            return len(text)

        def flush(self) -> None:
            return None

    def _slow_bg(self: ServiceRuntime) -> None:
        del self
        bg_started.set()
        release_bg.wait(timeout=10.0)
        bg_done.set()

    monkeypatch.setattr(ServiceRuntime, "start_background", _slow_bg)
    monkeypatch.setattr(server_mod, "_resolve_platform", lambda: FakePlatform(tmp_path / "plat"))
    monkeypatch.setattr(server_mod.sys, "stdout", _HandshakeCapture())
    t = threading.Thread(target=server_mod.run_service, args=(tmp_path / "db",),
                         kwargs={"port": 0, "token": TEST_AUTH}, daemon=True)
    t.start()
    url = ""
    try:
        hs = handshakes.get(timeout=10.0)
        url = str(hs["url"])
        assert bg_started.wait(timeout=5.0)
        status, body = _http_json(url, "GET", "/api/status")
        assert status == 200 and body["ok"] is True
        assert not bg_done.is_set()
    finally:
        release_bg.set()
        if url:
            _http_json(url, "POST", "/api/app/shutdown")
        t.join(timeout=10.0)
        assert not t.is_alive()


def test_stream_body_serves_range_206_and_416(svc: tuple[ServiceServer, Store]) -> None:
    """F6.3 (0A.6): `/audio` suporta `Range`, `If-Range`, 206, 416, `Accept-Ranges` e `ETag`."""
    server, store = svc
    mid = store.create_meeting("Teste Stream", "system", None, None)
    pcm = (np.sin(np.linspace(0, 60, 16000)).astype(np.float32) * 0.2)
    store.insert_chunk(mid, "L", 0, 0, 16000, 16000, 0, encode_flac(pcm, 16000))
    store.finish_meeting(mid, 1000, MeetingStatus.PROCESSED)
    host, port = _host_port(server)
    auth = {"Authorization": f"Bearer {TEST_AUTH}"}
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        conn.request("GET", f"/api/meetings/{mid}/audio", headers=auth)
        r_full = conn.getresponse()
        full = r_full.read()
        etag = r_full.getheader("ETag")
        assert r_full.status == 200 and full[:4] == b"RIFF"
        assert r_full.getheader("Accept-Ranges") == "bytes"
        assert etag is not None and etag.startswith(f'"a{mid}-')

        conn.request("GET", f"/api/meetings/{mid}/audio", headers={**auth, "Range": "bytes=0-43"})
        r_head = conn.getresponse()
        b_head = r_head.read()
        assert r_head.status == 206 and b_head == full[:44]
        assert r_head.getheader("Content-Range") == f"bytes 0-43/{len(full)}"
        assert r_head.getheader("Accept-Ranges") == "bytes"
        assert r_head.getheader("ETag") == etag

        conn.request("GET", f"/api/meetings/{mid}/audio", headers={**auth, "Range": "bytes=100-"})
        r_tail = conn.getresponse()
        assert r_tail.status == 206 and r_tail.read() == full[100:]
        assert r_tail.getheader("Content-Range") == f"bytes 100-{len(full) - 1}/{len(full)}"

        conn.request("GET", f"/api/meetings/{mid}/audio", headers={**auth, "Range": "bytes=0-43", "If-Range": '"other"'})
        r_if = conn.getresponse()
        assert r_if.status == 200 and r_if.read() == full

        conn.request("GET", f"/api/meetings/{mid}/audio", headers={**auth, "Range": "bytes=999999999-"})
        r_416 = conn.getresponse()
        r_416.read()
        assert r_416.status == 416
        assert r_416.getheader("Accept-Ranges") == "bytes"
        assert r_416.getheader("Content-Range") == f"bytes */{len(full)}"
    finally:
        conn.close()


def test_debug_stats_has_only_counts(svc: tuple[ServiceServer, Store]) -> None:
    """F6.3 (Contrato 12): `/api/debug/stats` devolve apenas contadores numéricos e conta `/api/devices`."""
    server, _store = svc
    host, port = _host_port(server)
    auth = {"Authorization": f"Bearer {TEST_AUTH}"}
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        conn.request("GET", "/api/devices", headers=auth)
        r_dev = conn.getresponse()
        r_dev.read()
        assert r_dev.status == 200
        conn.request("GET", "/api/debug/stats", headers=auth)
        resp = conn.getresponse()
        stats = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 200
    finally:
        conn.close()
    assert set(stats) == {"sse_subscribers", "sqlite_conns", "threads", "rss_bytes", "devices_requests"}
    assert all(isinstance(v, int) and not isinstance(v, bool) for v in stats.values())
    assert stats["devices_requests"] >= 1 and stats["threads"] >= 1 and stats["sqlite_conns"] >= 1
    assert stats["rss_bytes"] > 0


def test_recent_toasts_route_returns_new_toasts_with_ids(svc: tuple[ServiceServer, Store]) -> None:
    """0.22.1 (D-132): a janela `toast` nasce depois do evento; `/api/toasts/recent` devolve os avisos recentes com o `id`
    que também vai no SSE, e só os `toast` (nunca outros eventos)."""
    server, _store = svc
    bus = server.runtime.bus
    bus.publish("queue.changed", {"jobs": 1})
    first = bus.publish("toast", {"kind": "info", "text": "um"})
    second = bus.publish("toast", {"kind": "error", "text": "dois"})
    host, port = _host_port(server)
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        conn.request("GET", "/api/toasts/recent", headers={"Authorization": f"Bearer {TEST_AUTH}"})
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()
    assert resp.status == 200
    assert body["toasts"] == [{"kind": "info", "text": "um", "id": first}, {"kind": "error", "text": "dois", "id": second}]
    assert bus.recent_toasts(max_age_s=-1.0) == []
