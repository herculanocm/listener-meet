"""Helpers de medição da sonda F6.6: CPU do processo do serviço (`--cpu N`) e critério 3 via `--check` (D-149)."""
from __future__ import annotations

import contextlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import listener  # noqa: E402
from listener.__main__ import meeting_report  # noqa: E402
from listener.store import Store  # noqa: E402
from scripts import tauri_probe as tp  # noqa: E402

CPU_SETTLE_S = 3.0
CRITERIO_3_LOST_LIMIT_MS = 2_000.0
CRITERIO_3_BACK_LIMIT_MS = 10_000.0
CRITERIO_3_GAP_LIMIT_MS = 1_000


def build_static_inventory() -> dict[str, Any]:
    """Fatos do Escopo e mapa das guardas de thread principal em `listener/platform/` e chamadores de `listener/service/`."""
    return {
        "escopo_facts": [
            {"fact": "Antes da F6.6, Recorder.check_devices só era chamado no controller legado e em __main__.py (--selftest), nunca em listener/service/",
             "refs": ["listener/ui/controller.py:1119 (histórico pré-W3)", "listener/__main__.py:80", "listener/capture/reopen.py:145",
                      "listener/service/runtime.py:342-355"]},
            {"fact": "refresh_audio_devices e audio_endpoints recusam fora da thread principal",
             "refs": ["listener/platform/win32/platform.py:348-349", "listener/platform/win32/platform.py:378-380"]},
            {"fact": "No serviço, a thread principal fica presa em server.serve_forever(); rotas rodam em threads do ThreadingHTTPServer",
             "refs": ["listener/service/server.py:91", "listener/service/server.py:379"]},
        ],
        "main_thread_guards": [
            {"file_line": "listener/platform/common/portaudio.py:43", "symbol": "portaudio.restart", "returns_off_main": False},
            {"file_line": "listener/platform/win32/output.py:115", "symbol": "Win32Output.remember_wasapi_ids", "returns_off_main": None},
            {"file_line": "listener/platform/win32/platform.py:348", "symbol": "Win32Platform.refresh_audio_devices", "returns_off_main": False},
            {"file_line": "listener/platform/win32/platform.py:378", "symbol": "Win32Platform.audio_endpoints", "returns_off_main": None},
        ],
        "service_callers": [
            {"caller": "listener/service/devices_api.py:18", "calls": "platform.list_input_devices -> refresh_audio_devices"},
            {"caller": "listener/service/devices_api.py:19", "calls": "platform.default_input_device -> list_input_devices -> refresh_audio_devices"},
            {"caller": "listener/service/devices_api.py:20", "calls": "platform.audio_endpoints"},
            {"caller": "listener/service/devices_api.py:39-43", "calls": "platform.default_input_device / list_input_devices -> refresh_audio_devices"},
            {"caller": "listener/service/devices_api.py:82", "calls": "platform.open_system_loopback -> audio_endpoints"},
            {"caller": "listener/service/devices_api.py:134", "calls": "rec.switch_mic -> _reread -> refresh_audio_devices"},
            {"caller": "listener/service/devices_api.py:144", "calls": "platform.audio_endpoints"},
            {"caller": "listener/service/devices_api.py:154", "calls": "rec.switch_source -> open_system_loopback -> audio_endpoints"},
            {"caller": "listener/service/runtime.py:204", "calls": "rec.start -> open_mic / open_system_loopback -> audio_endpoints"},
        ],
    }


def probe_worker_thread_guards() -> dict[str, Any]:
    """Confirma em processo real quais guardas de `Win32Platform` recusam quando chamadas fora da thread principal."""
    if sys.platform != "win32":
        return {"supported": False}
    from listener.platform.common import portaudio
    from listener.platform.win32.platform import Win32Platform

    plat = Win32Platform()
    res: dict[str, Any] = {"supported": True}

    def _run() -> None:
        res["refresh_audio_devices_off_main"] = plat.refresh_audio_devices()
        res["audio_endpoints_off_main_is_none"] = plat.audio_endpoints() is None
        res["portaudio_restart_off_main"] = portaudio.restart()
        res["audio_devices_changed_off_main"] = plat.audio_devices_changed()

    t = threading.Thread(target=_run, name="f66-guard-probe")
    t.start()
    t.join(timeout=10.0)
    return res


def _channel_events(events: list[dict[str, Any]], channel: str, kind: str) -> list[int]:
    return [int(ev["t_ms"]) for ev in events if ev.get("type") == kind and ev.get("channel") == channel and ev.get("t_ms") is not None]


