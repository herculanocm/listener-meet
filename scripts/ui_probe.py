"""Sonda de performance do serviço local contra o banco semeado (F6.3, Aceite critérios 1-5 e 7-10).

Uso:
  python scripts/ui_probe.py {http,routes,audio,gil,all} --db DIR [--cold] [--twice] --json
"""
from __future__ import annotations

import argparse
import contextlib
import http.client
import json
import os
import sqlite3
import statistics
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

os.environ.setdefault("LISTENER_PIPELINE", "fake")
os.environ.setdefault("LISTENER_LLM", "fake")
os.environ.setdefault("LISTENER_LIVE", "fake")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from listener.platform.base import Platform  # noqa: E402
from listener.platform.common.process import memory_rss as os_memory_rss  # noqa: E402
from listener.service.runtime import ServiceRuntime  # noqa: E402
from listener.service.server import ServiceServer, _resolve_platform  # noqa: E402
from listener.store import Store  # noqa: E402

PROBE_TOKEN = "f63-probe-token"  # noqa: S105
RSS_SAMPLE_INTERVAL_S = 0.02
GIL_TARGET_SAMPLES = 1000
GIL_MAX_SECONDS = 5.0


class _SqlTracer:
    def __init__(self, store: Store) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._count = 0
        orig_connect = store.core._connect

        def _wrapped_connect() -> sqlite3.Connection:
            conn = orig_connect()
            conn.set_trace_callback(self._on_sql)
            return conn

        store.core._connect = _wrapped_connect  # type: ignore[method-assign]
        with store.core._lock:
            for conn in store.core._conns:
                conn.set_trace_callback(self._on_sql)

    def _on_sql(self, _sql: str) -> None:
        with self._lock:
            if self._active:
                self._count += 1

    @contextlib.contextmanager
    def count(self) -> Iterator[list[int]]:
        result = [0]
        with self._lock:
            self._count = 0
            self._active = True
        try:
            yield result
        finally:
            with self._lock:
                self._active = False
                result[0] = self._count


