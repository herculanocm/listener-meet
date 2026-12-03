"""F5.27: monitores e captura de tela no Windows (`Win32Screen`, herdada pelo `Win32Platform`; o `platform.py` não cresce).
user32 e GDI por ctypes, com instâncias próprias das DLLs, sem UI Automation (CP4) nem WinRT (CP14), tudo em pixels físicos.

- `monitors()`: `EnumDisplayMonitors` e `GetMonitorInfoW`, da esquerda para a direita, "Monitor N · LxA · principal".
- `grab_screen(rect)`: BitBlt (`SRCCOPY | CAPTUREBLT`) só do retângulo, num DIB de 32 bits de cima para baixo, copiado uma vez
  por `memmove` (sem o GIL) para um buffer gravável (R-06); janelas com `WDA_EXCLUDEFROMCAPTURE` não saem no Windows 10 2004+.
- `use_physical_pixels()`: PMv2 pedido pelo processo filho da tela; sem ele, monitor com escala sai em pixels lógicos.
Roda em qualquer thread. O log leva dimensões e ms; nunca título (D-053)."""
from __future__ import annotations

import ctypes
import functools
import sys
import time
from typing import Any

import numpy as np

from ...log import get_logger
from ..screen_types import Frame, Monitor, ScreenRect

log = get_logger("platform.win32.screen")

MONITORINFOF_PRIMARY = 1
SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, DPI_AWARENESS_PER_MONITOR = -4, 2


@functools.cache
def _api() -> Any:
    """As DLLs, as estruturas e os tipos de callback, uma vez (`WINFUNCTYPE` só existe no Windows)."""
    if sys.platform != "win32":
        raise OSError("a tela só existe no Windows")
    from ctypes import wintypes

    class MonitorInfoEx(ctypes.Structure):
        _fields_ = (("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                    ("szDevice", wintypes.WCHAR * 32))

    class BitmapInfoHeader(ctypes.Structure):
        _fields_ = (("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD))

    class BitmapInfo(ctypes.Structure):
        _fields_ = (("bmiHeader", BitmapInfoHeader), ("bmiColors", wintypes.DWORD * 3))

    mon_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    g32 = ctypes.WinDLL("gdi32", use_last_error=True)
    u32.EnumDisplayMonitors.argtypes = (wintypes.HDC, ctypes.c_void_p, mon_proc, wintypes.LPARAM)
    u32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.c_void_p)
    u32.GetDC.argtypes = (wintypes.HWND,)
    u32.GetDC.restype = wintypes.HDC
    u32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
    g32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
    g32.CreateCompatibleDC.restype = wintypes.HDC
    g32.CreateDIBSection.argtypes = (wintypes.HDC, ctypes.POINTER(BitmapInfo), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                     wintypes.HANDLE, wintypes.DWORD)
    g32.CreateDIBSection.restype = wintypes.HBITMAP
    g32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
    g32.SelectObject.restype = wintypes.HGDIOBJ
    g32.BitBlt.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int,
                           wintypes.DWORD)
    g32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
    g32.DeleteDC.argtypes = (wintypes.HDC,)
    return type("Api", (), {"u32": u32, "g32": g32, "MonitorInfoEx": MonitorInfoEx, "BitmapInfo": BitmapInfo,
                            "BitmapInfoHeader": BitmapInfoHeader, "mon_proc": mon_proc})


def _rect(r: Any) -> ScreenRect:
    return ScreenRect(int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top))


def _device(api: Any, hmon: Any) -> tuple[str, ScreenRect, bool] | None:
    info = api.MonitorInfoEx()
    info.cbSize = ctypes.sizeof(info)
    if not hmon or not api.u32.GetMonitorInfoW(hmon, ctypes.byref(info)):
        return None
    return str(info.szDevice), _rect(info.rcMonitor), bool(info.dwFlags & MONITORINFOF_PRIMARY)


class Win32Screen:
    def use_physical_pixels(self) -> bool:
        """F5.27: pede PMv2 para o processo filho; se já houver consciência por monitor, mantém a atual."""
        if sys.platform != "win32":
            return False
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.SetProcessDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        u32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u32.GetAwarenessFromDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        if u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
            return True
        aware = int(u32.GetAwarenessFromDpiAwarenessContext(u32.GetThreadDpiAwarenessContext()))
        log.debug("PMv2 recusado (erro %s); consciência de DPI atual %d", ctypes.get_last_error(), aware)
        return aware == DPI_AWARENESS_PER_MONITOR

    def monitors(self) -> tuple[Monitor, ...]:
        try:
            api = _api()
            found: list[tuple[str, ScreenRect, bool]] = []

            def each(hmon: Any, _hdc: Any, _r: Any, _lp: Any) -> bool:
                dev = _device(api, hmon)
                if dev is not None:
                    found.append(dev)
                return True

            api.u32.EnumDisplayMonitors(None, None, api.mon_proc(each), 0)
        except OSError as e:
            log.debug("monitores não lidos: %s", e)
            return ()
        found.sort(key=lambda d: (d[1].x, d[1].y))
        return tuple(Monitor(key, f"Monitor {i} · {r.width} x {r.height}" + (" · principal" if primary else ""), r, primary)
                     for i, (key, r, primary) in enumerate(found, 1))

    def grab_screen(self, rect: ScreenRect) -> Frame | None:
        if rect.width <= 0 or rect.height <= 0:
            return None
        t0 = time.perf_counter()
        try:
            api = _api()
        except OSError as e:
            log.debug("print não tirado: %s", e)
            return None
        u32, g32 = api.u32, api.g32
        screen = u32.GetDC(None)
        if not screen:
            return None
        mem = g32.CreateCompatibleDC(screen)
        bmi = api.BitmapInfo()
        bmi.bmiHeader.biSize = ctypes.sizeof(api.BitmapInfoHeader)
        bmi.bmiHeader.biWidth, bmi.bmiHeader.biHeight = rect.width, -rect.height     # de cima para baixo
        bmi.bmiHeader.biPlanes, bmi.bmiHeader.biBitCount = 1, 32
        bits = ctypes.c_void_p()
        dib = g32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        data: memoryview | None = None
        try:
            if dib and bits.value:
                old = g32.SelectObject(mem, dib)
                try:
                    if g32.BitBlt(mem, 0, 0, rect.width, rect.height, screen, rect.x, rect.y, SRCCOPY | CAPTUREBLT):
                        n = rect.width * rect.height * 4
                        out = np.empty(n, dtype=np.uint8)            # sem zerar: o memmove escreve tudo
                        ctypes.memmove(out.ctypes.data, bits.value, n)   # R-06: uma cópia, sem o GIL (o `string_at` o prendia)
                        data = memoryview(out)
                finally:
                    g32.SelectObject(mem, old)
        finally:
            if dib:
                g32.DeleteObject(dib)
            g32.DeleteDC(mem)
            u32.ReleaseDC(None, screen)
        if data is None:
            log.debug("print falhou: %dx%d", rect.width, rect.height)
            return None
        log.debug("print de %dx%d em %.1f ms", rect.width, rect.height, (time.perf_counter() - t0) * 1000)
        return Frame(data, rect.width, rect.height, rect.width * 4)


__all__ = ["Win32Screen"]
