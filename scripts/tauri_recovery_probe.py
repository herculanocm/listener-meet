"""Sonda de queda e retomada da casca Tauri v2 (F6.5, critério 4).

Derruba o `service_pid` real do handshake (não só o lançador do venv), acompanha a linha
`probe_service` emitida pela vigia no stdout da casca e mede o tempo até HTTP 200 em
`/api/status` e até `sse_subscribers == 1` em `/api/debug/stats` no processo novo.
"""
from __future__ import annotations

import contextlib
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from scripts import tauri_probe as tp

RECOVERY_LIMIT_MS = 10_000.0
ORPHAN_EXIT_LIMIT_MS = 30_000.0
POLL_STEP_S = 0.05
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000


def _start_stdout_reader(proc: subprocess.Popen[str]) -> queue.Queue[dict[str, Any] | None]:
    stream = proc.stdout
    if stream is None:
        raise RuntimeError("stdout indisponível")
    out_q: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def _pump() -> None:
        try:
            for line in stream:
                text = line.strip()
                if not text.startswith("{"):
                    continue
                with contextlib.suppress(json.JSONDecodeError):
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        out_q.put(parsed)
        finally:
            out_q.put(None)

    threading.Thread(target=_pump, name="tauri-probe-stdout", daemon=True).start()
    return out_q


def _wait_probe_event(q: queue.Queue[dict[str, Any] | None], key: str, timeout_s: float) -> dict[str, Any]:
    deadline = time.perf_counter() + timeout_s
    while True:
        rem = deadline - time.perf_counter()
        if rem <= 0:
            raise TimeoutError(f"tempo esgotado aguardando {key} da casca Tauri ({timeout_s:.0f} s)")
        try:
            item = q.get(timeout=min(rem, 0.5))
        except queue.Empty:
            continue
        if item is None:
            raise RuntimeError(f"stdout da casca fechou antes de {key}")
        if item.get(key) is True:
            return item


def _terminate_pid(pid: int) -> None:
    if pid <= 0:
        return
    if sys.platform == "win32":
        k32 = tp._k32()
        if h := k32.OpenProcess(tp.PROCESS_TERMINATE, False, int(pid)):
            try:
                k32.TerminateProcess(h, 1)
            finally:
                k32.CloseHandle(h)
        return
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)


def _find_db_stray_pids(db_dir: Path) -> list[int]:
    if sys.platform != "win32":
        return []
    tag = db_dir.name.replace("'", "''")
    cmd = (
        f"@(Get-CimInstance Win32_Process -Filter \"CommandLine LIKE '%{tag}%'\" "
        "| Where-Object { $_.ProcessId -ne $PID } | Select-Object -ExpandProperty ProcessId) "
        "| ConvertTo-Json -Compress"
    )
    with contextlib.suppress(Exception):
        raw = subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], text=True, timeout=15).strip()  # noqa: S603, S607
        if raw and raw != "null":
            data = json.loads(raw)
            return [int(p) for p in (data if isinstance(data, list) else [data]) if int(p) > 0]
    return []


def _wait_status_and_sse(url: str, token: str, t_ref: float, timeout_s: float) -> tuple[float, float, int]:
    deadline = t_ref + timeout_s
    status_ms: float | None = None
    while time.perf_counter() < deadline:
        with contextlib.suppress(Exception):
            st = tp._api_json(f"{url}/api/status", token, timeout=2.0)
            if st.get("ok"):
                status_ms = round((time.perf_counter() - t_ref) * 1000.0, 1)
                break
        time.sleep(POLL_STEP_S)
    if status_ms is None:
        raise TimeoutError(f"/api/status não respondeu 200 em {timeout_s:.0f} s")

    last_subs = 0
    while time.perf_counter() < deadline:
        with contextlib.suppress(Exception):
            stats = tp._api_json(f"{url}/api/debug/stats", token, timeout=2.0)
            last_subs = int(stats.get("sse_subscribers") or 0)
            if last_subs == 1:
                return status_ms, round((time.perf_counter() - t_ref) * 1000.0, 1), last_subs
        time.sleep(POLL_STEP_S)
    return status_ms, round((time.perf_counter() - t_ref) * 1000.0, 1), last_subs