def summarize_criterion3(
    db_dir: Path,
    meeting_id: int,
    events: list[dict[str, Any]],
    unplug_mark_ms: float | None,
    replug_mark_ms: float | None,
) -> dict[str, Any]:
    """Calcula tempos de `device_lost`/`device_back` e maior buraco do canal L pela regra do `--check`."""
    with Store.open_readonly(db_dir) as st:
        rep = meeting_report(st, meeting_id)
    l_ch = (rep.get("channels") or {}).get("L") or {}
    issues = list(l_ch.get("continuity_issues") or [])
    max_gap_l_ms = max((int(i["delta_ms"]) for i in issues if int(i.get("delta_ms", 0)) > 0), default=0)

    lost_ts = _channel_events(events, "L", "device_lost")
    back_ts = _channel_events(events, "L", "device_back")
    lost_t = next((t for t in lost_ts if unplug_mark_ms is None or t >= unplug_mark_ms - 5_000), lost_ts[0] if lost_ts else None)
    back_t = next((t for t in back_ts if lost_t is None or t >= lost_t), None)
    unplug_to_lost = round(lost_t - unplug_mark_ms, 1) if lost_t is not None and unplug_mark_ms is not None else None
    replug_to_back = round(back_t - replug_mark_ms, 1) if back_t is not None and replug_mark_ms is not None else None
    passed = bool(
        unplug_to_lost is not None and 0.0 <= unplug_to_lost <= CRITERIO_3_LOST_LIMIT_MS
        and replug_to_back is not None and 0.0 <= replug_to_back <= CRITERIO_3_BACK_LIMIT_MS
        and max_gap_l_ms <= CRITERIO_3_GAP_LIMIT_MS
    )
    return {
        "unplug_mark_ms": unplug_mark_ms,
        "replug_mark_ms": replug_mark_ms,
        "device_lost_l_t_ms": lost_t,
        "device_back_l_t_ms": back_t,
        "unplug_to_device_lost_ms": unplug_to_lost,
        "replug_to_device_back_ms": replug_to_back,
        "check_duration_ms": rep.get("duration_ms"),
        "check_l_chunks": l_ch.get("chunks"),
        "check_l_covered_ms": l_ch.get("covered_ms"),
        "check_l_gap_ms": l_ch.get("gap_ms"),
        "check_l_continuity_issues_count": len(issues),
        "check_l_max_gap_ms": max_gap_l_ms,
        "criterio_3_pass": passed,
    }


def _measure_service_cpu(service_pid: int, measure_s: float) -> tuple[float, float, float, int, int]:
    time.sleep(CPU_SETTLE_S)
    ws0, cpu0 = tp._win32_proc_metrics({service_pid})
    t0 = time.perf_counter()
    time.sleep(measure_s)
    dt = max(0.1, time.perf_counter() - t0)
    ws1, cpu1 = tp._win32_proc_metrics({service_pid})
    delta_cpu_s = max(0.0, cpu1.get(service_pid, 0.0) - cpu0.get(service_pid, 0.0))
    pct = round((delta_cpu_s / dt) * 100.0, 3)
    return round(dt, 2), round(delta_cpu_s, 4), pct, ws0, ws1


def run_cpu_probe(
    seconds: float,
    start_fn: Callable[[Path], tuple[subprocess.Popen[str], str, str, int | None]],
    stop_fn: Callable[[subprocess.Popen[str], str, str, int | None], None],
    api_fn: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """Critério 7 (F6.6, D-149): grava `seconds` s sem legenda ao vivo e mede a CPU só do processo do serviço."""
    db_dir = Path(tempfile.mkdtemp(prefix="lm-probe-f66-cpu-"))
    proc: subprocess.Popen[str] | None = None
    url, token, service_pid = "", "", None
    try:
        proc, url, token, service_pid = start_fn(db_dir)
        if not service_pid:
            raise RuntimeError("handshake do serviço não trouxe pid válido")
        started = api_fn(
            f"{url}/api/recording/start", token, method="POST",
            body={"source_kind": "system", "live_enabled": False, "title": "sonda-f66-cpu"},
        )
        mid = int(started["meeting_id"])
        try:
            dt, delta_cpu_s, pct, ws0, ws1 = _measure_service_cpu(service_pid, max(1.0, float(seconds)))
        finally:
            with contextlib.suppress(Exception):
                api_fn(f"{url}/api/recording/stop", token, method="POST", body={}, timeout=20.0)
        return {
            "ok": True,
            "platform": sys.platform,
            "mode": "cpu",
            "version": listener.__version__,
            "tree": Path(listener.__file__).resolve().parents[1].name,
            "meeting_id": mid,
            "service_pid": service_pid,
            "settle_s": CPU_SETTLE_S,
            "measure_s": float(seconds),
            "elapsed_s": dt,
            "delta_cpu_s": delta_cpu_s,
            "cpu_pct_1core": pct,
            "ws_mb_start": round(ws0 / (1024 * 1024), 1),
            "ws_mb_end": round(ws1 / (1024 * 1024), 1),
        }
    finally:
        if proc is not None:
            stop_fn(proc, url, token, service_pid)
        shutil.rmtree(db_dir, ignore_errors=True)
