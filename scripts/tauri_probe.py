"""Sonda de go/no-go da nova interface (F6 / D-126): mede tempo de subida do serviço local `python -m listener --service`,
latência da API/SSE, abertura a frio da casca Tauri v2, RAM parada combinada, flags Win32 dos overlays e delta de CPU.

Uso:
  python scripts/tauri_probe.py
  python scripts/tauri_probe.py --tauri [--runs 5]
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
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

ROOT = Path(__file__).resolve().parent.parent
WDA_EXCLUDEFROMCAPTURE = 0x00000011
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
PROCESS_TERMINATE = 0x0001


def _cleanup_dir(path: Path) -> None:
    for _ in range(20):
        try:
            shutil.rmtree(path)
        except PermissionError:
            time.sleep(0.05)
        else:
            return
    shutil.rmtree(path, ignore_errors=True)


def _tauri_binary() -> Path:
    name = "listener-meet-ui.exe" if sys.platform == "win32" else "listener-meet-ui"
    return ROOT / "ui" / "src-tauri" / "target" / "release" / name


def _cargo_bin(tool: str) -> str | None:
    found = shutil.which(tool)
    if found:
        return found
    ext = ".exe" if sys.platform == "win32" else ""
    cand = Path.home() / ".cargo" / "bin" / f"{tool}{ext}"
    return str(cand) if cand.is_file() else None


def probe_service() -> dict[str, object]:
    tmp = Path(tempfile.mkdtemp(prefix="listener-probe-svc-"))
    service_pid: int | None = None
    t0 = time.perf_counter()
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "listener", "--service", "--db", str(tmp), "--port", "0"],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        if proc.stdout is None:
            raise RuntimeError("stdout indisponível")
        line = proc.stdout.readline().strip()
        boot_ms = round((time.perf_counter() - t0) * 1000, 1)
        handshake = json.loads(line)
        url, token = str(handshake["url"]), str(handshake["token"])
        raw_pid = handshake.get("pid")
        if isinstance(raw_pid, int):
            service_pid = raw_pid

        t_api = time.perf_counter()
        req = urllib.request.Request(f"{url}/api/status", headers={"Authorization": f"Bearer {token}"})  # noqa: S310
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            status = json.loads(resp.read().decode("utf-8"))
        api_ms = round((time.perf_counter() - t_api) * 1000, 1)
        return {
            "ok": bool(status.get("ok")),
            "boot_ms": boot_ms,
            "status_api_ms": api_ms,
            "pid": service_pid,
        }
    finally:
        if service_pid is not None and service_pid != proc.pid:
            with contextlib.suppress(OSError):
                os.kill(service_pid, signal.SIGTERM)
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=3)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()
        _cleanup_dir(tmp)


def probe_toolchain() -> dict[str, object]:
    ui_dist = ROOT / "ui" / "dist" / "index.html"
    return {
        "platform": sys.platform,
        "node": shutil.which("node") is not None,
        "npm": shutil.which("npm") is not None,
        "cargo": _cargo_bin("cargo") is not None,
        "rustc": _cargo_bin("rustc") is not None,
        "ui_dist_built": ui_dist.exists(),
        "tauri_release_built": _tauri_binary().is_file(),
    }


def _win32_tree_pids(root_pid: int) -> set[int]:
    if sys.platform != "win32":
        return {root_pid}

    class _ProcEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value:
        return {root_pid}
    children: dict[int, list[int]] = {}
    try:
        entry = _ProcEntry()
        entry.dwSize = ctypes.sizeof(_ProcEntry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)

    seen: set[int] = {root_pid}
    stack = [root_pid]
    while stack:
        cur = stack.pop()
        for child in children.get(cur, ()):
            if child not in seen:
                seen.add(child)
                stack.append(child)
    return seen


def _win32_proc_metrics(pids: set[int]) -> tuple[int, dict[int, float]]:
    if sys.platform != "win32":
        return 0, {}

    class _MemCounters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.CloseHandle.restype = wintypes.BOOL

    total_ws = 0
    cpu_s: dict[int, float] = {}
    for pid in pids:
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
        if not h:
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            pmc = _MemCounters()
            pmc.cb = ctypes.sizeof(_MemCounters)
            if k32.K32GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                total_ws += int(pmc.WorkingSetSize)
            ct, et, kt, ut = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
            if k32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                ticks = ((kt.dwHighDateTime << 32) | kt.dwLowDateTime) + ((ut.dwHighDateTime << 32) | ut.dwLowDateTime)
                cpu_s[pid] = ticks * 1e-7
        finally:
            k32.CloseHandle(h)
    return total_ws, cpu_s


def _win32_private_ws_bytes(pids: set[int]) -> int | None:
    if sys.platform != "win32" or not pids:
        return None
    id_list = ",".join(str(int(p)) for p in sorted(pids))
    cmd = (
        f"$ids = @({id_list}); "
        "(Get-CimInstance Win32_PerfRawData_PerfProc_Process -Property IDProcess,WorkingSetPrivate "
        "| Where-Object { $ids -contains [int]$_.IDProcess } "
        "| Measure-Object -Property WorkingSetPrivate -Sum).Sum"
    )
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
    u32.IsWindow.argtypes = (wintypes.HWND,)
    u32.IsWindow.restype = wintypes.BOOL
    u32.GetWindowDisplayAffinity.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    u32.GetWindowDisplayAffinity.restype = wintypes.BOOL
    u32.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
    u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t

    h = wintypes.HWND(hwnd)
    if not u32.IsWindow(h):
        return {"hwnd": hwnd, "present": False}
    aff = wintypes.DWORD(0)
    u32.GetWindowDisplayAffinity(h, ctypes.byref(aff))
    ex = int(u32.GetWindowLongPtrW(h, GWL_EXSTYLE))
    return {
        "hwnd": hwnd,
        "present": True,
        "exclude_from_capture": int(aff.value) == WDA_EXCLUDEFROMCAPTURE,
        "ws_ex_noactivate": bool(ex & WS_EX_NOACTIVATE),
        "ws_ex_toolwindow": bool(ex & WS_EX_TOOLWINDOW),
    }


def _kill_tauri_tree(proc: subprocess.Popen[str], service_pid: int | None) -> None:
    if sys.platform == "win32":
        pids = _win32_tree_pids(proc.pid)
        if service_pid:
            pids.add(int(service_pid))
        with contextlib.suppress(Exception):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],  # noqa: S603, S607
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=5)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.OpenProcess.restype = wintypes.HANDLE
        for pid in pids:
            h = k32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
            if h:
                k32.TerminateProcess(h, 0)
                k32.CloseHandle(h)
        time.sleep(0.4)
    else:
        if service_pid and service_pid != proc.pid:
            with contextlib.suppress(OSError):
                os.kill(service_pid, signal.SIGTERM)
        proc.terminate()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=3)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()


def _run_tauri_session(exe: Path, db_dir: Path, *, overlays: bool, measure_s: float = 0.0) -> dict[str, Any]:
    env = {
        **os.environ,
        "LISTENER_DB_DIR": str(db_dir),
        "WEBVIEW2_USER_DATA_FOLDER": str(db_dir / "wv2"),
        "LISTENER_ALLOW_MULTI": "1",
        "LISTENER_PROBE_PRINT_HANDSHAKE": "1",
        "LISTENER_PROBE_OVERLAYS": "1" if overlays else "0",
    }
    t0 = time.perf_counter()
    proc = subprocess.Popen(  # noqa: S603
        [str(exe)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    service_pid: int | None = None
    try:
        if proc.stdout is None:
            raise RuntimeError("stdout indisponível")
        ready: dict[str, Any] | None = None
        while time.perf_counter() - t0 < 20.0:
            line = proc.stdout.readline()
            if not line:
                break
            text = line.strip()
            if text.startswith("{"):
                data = json.loads(text)
                if data.get("probe_ready"):
                    ready = data
                    break
        if ready is None:
            err = proc.stderr.read() if proc.stderr else ""
            raise RuntimeError(f"Tauri não emitiu probe_ready (stderr={err[:300]})")

        raw_spid = ready.get("service_pid")
        if isinstance(raw_spid, int):
            service_pid = raw_spid
        url, token = str(ready["url"]), str(ready["token"])
        req = urllib.request.Request(f"{url}/api/status", headers={"Authorization": f"Bearer {token}"})  # noqa: S310
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            status = json.loads(resp.read().decode("utf-8"))
        cold_ms = round((time.perf_counter() - t0) * 1000, 1)

        out: dict[str, Any] = {
            "ok": bool(status.get("ok")),
            "cold_start_ms": cold_ms,
            "tauri_pid": ready.get("tauri_pid") or proc.pid,
            "service_pid": service_pid,
            "hwnds": ready.get("hwnds") or {},
        }
        if measure_s > 0:
            time.sleep(3.0)
            tauri_pid = int(out["tauri_pid"])
            pids = _win32_tree_pids(tauri_pid) | ({service_pid} if service_pid else set())
            ws_bytes, cpu0 = _win32_proc_metrics(pids)
            t_start = time.perf_counter()
            time.sleep(measure_s)
            dt = max(0.1, time.perf_counter() - t_start)
            pids_end = _win32_tree_pids(tauri_pid) | ({service_pid} if service_pid else set())
            ws_end, cpu1 = _win32_proc_metrics(pids_end)
            priv_bytes = _win32_private_ws_bytes(pids_end)
            delta_cpu_s = sum(max(0.0, t_end - cpu0.get(pid, t_end)) for pid, t_end in cpu1.items())
            total_ws_mb = round(max(ws_bytes, ws_end) / (1024 * 1024), 1)
            out["total_ws_mb"] = total_ws_mb
            out["private_ws_mb"] = round(priv_bytes / (1024 * 1024), 1) if priv_bytes is not None else None
            out["process_count"] = len(pids_end)
            out["cpu_pct_1core"] = round((delta_cpu_s / dt) * 100.0, 2)
            if overlays:
                hwnds = out["hwnds"]
                out["overlay_flags"] = {
                    "island": _win32_overlay_flags(hwnds.get("island")),
                    "drawer": _win32_overlay_flags(hwnds.get("drawer")),
                }
        return out
    finally:
        _kill_tauri_tree(proc, service_pid)


def probe_tauri(runs: int = 5) -> dict[str, object]:
    exe = _tauri_binary()
    if not exe.is_file():
        return {
            "ok": False,
            "error": (
                f"binário Tauri release não encontrado em {exe} "
                "(compile com: cargo build --release --features custom-protocol)"
            ),
        }
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from listener.store import Store

    db_dir = Path(tempfile.mkdtemp(prefix="listener-probe-tauri-db-"))
    try:
        with Store(db_dir):
            pass
        cold_ms: list[float] = []
        for _ in range(max(1, runs)):
            res = _run_tauri_session(exe, db_dir, overlays=False)
            cold_ms.append(float(res["cold_start_ms"]))
        base = _run_tauri_session(exe, db_dir, overlays=False, measure_s=10.0)
        with_overlays = _run_tauri_session(exe, db_dir, overlays=True, measure_s=10.0)
    finally:
        _cleanup_dir(db_dir)

    median_ms = round(statistics.median(cold_ms), 1)
    delta_cpu = round(max(0.0, float(with_overlays["cpu_pct_1core"]) - float(base["cpu_pct_1core"])), 2)
    flags = with_overlays.get("overlay_flags") or {}
    flags_ok = all(
        isinstance(info, dict)
        and info.get("present") is True
        and info.get("exclude_from_capture") is True
        and info.get("ws_ex_noactivate") is True
        and info.get("ws_ex_toolwindow") is True
        for info in flags.values()
    )
    priv_ram = float(base["private_ws_mb"]) if base["private_ws_mb"] is not None else None
    return {
        "ok": bool(base["ok"] and with_overlays["ok"] and flags_ok),
        "binary": str(exe),
        "cold_start_runs_ms": cold_ms,
        "cold_start_median_ms": median_ms,
        "cold_start_pass": median_ms <= 2000.0,
        "idle_private_ws_mb": priv_ram,
        "idle_total_ws_mb": base["total_ws_mb"],
        "idle_process_count": base["process_count"],
        "idle_ram_pass": (priv_ram <= 220.0) if priv_ram is not None else False,
        "idle_with_overlays_private_ws_mb": with_overlays["private_ws_mb"],
        "idle_with_overlays_total_ws_mb": with_overlays["total_ws_mb"],
        "workspace_idle_cpu_pct_1core": base["cpu_pct_1core"],
        "with_overlays_idle_cpu_pct_1core": with_overlays["cpu_pct_1core"],
        "overlay_delta_cpu_pct_1core": delta_cpu,
        "overlay_cpu_pass": delta_cpu <= 3.0,
        "overlay_flags": flags,
        "overlay_flags_pass": flags_ok,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sonda Go/No-Go da F6 (D-126)")
    ap.add_argument("--tauri", action="store_true", help="Mede o executável release Tauri v2 (5 aberturas, RAM, overlays e CPU)")
    ap.add_argument("--runs", type=int, default=5, help="Número de aberturas a frio no modo --tauri (padrão: 5)")
    args = ap.parse_args(argv)

    report: dict[str, Any] = {
        "toolchain": probe_toolchain(),
        "service": probe_service(),
        "windows_checklist": [
            "cd ui && npx @tauri-apps/cli dev (confirmar abertura <= 2,0 s e Mica no Windows 11)",
            "Compartilhar tela no Teams e confirmar que island/drawer/toast somem (WDA_EXCLUDEFROMCAPTURE)",
            "Clicar nos botões da Ilha e do Drawer durante a chamada sem tirar o foco do Teams (WS_EX_NOACTIVATE)",
            "Medir CPU/RAM durante gravação com --live e --screen (teto: <= 3 % de um núcleo para os overlays)",
        ],
    }
    if args.tauri:
        report["tauri"] = probe_tauri(runs=args.runs)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    ok = bool(report["service"].get("ok"))
    if args.tauri:
        ok = ok and bool(report["tauri"].get("ok"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