def _cleanup_session(proc: subprocess.Popen[str], last_pid: int | None, service_pids: set[int], db_dir: Path) -> list[int]:
    tp._kill_tauri_tree(proc, last_pid)
    for pid in sorted(service_pids):
        _terminate_pid(pid)
    deadline = time.perf_counter() + 3.0
    stray = _find_db_stray_pids(db_dir)
    while stray and time.perf_counter() < deadline:
        time.sleep(0.1)
        stray = _find_db_stray_pids(db_dir)
    return stray


def _session_env(db_dir: Path) -> dict[str, str]:
    return {
        **os.environ,
        "LISTENER_DB_DIR": str(db_dir),
        "WEBVIEW2_USER_DATA_FOLDER": str(db_dir / "wv2"),
        "LISTENER_ALLOW_MULTI": "1",
        "LISTENER_PROBE_PRINT_HANDSHAKE": "1",
        "LISTENER_PROBE_OVERLAYS": "0",
    }


def _run_recovery_session(exe: Path, run_idx: int) -> dict[str, Any]:
    with tp._tauri_db("listener-probe-recovery-db-") as db_dir:
        proc = subprocess.Popen(  # noqa: S603
            [str(exe)], cwd=str(tp.ROOT), env=_session_env(db_dir),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        service_pids: set[int] = set()
        last_pid: int | None = None
        try:
            q = _start_stdout_reader(proc)
            ready = _wait_probe_event(q, "probe_ready", 20.0)
            url1, tok1, pid1 = str(ready["url"]), str(ready["token"]), int(ready["service_pid"])
            last_pid = pid1
            service_pids.add(pid1)
            _, _, init_subs = _wait_status_and_sse(url1, tok1, time.perf_counter(), 15.0)
            if init_subs != 1:
                raise RuntimeError(f"WebView não conectou SSE antes da queda (sse_subscribers={init_subs})")
            t_kill = time.perf_counter()
            _terminate_pid(pid1)
            restarted = _wait_probe_event(q, "probe_service", 15.0)
            handshake_ms = round((time.perf_counter() - t_kill) * 1000.0, 1)
            url2, tok2, pid2 = str(restarted["url"]), str(restarted["token"]), int(restarted["service_pid"])
            last_pid = pid2
            service_pids.add(pid2)
            status_ms, sse_ms, sse_subs = _wait_status_and_sse(url2, tok2, t_kill, 15.0)
            out: dict[str, Any] = {
                "run": run_idx, "restart_handshake_ms": handshake_ms, "status_200_ms": status_ms,
                "sse_reconnect_ms": sse_ms, "sse_subscribers": sse_subs,
                "url_changed": url2 != url1, "token_changed": tok2 != tok1, "pid_changed": pid2 != pid1,
                "status_pass": status_ms <= RECOVERY_LIMIT_MS, "sse_pass": sse_subs == 1 and sse_ms <= RECOVERY_LIMIT_MS,
            }
        finally:
            stray = _cleanup_session(proc, last_pid, service_pids, db_dir)
        out["stray_pids_after"] = stray
        out["stray_pass"] = len(stray) == 0
        out["ok"] = bool(out["status_pass"] and out["sse_pass"] and out["stray_pass"] and out["token_changed"] and out["pid_changed"])
        return out


def _wait_pid_dead(pid: int, timeout_s: float) -> bool:
    if pid <= 0:
        return True
    deadline = time.perf_counter() + timeout_s
    if sys.platform == "win32":
        k32 = tp._k32()
        handle = k32.OpenProcess(SYNCHRONIZE, False, int(pid))
        if not handle:
            return True
        try:
            wait_ms = max(1, int(timeout_s * 1000))
            return int(k32.WaitForSingleObject(handle, wait_ms)) == WAIT_OBJECT_0
        finally:
            k32.CloseHandle(handle)
    while time.perf_counter() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(POLL_STEP_S)
    return False


def _probe_reopen_same_db(db_dir: Path, t_kill: float) -> tuple[bool, float, int | None]:
    """Sobe um `--service` novo na mesma pasta após a morte da casca e confere HTTP 200 sem código 75 (critério 14)."""
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "listener", "--service", "--db", str(db_dir), "--port", "0"],
        cwd=str(tp.ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )
    new_pid: int | None = None
    try:
        q = _start_stdout_reader(proc)
        deadline = time.perf_counter() + 15.0
        handshake: dict[str, Any] | None = None
        while time.perf_counter() < deadline:
            try:
                item = q.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            if "url" in item and "token" in item:
                handshake = item
                break
        if handshake is None:
            rc = proc.wait(timeout=3.0)
            return False, round((time.perf_counter() - t_kill) * 1000.0, 1), int(rc)
        url, tok = str(handshake["url"]), str(handshake["token"])
        new_pid = int(handshake["pid"]) if isinstance(handshake.get("pid"), int) else None
        st = tp._api_json(f"{url}/api/status", tok, timeout=5.0)
        reopen_ms = round((time.perf_counter() - t_kill) * 1000.0, 1)
        with contextlib.suppress(Exception):
            tp._api_json(f"{url}/api/app/shutdown", tok, method="POST", body={}, timeout=3.0)
        return bool(st.get("ok")), reopen_ms, 0
    finally:
        tp._kill_tauri_tree(proc, new_pid)


