"""Processos e janelas no Windows via ctypes (Toolhelp32 e EnumWindows), sem psutil.

psutil abre um handle por processo e levava ~4 s nesta máquina (EDR); o snapshot leva ~30 ms. As estruturas e
assinaturas ctypes ficam no nível do módulo (M-12); `root_of`, `root_pid_for`, `app_root`, `group_by_app` e
`loopback_targets` são puras e rodam em qualquer sistema.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
from collections.abc import Iterable
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
SYNCHRONIZE = 0x00100000                         # F5.9 (item 1): o acesso mínimo para esperar um processo
WAIT_OBJECT_0, WAIT_TIMEOUT = 0x00000000, 0x00000102
ERROR_ACCESS_DENIED = 5
_WATCH_SLICE_MS = 200
HOSTED = frozenset({"msedgewebview2.exe"})       # roda dentro de outro app (Teams novo, WhatsApp, Outlook novo)
SHELL = frozenset({"explorer.exe", "svchost.exe", "sihost.exe", "services.exe", "wininit.exe", "winlogon.exe",
                   "runtimebroker.exe", "applicationframehost.exe"})


@dataclass(frozen=True, slots=True)
class ProcInfo:
    pid: int
    name: str
    ppid: int


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = (
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
    )


_k32: Any = None
WNDENUMPROC: Any = None
if sys.platform == "win32":
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    _k32 = ctypes.windll.kernel32
    _k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    _k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]
    _k32.OpenProcess.restype = ctypes.c_void_p
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]


def open_process_handle(pid: int) -> int | None:
    """F5.9 (item 1, D-070): um handle do processo só para esperar por ele (`SYNCHRONIZE`), que `has_exited` consulta e
    `close_handle` solta; None quando o Windows recusa (o processo já saiu ou é protegido). É a prova de vida certa: o pid
    pode ser reaproveitado e o snapshot tem 3 s de cache."""
    if sys.platform != "win32":
        raise OSError("open_process_handle só existe no Windows")
    handle = _k32.OpenProcess(SYNCHRONIZE, False, int(pid))
    return int(handle) if handle else None


def has_exited(handle: int) -> bool | None:
    """True quando o processo do handle saiu (o objeto está sinalizado), False quando segue vivo, None quando a espera
    falhou. Nunca bloqueia (tempo-limite zero): a thread da interface pergunta a cada segundo."""
    if sys.platform != "win32":
        raise OSError("has_exited só existe no Windows")
    result = int(_k32.WaitForSingleObject(handle, 0))
    if result == WAIT_OBJECT_0:
        return True
    return False if result == WAIT_TIMEOUT else None


def close_handle(handle: int) -> None:
    if sys.platform != "win32":
        raise OSError("close_handle só existe no Windows")
    _k32.CloseHandle(handle)


def _open_sync_handle(pid: int) -> tuple[int | None, int]:
    """Abre handle com `SYNCHRONIZE` capturando `GetLastError()` sem tocar no `_k32` global."""
    if sys.platform != "win32":
        raise OSError("_open_sync_handle só existe no Windows")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    handle = k32.OpenProcess(SYNCHRONIZE, False, int(pid))
    if handle:
        return int(handle), 0
    return None, int(ctypes.get_last_error())


class Win32ProcessWaiter:
    """Espera o término de um processo no Windows via handle `SYNCHRONIZE` (F6.5, E; nunca usa `os.kill`)."""

    def __init__(self, handle: int | None, *, already_exited: bool = False) -> None:
        self._lock = threading.Lock()
        self._handle = handle
        self._already_exited = already_exited

    def wait(self, stop: threading.Event) -> bool | None:
        if self._already_exited:
            return True
        while not stop.is_set():
            with self._lock:
                handle = self._handle
            if handle is None:
                return False
            result = int(_k32.WaitForSingleObject(handle, _WATCH_SLICE_MS))
            if result == WAIT_OBJECT_0:
                return True
            if result != WAIT_TIMEOUT:
                return None
        return False

    def close(self) -> None:
        with self._lock:
            handle, self._handle = self._handle, None
        if handle is not None:
            close_handle(handle)


def watch_process(pid: int) -> Win32ProcessWaiter | None:
    """F6.5 (E): abre `pid` com `SYNCHRONIZE` na partida; devolve waiter já sinalizado se o pid não existe mais."""
    if sys.platform != "win32" or pid <= 0:
        return None
    handle, err = _open_sync_handle(pid)
    if handle is not None:
        return Win32ProcessWaiter(handle)
    if err == ERROR_ACCESS_DENIED:
        return None
    return Win32ProcessWaiter(None, already_exited=True)


def is_pid_alive(pid: int) -> bool:
    """F6.19: True enquanto `pid` existe e ainda não encerrou (`WaitForSingleObject(..., 0) == WAIT_TIMEOUT`)."""
    if sys.platform != "win32" or pid <= 0:
        return False
    handle, err = _open_sync_handle(pid)
    if handle is None:
        return err == ERROR_ACCESS_DENIED
    try:
        exited = has_exited(handle)
        return exited is False
    finally:
        close_handle(handle)


class Win32ProcessWatch:
    """Mixin do `Win32Platform` para espera e consulta de processo (F6.5 E, F6.19)."""

    def watch_process(self, pid: int) -> Win32ProcessWaiter | None:
        return watch_process(pid)

    def is_pid_alive(self, pid: int) -> bool:
        return is_pid_alive(pid)


def snapshot_processes() -> dict[int, ProcInfo]:
    if sys.platform != "win32":
        raise OSError("snapshot_processes só existe no Windows")
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        raise OSError("CreateToolhelp32Snapshot falhou")
    procs: dict[int, ProcInfo] = {}
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        ok = _k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            procs[int(pe.th32ProcessID)] = ProcInfo(int(pe.th32ProcessID), pe.szExeFile, int(pe.th32ParentProcessID))
            ok = _k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        _k32.CloseHandle(snap)
    return procs


def root_pid_for(exe: str, procs: dict[int, ProcInfo] | None = None) -> int | None:
    """PID raiz de um app (processo daquele nome cujo pai não tem o mesmo nome)."""
    procs = procs or snapshot_processes()
    want = exe.lower()
    same = [p for p in procs.values() if p.name.lower() == want]
    if not same:
        return None
    pids = {p.pid for p in same}
    roots = [p for p in same if p.ppid not in pids]
    return min(roots or same, key=lambda p: p.pid).pid


def root_of(pid: int, procs: dict[int, ProcInfo] | None = None) -> int:
    """Sobe a cadeia de pais enquanto o pai tiver o mesmo executável (Chromium, Electron, WebView2)."""
    procs = procs or snapshot_processes()
    cur = procs.get(pid)
    if cur is None:
        return pid
    seen = set()
    while cur.ppid in procs and cur.ppid not in seen and procs[cur.ppid].name.lower() == cur.name.lower():
        seen.add(cur.pid)
        cur = procs[cur.ppid]
    return cur.pid


def app_root(pid: int, procs: dict[int, ProcInfo] | None = None) -> int:
    """O app dono de uma sessão de áudio (D-055): sobe pelos pais de mesmo executável (Chromium, Electron) e pelo WebView2
    até o app que o hospeda; para no shell e nos serviços do sistema. No Teams novo, a chamada toca num msedgewebview2.exe
    neto do ms-teams.exe raiz, irmão do ms-teams.exe filho que tem a outra sessão: capturar a árvore do filho dava silêncio.
    O loopback de processo inclui a árvore inteira do pid dado, então a raiz pega tudo o que o app toca."""
    procs = procs or snapshot_processes()
    cur = procs.get(pid)
    if cur is None:
        return pid
    seen: set[int] = set()
    while cur.ppid in procs and cur.ppid not in seen:
        parent = procs[cur.ppid]
        name, pname = cur.name.lower(), parent.name.lower()
        if pname in SHELL or (pname != name and name not in HOSTED):
            break
        seen.add(cur.pid)
        cur = parent
    return cur.pid


def group_by_app(peaks: dict[int, float], procs: dict[int, ProcInfo]) -> dict[int, tuple[float, tuple[int, ...]]]:
    """As sessões de áudio por app (a raiz de `app_root`): o maior pico entre elas e os pids das sessões."""
    out: dict[int, tuple[float, tuple[int, ...]]] = {}
    for pid, peak in peaks.items():
        root = app_root(pid, procs) if procs else pid
        best, members = out.get(root, (0.0, ()))
        out[root] = (max(best, peak), (*members, pid))
    return out


def loopback_targets(root: int, session_pids: Iterable[int], procs: dict[int, ProcInfo]) -> list[int]:
    """Os processos a capturar para ter tudo o que o app de `root` toca (D-055): a raiz, cujo loopback cobre ela e os filhos
    diretos, e cada processo do app com sessão de áudio mais fundo que isso (o WebView2 da chamada do Teams é neto da raiz);
    um filho direto de outro alvo já está nele. Do mais raso ao mais fundo (o pai é decidido antes do filho), a raiz primeiro."""
    def depth(pid: int) -> int:
        n, cur = 0, procs.get(pid)
        while cur is not None and cur.pid != root and n < 64:
            n, cur = n + 1, procs.get(cur.ppid)
        return n

    targets = [root]
    members = [p for p in set(session_pids) if p != root and p in procs and app_root(p, procs) == root]
    for pid in sorted(members, key=lambda p: (depth(p), p)):
        if procs[pid].ppid not in targets:
            targets.append(pid)
    return targets


def all_window_titles_by_pid(only: set[int] | None = None) -> dict[int, list[tuple[int, str]]]:
    """Todas as janelas visíveis não vazias por processo, ordenadas por área decrescente (pula o próprio processo)."""
    if sys.platform != "win32":
        raise OSError("all_window_titles_by_pid só existe no Windows")
    user32 = ctypes.windll.user32
    own = os.getpid()
    found: dict[int, list[tuple[int, str]]] = {}

    def cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == own or (only is not None and pid.value not in only):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
        found.setdefault(pid.value, []).append((area, buf.value))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    for wins in found.values():
        wins.sort(key=lambda item: item[0], reverse=True)
    return found


def window_titles_by_pid(only: set[int] | None = None) -> dict[int, str]:
    """Título da maior janela visível de cada processo, menos as do próprio processo: o texto de uma janela nossa vem por
    `SendMessage` à thread dona (a da interface) e espera enquanto ela está ocupada (2 s medidos na revisão da F5.7, R-05).
    O pid vem antes do texto; com `only`, o texto só é lido para esses pids."""
    return {pid: wins[0][1] for pid, wins in all_window_titles_by_pid(only).items() if wins}
