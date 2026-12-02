"""Sonda go/no-go da casca Tauri v2 (F6 / D-126; F6.3 --sse/--http/--record/--shots): serviço, RAM, CPU, Win32 e quadros.

Uso:
  python scripts/tauri_probe.py
  python scripts/tauri_probe.py --tauri [--runs 5]
  python scripts/tauri_probe.py --sse --http --record 1800 --shots
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import http.client
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterator
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
WDA_EXCLUDEFROMCAPTURE, GWL_EXSTYLE = 0x00000011, -20
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x00000080, 0x08000000
TH32CS_SNAPPROCESS, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_VM_READ, PROCESS_TERMINATE = 0x00000002, 0x1000, 0x0010, 0x0001


def _cleanup_dir(path: Path) -> None:
    for _ in range(20):
        with contextlib.suppress(PermissionError):
            shutil.rmtree(path); return
        time.sleep(0.05)
    shutil.rmtree(path, ignore_errors=True)


def _tauri_binary() -> Path:
    return ROOT / "ui" / "src-tauri" / "target" / "release" / ("listener-meet-ui.exe" if sys.platform == "win32" else "listener-meet-ui")


def _cargo_bin(tool: str) -> str | None:
    if found := shutil.which(tool):
        return found
    return str(cand) if (cand := Path.home() / ".cargo" / "bin" / f"{tool}{'.exe' if sys.platform == 'win32' else ''}").is_file() else None


def _api_json(url: str, token: str, *, method: str = "GET", body: dict[str, Any] | None = None, timeout: float = 5.0) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", **({"Content-Type": "application/json"} if body is not None else {})}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def _percentile(values: list[float], pct: float) -> float:
    return sorted(values)[min(len(values) - 1, max(0, round((pct / 100.0) * (len(values) - 1))))] if values else 0.0


def _close_proc_streams(proc: subprocess.Popen[str]) -> None:
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=3)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()


def probe_service() -> dict[str, object]:
    tmp, service_pid, t0 = Path(tempfile.mkdtemp(prefix="listener-probe-svc-")), None, time.perf_counter()
    proc = subprocess.Popen([sys.executable, "-m", "listener", "--service", "--db", str(tmp), "--port", "0"],  # noqa: S603
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        if proc.stdout is None:
            raise RuntimeError("stdout indisponível")
        handshake = json.loads(proc.stdout.readline().strip())
        boot_ms, url, token = round((time.perf_counter() - t0) * 1000, 1), str(handshake["url"]), str(handshake["token"])
        service_pid = raw if isinstance(raw := handshake.get("pid"), int) else None
        t_api = time.perf_counter(); status = _api_json(f"{url}/api/status", token)
        return {"ok": bool(status.get("ok")), "boot_ms": boot_ms, "status_api_ms": round((time.perf_counter() - t_api) * 1000, 1), "pid": service_pid}
    finally:
        _kill_tauri_tree(proc, service_pid); _cleanup_dir(tmp)


def probe_toolchain() -> dict[str, object]:
    return {"platform": sys.platform, "node": shutil.which("node") is not None, "npm": shutil.which("npm") is not None,
            "cargo": _cargo_bin("cargo") is not None, "rustc": _cargo_bin("rustc") is not None,
            "ui_dist_built": (ROOT / "ui" / "dist" / "index.html").exists(), "tauri_release_built": _tauri_binary().is_file()}


def _k32() -> Any:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k32.OpenProcess.argtypes, k32.OpenProcess.restype = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE
    k32.CloseHandle.argtypes, k32.CloseHandle.restype = (wintypes.HANDLE,), wintypes.BOOL
    return k32


def _win32_tree_pids(root_pid: int) -> set[int]:
    if sys.platform != "win32":
        return {root_pid}

    class _ProcEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    k32 = _k32()
    if (snap := k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)) == wintypes.HANDLE(-1).value:
        return {root_pid}
    children: dict[int, list[int]] = {}
    try:
        entry = _ProcEntry(dwSize=ctypes.sizeof(_ProcEntry)); ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID)); ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    seen, stack = {root_pid}, [root_pid]
    while stack:
        for child in children.get(stack.pop(), ()):
            if child not in seen:
                seen.add(child); stack.append(child)
    return seen


def _win32_proc_metrics(pids: set[int]) -> tuple[int, dict[int, float]]:
    if sys.platform != "win32":
        return 0, {}

    class _MemCounters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    k32, total_ws, cpu_s = _k32(), 0, {}
    for pid in pids:
        if not (h := k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid) or k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)):
            continue
        try:
            pmc = _MemCounters(cb=ctypes.sizeof(_MemCounters))
            if k32.K32GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                total_ws += int(pmc.WorkingSetSize)
            ct, et, kt, ut = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
            if k32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                cpu_s[pid] = (((kt.dwHighDateTime << 32) | kt.dwLowDateTime) + ((ut.dwHighDateTime << 32) | ut.dwLowDateTime)) * 1e-7
        finally:
            k32.CloseHandle(h)
    return total_ws, cpu_s


def _win32_private_ws_bytes(pids: set[int]) -> int | None:
    if sys.platform != "win32" or not pids:
        return None
    cmd = f"$ids = @({','.join(str(int(p)) for p in sorted(pids))}); (Get-CimInstance Win32_PerfRawData_PerfProc_Process -Property IDProcess,WorkingSetPrivate | Where-Object {{ $ids -contains [int]$_.IDProcess }} | Measure-Object -Property WorkingSetPrivate -Sum).Sum"
    for _ in range(2):
        with contextlib.suppress(Exception):
            if out := subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], text=True, timeout=20).strip():  # noqa: S603, S607
                return int(float(out))
        time.sleep(0.2)
    return None


def _u32() -> Any:
    u32: Any = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
    u32.IsWindow.argtypes, u32.IsWindow.restype = (wintypes.HWND,), wintypes.BOOL
    u32.GetWindowDisplayAffinity.argtypes, u32.GetWindowDisplayAffinity.restype = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD)), wintypes.BOOL
    u32.GetWindowLongPtrW.argtypes, u32.GetWindowLongPtrW.restype = (wintypes.HWND, ctypes.c_int), ctypes.c_ssize_t
    u32.GetClientRect.argtypes, u32.GetClientRect.restype = (wintypes.HWND, ctypes.POINTER(wintypes.RECT)), wintypes.BOOL
    u32.ClientToScreen.argtypes, u32.ClientToScreen.restype = (wintypes.HWND, ctypes.POINTER(wintypes.POINT)), wintypes.BOOL
    return u32


def _win32_overlay_flags(hwnd: int | None) -> dict[str, object]:
    if sys.platform != "win32" or not hwnd:
        return {"hwnd": hwnd, "present": False}
    if not (u32 := _u32()).IsWindow(h := wintypes.HWND(hwnd)):
        return {"hwnd": hwnd, "present": False}
    aff = wintypes.DWORD(0); u32.GetWindowDisplayAffinity(h, ctypes.byref(aff)); ex = int(u32.GetWindowLongPtrW(h, GWL_EXSTYLE))
    return {"hwnd": hwnd, "present": True, "exclude_from_capture": int(aff.value) == WDA_EXCLUDEFROMCAPTURE,
            "ws_ex_noactivate": bool(ex & WS_EX_NOACTIVATE), "ws_ex_toolwindow": bool(ex & WS_EX_TOOLWINDOW)}


def _kill_tauri_tree(proc: subprocess.Popen[str], service_pid: int | None) -> None:
    if sys.platform == "win32":
        pids = _win32_tree_pids(proc.pid) | ({int(service_pid)} if service_pid else set())
        with contextlib.suppress(Exception):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=5)  # noqa: S603, S607
        k32 = _k32()
        for pid in pids:
            if h := k32.OpenProcess(PROCESS_TERMINATE, False, int(pid)):
                k32.TerminateProcess(h, 0); k32.CloseHandle(h)
        time.sleep(0.4)
    else:
        if service_pid and service_pid != proc.pid:
            with contextlib.suppress(OSError):
                os.kill(service_pid, signal.SIGTERM)
        proc.terminate()
    _close_proc_streams(proc)


def _read_probe_ready(proc: subprocess.Popen[str], t0: float) -> dict[str, Any]:
    if proc.stdout is None:
        raise RuntimeError("stdout indisponível")
    while time.perf_counter() - t0 < 20.0:
        if not (line := proc.stdout.readline()):
            break
        if (text := line.strip()).startswith("{") and (data := json.loads(text)).get("probe_ready"):
            return data
    raise RuntimeError(f"Tauri não emitiu probe_ready (stderr={(proc.stderr.read() if proc.stderr else '')[:300]})")


def _collect_pids(tauri_pid: int, service_pid: int | None, *, include_service: bool) -> set[int]:
    pids = _win32_tree_pids(tauri_pid)
    return (pids | {service_pid} if include_service else pids - {service_pid}) if service_pid else pids


def _sample_proc_metrics(tauri_pid: int, service_pid: int | None, measure_s: float, *, include_service: bool = True) -> dict[str, Any]:
    time.sleep(3.0); ws_bytes, cpu0 = _win32_proc_metrics(_collect_pids(tauri_pid, service_pid, include_service=include_service))
    t_start = time.perf_counter(); time.sleep(measure_s); dt = max(0.1, time.perf_counter() - t_start)
    pids_end = _collect_pids(tauri_pid, service_pid, include_service=include_service)
    ws_end, cpu1 = _win32_proc_metrics(pids_end); priv_bytes = _win32_private_ws_bytes(pids_end)
    delta_cpu_s = sum(max(0.0, t_end - cpu0.get(pid, t_end)) for pid, t_end in cpu1.items())
    return {"total_ws_mb": round(max(ws_bytes, ws_end) / (1024 * 1024), 1), "process_count": len(pids_end),
            "private_ws_mb": round(priv_bytes / (1024 * 1024), 1) if priv_bytes is not None else None,
            "cpu_pct_1core": round((delta_cpu_s / dt) * 100.0, 2)}


def _bench_status_keepalive(url: str, token: str, count: int = 20) -> list[float]:
    parsed = urlsplit(url)
    conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=5.0)
    samples_ms: list[float] = []
    try:
        for _ in range(count):
            t0 = time.perf_counter(); conn.request("GET", "/api/status", headers={"Authorization": f"Bearer {token}"})
            conn.getresponse().read(); samples_ms.append((time.perf_counter() - t0) * 1000.0)
    finally:
        conn.close()
    return samples_ms


def _measure_sse_and_fetch(url: str, token: str) -> dict[str, Any]:
    """F6.3 (Portão Onda 0 / --sse): lê `sse_subscribers` e latência p95 de `fetch` com as janelas abertas."""
    time.sleep(2.5); stats, samples_ms = _api_json(f"{url}/api/debug/stats", token), _bench_status_keepalive(url, token, 20)
    sse_subs, p95_ms = int(stats.get("sse_subscribers") or 0), round(_percentile(samples_ms, 95), 2)
    return {"sse_subscribers": sse_subs, "sse_pass": sse_subs == 1, "fetch_p50_ms": round(statistics.median(samples_ms), 2), "fetch_p95_ms": p95_ms, "fetch_pass": p95_ms <= 50.0, "debug_stats": stats}


def _measure_http(url: str, token: str) -> dict[str, Any]:
    """F6.3 (1D / Aceite 2): mede a 2ª e a 10ª chamadas `/api/status` em keep-alive (meta Windows <= 10 ms)."""
    samples_ms = _bench_status_keepalive(url, token, 20); call_2, call_10 = round(samples_ms[1], 2), round(samples_ms[9], 2)
    return {"call_2_ms": call_2, "call_10_ms": call_10, "p50_ms": round(statistics.median(samples_ms), 2), "p95_ms": round(_percentile(samples_ms, 95), 2), "http_pass": call_2 <= 10.0 and call_10 <= 10.0}


def _measure_record(url: str, token: str, tauri_pid: int, service_pid: int | None, seconds: int) -> dict[str, Any]:
    """F6.3 (1D / Aceite 25): mede CPU e RAM apenas da casca (WebViews) em gravação de N s com legenda."""
    started, stopped = False, False
    try:
        _api_json(f"{url}/api/recording/start", token, method="POST", body={"live_enabled": True}, timeout=10.0); started = True
        metrics = _sample_proc_metrics(tauri_pid, service_pid, float(max(1, seconds)), include_service=False)
    except Exception as exc:
        return {"recording_started": started, "recording_stopped": stopped, "record_pass": False, "error": str(exc)}
    finally:
        if started:
            with contextlib.suppress(Exception):
                _api_json(f"{url}/api/recording/stop", token, method="POST", body={}, timeout=15.0); stopped = True
    cpu_pct = float(metrics["cpu_pct_1core"])
    return {"record_seconds": seconds, "recording_started": started, "recording_stopped": stopped, "shell_cpu_pct_1core": cpu_pct,
            "shell_cpu_pass": cpu_pct <= 3.0, "shell_private_ws_mb": metrics["private_ws_mb"], "shell_total_ws_mb": metrics["total_ws_mb"],
            "process_count": metrics["process_count"], "record_pass": bool(started and stopped and cpu_pct <= 3.0)}


def _capture_main_shots(hwnd: int | None) -> dict[str, Any]:
    """F6.3 (1D / Aceite 26): captura quadros da janela principal a cada 50 ms no 1º s em tema escuro."""
    if sys.platform != "win32" or not hwnd:
        return {"shots_pass": False, "error": "captura --shots requer Windows e HWND da janela principal"}
    import numpy as np

    from listener.platform.screen_types import ScreenRect
    from listener.platform.win32.screen import Win32Screen

    u32, screen = _u32(), Win32Screen(); screen.use_physical_pixels(); h, t_wait = wintypes.HWND(hwnd), time.perf_counter()
    while time.perf_counter() - t_wait < 5.0 and not u32.IsWindowVisible(h):
        time.sleep(0.01)
    if not u32.IsWindowVisible(h):
        return {"shots_pass": False, "error": "janela principal não ficou visível em 5 s"}
    visible_after_ms, frames, t_start = round((time.perf_counter() - t_wait) * 1000.0, 1), [], time.perf_counter()
    for idx in range(20):
        if (wait := t_start + idx * 0.05 - time.perf_counter()) > 0:
            time.sleep(wait)
        rc, pt = wintypes.RECT(), wintypes.POINT(0, 0); u32.GetClientRect(h, ctypes.byref(rc)); u32.ClientToScreen(h, ctypes.byref(pt))
        if (frame := screen.grab_screen(ScreenRect(int(pt.x), int(pt.y), max(1, int(rc.right - rc.left)), max(1, int(rc.bottom - rc.top))))) is not None:
            arr = np.frombuffer(frame.data, dtype=np.uint8).reshape(-1, 4)
            luma = float(arr[:, 0].mean() * 0.0722 + arr[:, 1].mean() * 0.7152 + arr[:, 2].mean() * 0.2126) / 255.0 * 100.0
            frames.append({"t_ms": round((time.perf_counter() - t_start) * 1000.0, 1), "luma_pct": round(luma, 2)})
    bright = sum(1 for f in frames if f["luma_pct"] > 50.0)
    return {"visible_after_ms": visible_after_ms, "frame_count": len(frames), "bright_frames": bright,
            "max_luma_pct": max((f["luma_pct"] for f in frames), default=0.0), "frames": frames, "shots_pass": bool(frames) and bright == 0}


def _run_tauri_session(exe: Path, db_dir: Path, *, overlays: bool, measure_s: float = 0.0,
                       after_ready: Callable[[str, str, dict[str, Any]], dict[str, Any]] | None = None) -> dict[str, Any]:
    env = {**os.environ, "LISTENER_DB_DIR": str(db_dir), "WEBVIEW2_USER_DATA_FOLDER": str(db_dir / "wv2"),
           "LISTENER_ALLOW_MULTI": "1", "LISTENER_PROBE_PRINT_HANDSHAKE": "1", "LISTENER_PROBE_OVERLAYS": "1" if overlays else "0"}
    t0, service_pid = time.perf_counter(), None
    proc = subprocess.Popen([str(exe)], cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")  # noqa: S603
    try:
        ready = _read_probe_ready(proc, t0); service_pid = raw if isinstance(raw := ready.get("service_pid"), int) else None
        url, token = str(ready["url"]), str(ready["token"])
        out: dict[str, Any] = {"ok": bool(_api_json(f"{url}/api/status", token).get("ok")), "tauri_pid": ready.get("tauri_pid") or proc.pid,
                               "cold_start_ms": round((time.perf_counter() - t0) * 1000, 1), "service_pid": service_pid, "hwnds": ready.get("hwnds") or {}}
        if measure_s > 0:
            out.update(_sample_proc_metrics(int(out["tauri_pid"]), service_pid, measure_s))
            if overlays:
                hwnds = out["hwnds"]; out["overlay_flags"] = {"island": _win32_overlay_flags(hwnds.get("island")), "drawer": _win32_overlay_flags(hwnds.get("drawer"))}
        if after_ready is not None:
            out.update(after_ready(url, token, out))
        return out
    finally:
        _kill_tauri_tree(proc, service_pid)


@contextlib.contextmanager
def _tauri_db(prefix: str, theme: str | None = None) -> Iterator[Path]:
    from listener.store import Store

    db_dir = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        with Store(db_dir) as st:
            st.set_setting("detect.enabled", "False")  # F6.4 (D-138): desliga aviso de reunião na medida
            if theme is not None:
                st.set_setting("ui.theme", theme)
        yield db_dir
    finally:
        _cleanup_dir(db_dir)


def _missing_tauri(exe: Path) -> dict[str, object]:
    return {"ok": False, "error": f"binário Tauri release não encontrado em {exe} (compile com: cargo build --release --features custom-protocol)"}


def _run_mode(prefix: str, pass_keys: tuple[str, ...], after_ready: Callable[[str, str, dict[str, Any]], dict[str, Any]], *,
              overlays: bool, theme: str | None = None) -> dict[str, object]:
    if not (exe := _tauri_binary()).is_file():
        return _missing_tauri(exe)
    with _tauri_db(prefix, theme=theme) as db_dir:
        res = _run_tauri_session(exe, db_dir, overlays=overlays, after_ready=after_ready)
    return {**res, "ok": bool(res.get("ok") and all(res.get(k) for k in pass_keys)), "binary": str(exe)}


def probe_tauri(runs: int = 5) -> dict[str, object]:
    if not (exe := _tauri_binary()).is_file():
        return _missing_tauri(exe)
    with _tauri_db("listener-probe-tauri-db-") as db_dir:
        cold_ms = [float(_run_tauri_session(exe, db_dir, overlays=False)["cold_start_ms"]) for _ in range(max(1, runs))]
        base, with_overlays = _run_tauri_session(exe, db_dir, overlays=False, measure_s=10.0), _run_tauri_session(exe, db_dir, overlays=True, measure_s=10.0)
    median_ms, delta_cpu = round(statistics.median(cold_ms), 1), round(max(0.0, float(with_overlays["cpu_pct_1core"]) - float(base["cpu_pct_1core"])), 2)
    flags = with_overlays.get("overlay_flags") or {}
    flags_ok = all(isinstance(i, dict) and all(i.get(k) is True for k in ("present", "exclude_from_capture", "ws_ex_noactivate", "ws_ex_toolwindow")) for i in flags.values())
    priv_ram = float(base["private_ws_mb"]) if base["private_ws_mb"] is not None else None
    return {"ok": bool(base["ok"] and with_overlays["ok"] and flags_ok), "binary": str(exe), "cold_start_runs_ms": cold_ms,
            "cold_start_median_ms": median_ms, "cold_start_pass": median_ms <= 2000.0, "idle_private_ws_mb": priv_ram,
            "idle_total_ws_mb": base["total_ws_mb"], "idle_process_count": base["process_count"], "idle_ram_pass": (priv_ram <= 220.0) if priv_ram is not None else False,
            "idle_with_overlays_private_ws_mb": with_overlays["private_ws_mb"], "idle_with_overlays_total_ws_mb": with_overlays["total_ws_mb"],
            "workspace_idle_cpu_pct_1core": base["cpu_pct_1core"], "with_overlays_idle_cpu_pct_1core": with_overlays["cpu_pct_1core"],
            "overlay_delta_cpu_pct_1core": delta_cpu, "overlay_cpu_pass": delta_cpu <= 3.0, "overlay_flags": flags, "overlay_flags_pass": flags_ok}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sonda Go/No-Go da F6 (D-126) e F6.3")
    ap.add_argument("--tauri", action="store_true", help="Mede o executável release Tauri v2 (5 aberturas, RAM, overlays e CPU)"); ap.add_argument("--sse", action="store_true", help="Mede `sse_subscribers` e `fetch` p95 com o binário Tauri")
    ap.add_argument("--http", action="store_true", help="Mede 2ª e 10ª `/api/status` em keep-alive com o binário Tauri"); ap.add_argument("--record", type=int, metavar="N", help="Mede CPU e RAM da casca numa gravação de N s com legenda")
    ap.add_argument("--shots", action="store_true", help="Captura quadros da janela principal no 1º s em tema escuro"); ap.add_argument("--runs", type=int, default=5, help="Número de aberturas a frio no modo --tauri (padrão: 5)")
    ap.add_argument("--recovery", action="store_true", help="Mede queda do serviço e religação da casca Tauri em 3 sessões (F6.5, critério 4)")
    args = ap.parse_args(argv)
    checklist = ["cd ui && npx @tauri-apps/cli dev (confirmar abertura <= 2,0 s e Mica no Windows 11)", "Compartilhar tela no Teams e confirmar que island/drawer/toast somem (WDA_EXCLUDEFROMCAPTURE)",
                 "Clicar nos botões da Ilha e do Drawer durante a chamada sem tirar o foco do Teams (WS_EX_NOACTIVATE)", "Medir CPU/RAM durante gravação com --live e --screen (teto: <= 3 % de um núcleo para os overlays)"]
    report: dict[str, Any] = {"toolchain": probe_toolchain(), "service": probe_service(), "windows_checklist": checklist}
    enabled: list[tuple[str, bool, Callable[[], dict[str, object]]]] = [
        ("tauri", args.tauri, lambda: probe_tauri(runs=args.runs)),
        ("sse", args.sse, lambda: _run_mode("listener-probe-sse-db-", ("sse_pass", "fetch_pass"), lambda u, t, _o: _measure_sse_and_fetch(u, t), overlays=True)),
        ("http", args.http, lambda: _run_mode("listener-probe-http-db-", ("http_pass",), lambda u, t, _o: _measure_http(u, t), overlays=False)),
        ("record", args.record is not None, lambda: _run_mode("listener-probe-rec-db-", ("record_pass",), lambda u, t, o: _measure_record(u, t, int(o["tauri_pid"]), o["service_pid"], max(1, int(args.record))), overlays=True)),
        ("shots", args.shots, lambda: _run_mode("listener-probe-shots-db-", ("shots_pass",), lambda _u, _t, o: _capture_main_shots(o["hwnds"].get("main")), overlays=False, theme="dark"))]
    if args.recovery:
        from scripts.tauri_recovery_probe import probe_recovery
        enabled.append(("recovery", True, lambda: probe_recovery(runs=3)))
    report.update({name: fn() for name, active, fn in enabled if active})
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(bool(report[k].get("ok")) for k in report if k not in ("toolchain", "windows_checklist")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