def _run_parent_death_session(exe: Path) -> dict[str, Any]:
    """Critério 14 (F6.5, E): derruba só o processo da casca (não a árvore), mede a saída do serviço e reabertura sem 75."""
    with tp._tauri_db("listener-probe-orphan-db-") as db_dir:
        proc = subprocess.Popen(  # noqa: S603
            [str(exe)], cwd=str(tp.ROOT), env=_session_env(db_dir),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        service_pids: set[int] = set()
        last_pid: int | None = None
        try:
            q = _start_stdout_reader(proc)
            ready = _wait_probe_event(q, "probe_ready", 20.0)
            url1, tok1 = str(ready["url"]), str(ready["token"])
            pid1 = int(ready["service_pid"])
            tauri_pid = int(ready.get("tauri_pid") or proc.pid)
            last_pid = pid1
            service_pids.add(pid1)
            _, _, init_subs = _wait_status_and_sse(url1, tok1, time.perf_counter(), 15.0)
            if init_subs != 1:
                raise RuntimeError(f"WebView não conectou SSE antes da queda da casca (sse_subscribers={init_subs})")
            t_kill = time.perf_counter()
            # Derruba SOMENTE o processo da casca, nunca a árvore nem o serviço.
            _terminate_pid(tauri_pid)
            service_exited = _wait_pid_dead(pid1, ORPHAN_EXIT_LIMIT_MS / 1000.0)
            service_exit_ms = round((time.perf_counter() - t_kill) * 1000.0, 1)
            reopen_ok, reopen_ms, reopen_rc = _probe_reopen_same_db(db_dir, t_kill) if service_exited else (False, service_exit_ms, None)
            out: dict[str, Any] = {
                "service_exited": service_exited,
                "service_exit_ms": service_exit_ms,
                "reopen_ok": reopen_ok,
                "reopen_exit_code": reopen_rc,
                "reopen_service_ms": reopen_ms,
                "parent_death_pass": bool(service_exited and reopen_ok and reopen_ms <= ORPHAN_EXIT_LIMIT_MS),
            }
        finally:
            stray = _cleanup_session(proc, last_pid, service_pids, db_dir)
        out["stray_pids_after"] = stray
        out["stray_pass"] = len(stray) == 0
        out["ok"] = bool(out["parent_death_pass"] and out["stray_pass"])
        return out


def probe_recovery(runs: int = 3) -> dict[str, object]:
    """Executa `runs` sessões da casca (critério 4) e 1 sessão de morte da casca (critério 14)."""
    if not (exe := tp._tauri_binary()).is_file():
        return tp._missing_tauri(exe)
    sessions = [_run_recovery_session(exe, idx + 1) for idx in range(max(1, runs))]
    parent_death = _run_parent_death_session(exe)
    max_status = max(float(s["status_200_ms"]) for s in sessions)
    max_sse = max(float(s["sse_reconnect_ms"]) for s in sessions)
    max_stray = max([len(s["stray_pids_after"]) for s in sessions] + [len(parent_death["stray_pids_after"])])
    return {
        "ok": all(bool(s["ok"]) for s in sessions) and bool(parent_death["ok"]),
        "runs_count": len(sessions),
        "max_status_200_ms": max_status,
        "max_sse_reconnect_ms": max_sse,
        "max_stray_pids": max_stray,
        "status_pass": max_status <= RECOVERY_LIMIT_MS,
        "sse_pass": all(bool(s["sse_pass"]) for s in sessions),
        "stray_pass": max_stray == 0,
        "runs": sessions,
        "parent_death": parent_death,
    }