@contextlib.contextmanager
def _service_harness(db_dir: Path) -> Iterator[tuple[str, int, Store, _SqlTracer, Platform]]:
    store = Store(db_dir)
    tracer = _SqlTracer(store)
    plat = _resolve_platform()
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=PROBE_TOKEN)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    raw_host, port = server.server_address[0], int(server.server_address[1])
    host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)
    try:
        yield host, port, store, tracer, plat
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def _get(conn: http.client.HTTPConnection, path: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    hdrs = {"Authorization": f"Bearer {PROBE_TOKEN}", **(headers or {})}
    conn.request("GET", path, headers=hdrs)
    resp = conn.getresponse()
    return resp.status, resp.read()


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


def _rss_bytes(plat: Platform) -> int:
    """Lê o RSS pela camada de plataforma (CP15, F6.4 C1), caindo para o fallback POSIX só se vier `None`."""
    rss = plat.memory_rss()
    if rss is None:
        rss = os_memory_rss()
    return int(rss or 0)


@contextlib.contextmanager
def _sample_peak_rss(plat: Platform, interval_s: float = RSS_SAMPLE_INTERVAL_S) -> Iterator[dict[str, int]]:
    """Amostra o RSS a cada 20 ms durante a carga para medir o pico real no Windows e no Linux (F6.4, C1)."""
    first = _rss_bytes(plat)
    state = {"start": first, "peak": first, "end": first, "samples": 1}
    stop = threading.Event()

    def _sampler() -> None:
        while not stop.wait(interval_s):
            cur = _rss_bytes(plat)
            state["samples"] += 1
            if cur > state["peak"]:
                state["peak"] = cur

    thread = threading.Thread(target=_sampler, name="probe-rss-sampler", daemon=True)
    thread.start()
    try:
        yield state
    finally:
        stop.set()
        thread.join(timeout=2.0)
        end = _rss_bytes(plat)
        state["end"] = end
        state["samples"] += 1
        if end > state["peak"]:
            state["peak"] = end


def probe_http(host: str, port: int) -> dict[str, Any]:
    """Critérios 1 e 2: conexões SQLite após 300 TCP e p50 de `/api/status` em keep-alive."""
    for _ in range(300):
        conn = http.client.HTTPConnection(host, port, timeout=5.0)
        try:
            st, _ = _get(conn, "/api/status", {"Connection": "close"})
            if st != 200:
                raise RuntimeError(f"/api/status falhou com {st}")
        finally:
            conn.close()
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        deadline = time.monotonic() + 1.5
        stats: dict[str, Any] = {}
        while True:
            _, raw = _get(conn, "/api/debug/stats")
            stats = json.loads(raw.decode("utf-8"))
            if int(stats["sqlite_conns"]) <= 8 or time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        _get(conn, "/api/status")
        samples_ms: list[float] = []
        for _ in range(20):
            t0 = time.perf_counter()
            _get(conn, "/api/status")
            samples_ms.append((time.perf_counter() - t0) * 1000.0)
    finally:
        conn.close()
    return {
        "sqlite_conns_after_300": int(stats["sqlite_conns"]),
        "status_p50_ms": round(statistics.median(samples_ms), 2),
        "status_p95_ms": round(_percentile(samples_ms, 95), 2),
    }


def _timed_route(conn: http.client.HTTPConnection, path: str, tracer: _SqlTracer) -> tuple[float, int]:
    with tracer.count() as sql_cnt:
        t0 = time.perf_counter()
        st, _ = _get(conn, path)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if st != 200:
        raise RuntimeError(f"{path} falhou com {st}")
    return round(elapsed_ms, 2), sql_cnt[0]


def probe_routes(host: str, port: int, tracer: _SqlTracer, *, cold: bool) -> dict[str, Any]:
    """Critérios 3, 4 e 5: `/api/people` e `/api/meetings` (quente e `--cold`) com contagem SQLite."""
    out: dict[str, Any] = {}
    conn = http.client.HTTPConnection(host, port, timeout=15.0)
    try:
        if cold:
            c_ms, c_sql = _timed_route(conn, "/api/meetings", tracer)
            out["meetings_cold_ms"] = c_ms
            out["meetings_cold_sql"] = c_sql
        _get(conn, "/api/people")
        p_ms, p_sql = _timed_route(conn, "/api/people", tracer)
        _get(conn, "/api/meetings")
        m_ms, m_sql = _timed_route(conn, "/api/meetings", tracer)
    finally:
        conn.close()
    out.update({
        "people_warm_ms": p_ms,
        "people_warm_sql": p_sql,
        "meetings_warm_ms": m_ms,
        "meetings_warm_sql": m_sql,
    })
    return out


def _pick_audio_meeting(store: Store) -> tuple[int, int]:
    rows = store.list_meetings()
    if not rows:
        raise RuntimeError("banco sem reuniões para medir áudio")
    for row in sorted(rows, key=lambda r: int(r.get("duration_ms") or 0), reverse=True):
        mid = int(row["id"])
        if store.list_chunks(mid):
            return mid, int(row.get("duration_ms") or 0)
    raise RuntimeError("nenhuma reunião com pedaços de áudio para medir")


def _fetch_audio_and_waveform(
    host: str, port: int, mid: int, *, byte_range: str = "bytes=0-1920043", bars: int = 160,
) -> tuple[int, int]:
    """Simula abertura do player (`<audio preload="metadata">` + `/waveform`) com Range inicial de 60 s."""
    sizes = [0, 0]

    def _run(idx: int, path: str, headers: dict[str, str] | None = None) -> None:
        conn = http.client.HTTPConnection(host, port, timeout=30.0)
        try:
            st, data = _get(conn, path, headers=headers)
            if st not in (200, 206):
                raise RuntimeError(f"{path} falhou com {st}")
            sizes[idx] = len(data)
        finally:
            conn.close()

    t1 = threading.Thread(target=_run, args=(0, f"/api/meetings/{mid}/audio", {"Range": byte_range}))
    t2 = threading.Thread(target=_run, args=(1, f"/api/meetings/{mid}/waveform?bars={bars}"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    return sizes[0], sizes[1]


def _measure_first_byte(host: str, port: int, path: str, byte_range: str, read_n: int) -> float:
    conn = http.client.HTTPConnection(host, port, timeout=30.0)
    try:
        t0 = time.perf_counter()
        conn.request("GET", path, headers={"Authorization": f"Bearer {PROBE_TOKEN}", "Range": byte_range})
        resp = conn.getresponse()
        resp.read(read_n)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if resp.status not in (200, 206):
            raise RuntimeError(f"{path} ({byte_range}) falhou com {resp.status}")
        return round(elapsed_ms, 2)
    finally:
        conn.close()


def probe_audio(host: str, port: int, store: Store, plat: Platform, *, twice: bool) -> dict[str, Any]:
    """Critérios 7, 8 e 9: 1º byte `/audio`, seek a 45:00, pico de RSS (20 ms, F6.4 C1) e `--twice` CPU-s."""
    mid, dur_ms = _pick_audio_meeting(store)
    audio_path = f"/api/meetings/{mid}/audio"
    rss0_bytes = _rss_bytes(plat)
    first_byte_ms = _measure_first_byte(host, port, audio_path, "bytes=0-", 1)
    seek_off = min(44 + 45 * 60 * 16000 * 2, max(44, 44 + round(dur_ms * 16) * 2 - 65536))
    seek_ms = _measure_first_byte(host, port, audio_path, f"bytes={seek_off}-{seek_off + 65535}", 65536)
    pre_open_peak = max(rss0_bytes, _rss_bytes(plat))

    t0 = time.perf_counter()
    with _sample_peak_rss(plat) as mem:
        audio_bytes, wf_bytes = _fetch_audio_and_waveform(host, port, mid)
    open_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    peak_bytes = max(pre_open_peak, mem["peak"])
    rss_end_bytes = mem["end"]
    mb = 1024 * 1024
    out: dict[str, Any] = {
        "meeting_id": mid,
        "duration_ms": dur_ms,
        "first_byte_ms": first_byte_ms,
        "seek_45m_ms": seek_ms,
        "open_audio_waveform_ms": open_ms,
        "audio_bytes": audio_bytes,
        "waveform_bytes": wf_bytes,
        "rss_before_mb": round(rss0_bytes / mb, 2),
        "rss_after_mb": round(rss_end_bytes / mb, 2),
        "peak_rss_mb": round(peak_bytes / mb, 2),
        "rss_delta_mb": round(max(0.0, (rss_end_bytes - rss0_bytes) / mb), 2),
        "peak_rss_delta_mb": round(max(0.0, (peak_bytes - rss0_bytes) / mb), 2),
        "rss_samples": mem["samples"],
    }
    if twice:
        c0, w0 = time.process_time(), time.perf_counter()
        _fetch_audio_and_waveform(host, port, mid)
        out["second_open_cpu_s"] = round(time.process_time() - c0, 3)
        out["second_open_ms"] = round((time.perf_counter() - w0) * 1000.0, 2)
    return out


def probe_gil(host: str, port: int, store: Store) -> dict[str, Any]:
    """Critério 10: parada p99 de thread-sonda (sleep 1 ms) durante áudio + waveform até 1.000 amostras ou 5 s (F6.4 C2)."""
    mid, dur_ms = _pick_audio_meeting(store)
    max_audio_off = max(44, 44 + round(dur_ms * 16) * 2 - 1)
    win_bytes = 60 * 16000 * 2
    n_wins = max(1, (dur_ms // 60_000) or 1)
    stop = threading.Event()
    enough = threading.Event()
    stalls_ms: list[float] = []

    def _ticker() -> None:
        while not stop.is_set():
            t0 = time.perf_counter()
            time.sleep(0.001)
            stalls_ms.append(max(0.0, (time.perf_counter() - t0 - 0.001) * 1000.0))
            if len(stalls_ms) >= GIL_TARGET_SAMPLES:
                enough.set()

    probe_thread = threading.Thread(target=_ticker, daemon=True)
    probe_thread.start()
    rounds = 0
    deadline = time.monotonic() + GIL_MAX_SECONDS
    try:
        while True:
            start_b = 0 if rounds == 0 else min(max_audio_off, 44 + (rounds % n_wins) * win_bytes)
            end_b = min(max_audio_off, start_b + win_bytes + (43 if start_b == 0 else -1))
            _fetch_audio_and_waveform(host, port, mid, byte_range=f"bytes={start_b}-{end_b}", bars=160 + (rounds % 200))
            rounds += 1
            if enough.is_set() or time.monotonic() >= deadline:
                break
    finally:
        stop.set()
        probe_thread.join(timeout=2.0)
    return {
        "meeting_id": mid,
        "rounds": rounds,
        "samples": len(stalls_ms),
        "p50_ms": round(statistics.median(stalls_ms), 2) if stalls_ms else 0.0,
        "p99_ms": round(_percentile(stalls_ms, 99), 2),
        "max_ms": round(max(stalls_ms, default=0.0), 2),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sonda de performance do serviço local (F6.3)")
    ap.add_argument("mode", choices=("http", "routes", "audio", "gil", "all"))
    ap.add_argument("--db", required=True, help="Pasta do banco semeado")
    ap.add_argument("--cold", action="store_true", help="Mede o 1º /api/meetings a frio")
    ap.add_argument("--twice", action="store_true", help="Mede CPU-s na 2ª abertura de áudio + waveform")
    ap.add_argument("--json", action="store_true", help="Imprime saída em JSON")
    args = ap.parse_args(argv)

    with _service_harness(Path(args.db)) as (host, port, store, tracer, plat):
        report: dict[str, Any] = {"mode": args.mode}
        if args.mode in ("routes", "all"):
            report["routes"] = probe_routes(host, port, tracer, cold=args.cold)
        if args.mode in ("http", "all"):
            report["http"] = probe_http(host, port)
        if args.mode in ("audio", "all"):
            report["audio"] = probe_audio(host, port, store, plat, twice=args.twice)
        if args.mode in ("gil", "all"):
            report["gil"] = probe_gil(host, port, store)
    print(json.dumps(report, ensure_ascii=False, indent=2 if not args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
