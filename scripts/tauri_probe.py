"""Sonda de go/no-go da interface Tauri v2 (F6 / D-126; F6.3 --sse): serviço local, abertura a frio, RAM, CPU, Win32 e SSE.

Uso:
  python scripts/tauri_probe.py
  python scripts/tauri_probe.py --tauri [--runs 5]
  python scripts/tauri_probe.py --sse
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
            shutil.rmtree(path)
            return
        time.sleep(0.05)
    shutil.rmtree(path, ignore_errors=True)


def _tauri_binary() -> Path:
    name = "listener-meet-ui.exe" if sys.platform == "win32" else "listener-meet-ui"
    return ROOT / "ui" / "src-tauri" / "target" / "release" / name


def _cargo_bin(tool: str) -> str | None:
    if found := shutil.which(tool):
        return found
    ext = ".exe" if sys.platform == "win32" else ""
    cand = Path.home() / ".cargo" / "bin" / f"{tool}{ext}"
    return str(cand) if cand.is_file() else None


def _get_json(url: str, token: str, timeout: float = 5.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


def _close_proc_streams(proc: subprocess.Popen[str]) -> None:
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=3)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()


def probe_service() -> dict[str, object]:
    tmp = Path(tempfile.mkdtemp(prefix="listener-probe-svc-"))
    service_pid: int | None = None
    t0 = time.perf_counter()
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "listener", "--service", "--db", str(tmp), "--port", "0"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )
    try:
        if proc.stdout is None:
            raise RuntimeError("stdout indisponível")
        handshake = json.loads(proc.stdout.readline().strip())
        boot_ms = round((time.perf_counter() - t0) * 1000, 1)
        url, token = str(handshake["url"]), str(handshake["token"])
        raw_pid = handshake.get("pid")
        service_pid = raw_pid if isinstance(raw_pid, int) else None
        t_api = time.perf_counter()
        status = _get_json(f"{url}/api/status", token)
        api_ms = round((time.perf_counter() - t_api) * 1000, 1)
        return {"ok": bool(status.get("ok")), "boot_ms": boot_ms, "status_api_ms": api_ms, "pid": service_pid}
    finally:
        if service_pid is not None and service_pid != proc.pid:
            with contextlib.suppress(OSError):
                os.kill(service_pid, signal.SIGTERM)
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=3)
        if proc.poll() is None:
            proc.kill()
        _close_proc_streams(proc)
        _cleanup_dir(tmp)


def probe_toolchain() -> dict[str, object]:
    return {
        "platform": sys.platform, "node": shutil.which("node") is not None, "npm": shutil.which("npm") is not None,
        "cargo": _cargo_bin("cargo") is not None, "rustc": _cargo_bin("rustc") is not None,
        "ui_dist_built": (ROOT / "ui" / "dist" / "index.html").exists(), "tauri_release_built": _tauri_binary().is_file(),
    }


def _win32_tree_pids(root_pid: int) -> set[int]:
    if sys.platform != "win32":
        return {root_pid}

    class _ProcEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value:
        return {root_pid}
    children: dict[int, list[int]] = {}
    try:
        entry = _ProcEntry(dwSize=ctypes.sizeof(_ProcEntry))
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    seen, stack = {root_pid}, [root_pid]
    while stack:
        for child in children.get(stack.pop(), ()):
            if child not in seen:
                seen.add(child)
                stack.append(child)
    return seen


def _win32_proc_metrics(pids: set[int]) -> tuple[int, dict[int, float]]:
    if sys.platform != "win32":
        return 0, {}

    class _MemCounters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes, k32.OpenProcess.restype = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE
    k32.CloseHandle.argtypes, k32.CloseHandle.restype = (wintypes.HANDLE,), wintypes.BOOL
    total_ws, cpu_s = 0, {}
    for pid in pids:
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid) or k32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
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
    id_list = ",".join(str(int(p)) for p in sorted(pids))
    cmd = (f"$ids = @({id_list}); (Get-CimInstance Win32_PerfRawData_PerfProc_Process -Property IDProcess,WorkingSetPrivate "
           "| Where-Object { $ids -contains [int]$_.IDProcess } | Measure-Object -Property WorkingSetPrivate -Sum).Sum")
    for _ in range(2):
        try:
            out = subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], text=True, timeout=20).strip()  # noqa: S603, S607
            if out:
                return int(float(out))
        except Exception:
            time.sleep(0.2)
    return None


def _win32_overlay_flags(hwnd: int | None) -> dict[str, object]:
    if sys.platform != "win32" or not hwnd:
        return {"hwnd": hwnd, "present": False}
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.IsWindow.argtypes, u32.IsWindow.restype = (wintypes.HWND,), wintypes.BOOL
    u32.GetWindowDisplayAffinity.argtypes, u32.GetWindowDisplayAffinity.restype = (
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)), wintypes.BOOL
    u32.GetWindowLongPtrW.argtypes, u32.GetWindowLongPtrW.restype = (wintypes.HWND, ctypes.c_int), ctypes.c_ssize_t
    h = wintypes.HWND(hwnd)
    if not u32.IsWindow(h):
        return {"hwnd": hwnd, "present": False}
    aff = wintypes.DWORD(0)
    u32.GetWindowDisplayAffinity(h, ctypes.byref(aff))
    ex = int(u32.GetWindowLongPtrW(h, GWL_EXSTYLE))
    return {"hwnd": hwnd, "present": True, "exclude_from_capture": int(aff.value) == WDA_EXCLUDEFROMCAPTURE,
            "ws_ex_noactivate": bool(ex & WS_EX_NOACTIVATE), "ws_ex_toolwindow": bool(ex & WS_EX_TOOLWINDOW)}


def _kill_tauri_tree(proc: subprocess.Popen[str], service_pid: int | None) -> None:
    if sys.platform == "win32":
        pids = _win32_tree_pids(proc.pid) | ({int(service_pid)} if service_pid else set())
        with contextlib.suppress(Exception):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],  # noqa: S603, S607
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=5)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes, k32.OpenProcess.restype = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE
        for pid in pids:
            if h := k32.OpenProcess(PROCESS_TERMINATE, False, int(pid)):
                k32.TerminateProcess(h, 0)
                k32.CloseHandle(h)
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
    err = proc.stderr.read() if proc.stderr else ""
    raise RuntimeError(f"Tauri não emitiu probe_ready (stderr={err[:300]})")


def _sample_proc_metrics(tauri_pid: int, service_pid: int | None, measure_s: float) -> dict[str, Any]:
    time.sleep(3.0)
    ws_bytes, cpu0 = _win32_proc_metrics(_win32_tree_pids(tauri_pid) | ({service_pid} if service_pid else set()))
    t_start = time.perf_counter()
    time.sleep(measure_s)
    dt = max(0.1, time.perf_counter() - t_start)
    pids_end = _win32_tree_pids(tauri_pid) | ({service_pid} if service_pid else set())
    ws_end, cpu1 = _win32_proc_metrics(pids_end)
    priv_bytes = _win32_private_ws_bytes(pids_end)
    delta_cpu_s = sum(max(0.0, t_end - cpu0.get(pid, t_end)) for pid, t_end in cpu1.items())
    return {
        "total_ws_mb": round(max(ws_bytes, ws_end) / (1024 * 1024), 1),
        "private_ws_mb": round(priv_bytes / (1024 * 1024), 1) if priv_bytes is not None else None,
        "process_count": len(pids_end), "cpu_pct_1core": round((delta_cpu_s / dt) * 100.0, 2),
    }


def _run_tauri_session(exe: Path, db_dir: Path, *, overlays: bool, measure_s: float = 0.0,
                       sse_check: bool = False) -> dict[str, Any]:
    env = {**os.environ, "LISTENER_DB_DIR": str(db_dir), "WEBVIEW2_USER_DATA_FOLDER": str(db_dir / "wv2"),
           "LISTENER_ALLOW_MULTI": "1", "LISTENER_PROBE_PRINT_HANDSHAKE": "1", "LISTENER_PROBE_OVERLAYS": "1" if overlays else "0"}
    t0 = time.perf_counter()
    proc = subprocess.Popen([str(exe)], cwd=str(ROOT), env=env, stdout=subprocess.PIPE,  # noqa: S603
                            stderr=subprocess.PIPE, text=True, encoding="utf-8")
    service_pid: int | None = None
    try:
        ready = _read_probe_ready(proc, t0)
        raw_spid = ready.get("service_pid")
        service_pid = raw_spid if isinstance(raw_spid, int) else None
        url, token = str(ready["url"]), str(ready["token"])
        status = _get_json(f"{url}/api/status", token)
        out: dict[str, Any] = {
            "ok": bool(status.get("ok")), "cold_start_ms": round((time.perf_counter() - t0) * 1000, 1),
            "tauri_pid": ready.get("tauri_pid") or proc.pid, "service_pid": service_pid, "hwnds": ready.get("hwnds") or {},
        }
        if measure_s > 0:
            out.update(_sample_proc_metrics(int(out["tauri_pid"]), service_pid, measure_s))
            if overlays:
                hwnds = out["hwnds"]
                out["overlay_flags"] = {"island": _win32_overlay_flags(hwnds.get("island")),
                                        "drawer": _win32_overlay_flags(hwnds.get("drawer"))}
        if sse_check:
            out.update(_measure_sse_and_fetch(url, token))
        return out
    finally:
        _kill_tauri_tree(proc, service_pid)


def _measure_sse_and_fetch(url: str, token: str) -> dict[str, Any]:
    """F6.3 (Portão Onda 0 / --sse): lê `sse_subscribers` e latência p95 de `fetch` com as janelas abertas."""
    time.sleep(2.5)
    stats = _get_json(f"{url}/api/debug/stats", token)
    parsed = urlsplit(url)
    conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=5.0)
    samples_ms: list[float] = []
    try:
        for _ in range(20):
            t0 = time.perf_counter()
            conn.request("GET", "/api/status", headers={"Authorization": f"Bearer {token}"})
            conn.getresponse().read()
            samples_ms.append((time.perf_counter() - t0) * 1000.0)
    finally:
        conn.close()
    sse_subs, p95_ms = int(stats.get("sse_subscribers") or 0), round(_percentile(samples_ms, 95), 2)
    return {"sse_subscribers": sse_subs, "sse_pass": sse_subs == 1, "fetch_p50_ms": round(statistics.median(samples_ms), 2),
            "fetch_p95_ms": p95_ms, "fetch_pass": p95_ms <= 50.0, "debug_stats": stats}


def _missing_tauri(exe: Path) -> dict[str, object]:
    return {"ok": False, "error": f"binário Tauri release não encontrado em {exe} (compile com: cargo build --release --features custom-protocol)"}


def probe_tauri(runs: int = 5) -> dict[str, object]:
    exe = _tauri_binary()
    if not exe.is_file():
        return _missing_tauri(exe)
    from listener.store import Store

    db_dir = Path(tempfile.mkdtemp(prefix="listener-probe-tauri-db-"))
    try:
        with Store(db_dir):
            pass
        cold_ms = [float(_run_tauri_session(exe, db_dir, overlays=False)["cold_start_ms"]) for _ in range(max(1, runs))]
        base = _run_tauri_session(exe, db_dir, overlays=False, measure_s=10.0)
        with_overlays = _run_tauri_session(exe, db_dir, overlays=True, measure_s=10.0)
    finally:
        _cleanup_dir(db_dir)
    median_ms = round(statistics.median(cold_ms), 1)
    delta_cpu = round(max(0.0, float(with_overlays["cpu_pct_1core"]) - float(base["cpu_pct_1core"])), 2)
    flags = with_overlays.get("overlay_flags") or {}
    flags_ok = all(isinstance(i, dict) and all(i.get(k) is True for k in (
        "present", "exclude_from_capture", "ws_ex_noactivate", "ws_ex_toolwindow")) for i in flags.values())
    priv_ram = float(base["private_ws_mb"]) if base["private_ws_mb"] is not None else None
    return {"ok": bool(base["ok"] and with_overlays["ok"] and flags_ok), "binary": str(exe),
            "cold_start_runs_ms": cold_ms, "cold_start_median_ms": median_ms, "cold_start_pass": median_ms <= 2000.0,
            "idle_private_ws_mb": priv_ram, "idle_total_ws_mb": base["total_ws_mb"],
            "idle_process_count": base["process_count"], "idle_ram_pass": (priv_ram <= 220.0) if priv_ram is not None else False,
            "idle_with_overlays_private_ws_mb": with_overlays["private_ws_mb"],
            "idle_with_overlays_total_ws_mb": with_overlays["total_ws_mb"],
            "workspace_idle_cpu_pct_1core": base["cpu_pct_1core"],
            "with_overlays_idle_cpu_pct_1core": with_overlays["cpu_pct_1core"],
            "overlay_delta_cpu_pct_1core": delta_cpu, "overlay_cpu_pass": delta_cpu <= 3.0,
            "overlay_flags": flags, "overlay_flags_pass": flags_ok}


def probe_sse() -> dict[str, object]:
    """F6.3 (0A): verifica SSE único (`sse_subscribers == 1`) e `fetch` p95 <= 50 ms no binário Tauri."""
    exe = _tauri_binary()
    if not exe.is_file():
        return _missing_tauri(exe)
    from listener.store import Store

    db_dir = Path(tempfile.mkdtemp(prefix="listener-probe-sse-db-"))
    try:
        with Store(db_dir):
            pass
        res = _run_tauri_session(exe, db_dir, overlays=True, sse_check=True)
    finally:
        _cleanup_dir(db_dir)
    return {**res, "ok": bool(res.get("ok") and res.get("sse_pass") and res.get("fetch_pass")), "binary": str(exe)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sonda Go/No-Go da F6 (D-126) e F6.3")
    ap.add_argument("--tauri", action="store_true", help="Mede o executável release Tauri v2 (5 aberturas, RAM, overlays e CPU)")
    ap.add_argument("--sse", action="store_true", help="Mede `sse_subscribers` e `fetch` p95 com o binário Tauri")
    ap.add_argument("--runs", type=int, default=5, help="Número de aberturas a frio no modo --tauri (padrão: 5)")
    args = ap.parse_args(argv)
    checklist = [
        "cd ui && npx @tauri-apps/cli dev (confirmar abertura <= 2,0 s e Mica no Windows 11)",
        "Compartilhar tela no Teams e confirmar que island/drawer/toast somem (WDA_EXCLUDEFROMCAPTURE)",
        "Clicar nos botões da Ilha e do Drawer durante a chamada sem tirar o foco do Teams (WS_EX_NOACTIVATE)",
        "Medir CPU/RAM durante gravação com --live e --screen (teto: <= 3 % de um núcleo para os overlays)",
    ]
    report: dict[str, Any] = {"toolchain": probe_toolchain(), "service": probe_service(), "windows_checklist": checklist}
    if args.tauri:
        report["tauri"] = probe_tauri(runs=args.runs)
    if args.sse:
        report["sse"] = probe_sse()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    ok = bool(report["service"].get("ok")) and (not args.tauri or bool(report["tauri"].get("ok"))) and (
        not args.sse or bool(report["sse"].get("ok")))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
