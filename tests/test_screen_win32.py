"""F5.27: testes de `Win32Screen` com user32/gdi32 simulados (`monitors()`, `grab_screen()`, `use_physical_pixels()`)
e guarda de privacidade no log dos módulos de tela (`screen_types.py` e `win32/screen.py`)."""
from __future__ import annotations

import ctypes
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from listener.platform.screen_types import Monitor, ScreenRect
from listener.platform.win32 import screen


class _Rect(ctypes.Structure):
    _fields_ = (("left", ctypes.c_int32), ("top", ctypes.c_int32), ("right", ctypes.c_int32), ("bottom", ctypes.c_int32))


class _MonitorInfoEx(ctypes.Structure):
    _fields_ = (("cbSize", ctypes.c_uint32), ("rcMonitor", _Rect), ("rcWork", _Rect), ("dwFlags", ctypes.c_uint32),
                ("szDevice", ctypes.c_wchar * 32))


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = (("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32))


class _BitmapInfo(ctypes.Structure):
    _fields_ = (("bmiHeader", _BitmapInfoHeader), ("bmiColors", ctypes.c_uint32 * 3))


def _monitors_api(specs: list[tuple[int, str, ScreenRect, bool]]) -> Any:
    by = {h: (dev, rect, primary) for h, dev, rect, primary in specs}

    def enum_monitors(_a: Any, _b: Any, cb: Callable[..., bool], _d: int) -> int:
        for h, *_ in specs:
            if not cb(h, None, None, 0):
                break
        return 1

    def get_info(h: int, ref: Any) -> int:
        if h not in by or not by[h][0]:
            return 0
        dev, r, primary = by[h]
        info = ref._obj
        info.rcMonitor.left, info.rcMonitor.top, info.rcMonitor.right, info.rcMonitor.bottom = r.x, r.y, r.x + r.width, r.y + r.height
        info.dwFlags = screen.MONITORINFOF_PRIMARY if primary else 0
        info.szDevice = dev
        return 1

    u32 = SimpleNamespace(EnumDisplayMonitors=enum_monitors, GetMonitorInfoW=get_info)
    return SimpleNamespace(u32=u32, MonitorInfoEx=_MonitorInfoEx, mon_proc=lambda f: f)


def _gdi_api(payload: bytes, *, bitblt_ok: bool = True, dc_ok: bool = True) -> tuple[Any, list[str], list[tuple[Any, ...]]]:
    buf = ctypes.create_string_buffer(payload, len(payload))
    ops: list[str] = []
    blts: list[tuple[Any, ...]] = []

    def create_dib(_mem: Any, _bmi: Any, _usage: int, bits_ref: Any, _sec: Any, _off: int) -> int:
        bits_ref._obj.value = ctypes.addressof(buf)
        ops.append("CreateDIBSection")
        return 301

    def bitblt(*args: Any) -> int:
        blts.append(args)
        ops.append("BitBlt")
        return 1 if bitblt_ok else 0

    def select(_mem: Any, obj: int) -> int:
        ops.append(f"SelectObject:{obj}")
        return 200 if obj == 301 else obj

    u32 = SimpleNamespace(GetDC=lambda _h: 101 if dc_ok else 0, ReleaseDC=lambda _h, dc: ops.append(f"ReleaseDC:{dc}"))
    g32 = SimpleNamespace(CreateCompatibleDC=lambda _dc: 102, CreateDIBSection=create_dib, SelectObject=select, BitBlt=bitblt,
                          DeleteObject=lambda obj: ops.append(f"DeleteObject:{obj}"),
                          DeleteDC=lambda dc: ops.append(f"DeleteDC:{dc}"))
    api = SimpleNamespace(u32=u32, g32=g32, BitmapInfo=_BitmapInfo, BitmapInfoHeader=_BitmapInfoHeader)
    return api, ops, blts


def test_monitors_sorts_left_to_right_labels_primary_and_handles_oserror(monkeypatch):
    specs = [(1, "\\\\.\\DISPLAY1", ScreenRect(0, 0, 1920, 1080), True),
             (2, "\\\\.\\DISPLAY2", ScreenRect(-1280, 0, 1280, 720), False),
             (3, "", ScreenRect(1920, 0, 800, 600), False)]                       # GetMonitorInfoW falha: ignorado
    monkeypatch.setattr(screen, "_api", lambda: _monitors_api(specs))
    got = screen.Win32Screen().monitors()
    assert got == (
        Monitor("\\\\.\\DISPLAY2", "Monitor 1 · 1280 x 720", ScreenRect(-1280, 0, 1280, 720), False),
        Monitor("\\\\.\\DISPLAY1", "Monitor 2 · 1920 x 1080 · principal", ScreenRect(0, 0, 1920, 1080), True),
    )

    def fail() -> Any:
        raise OSError("sem tela")

    monkeypatch.setattr(screen, "_api", fail)
    assert screen.Win32Screen().monitors() == ()


def test_grab_screen_copies_bgra_frame_and_cleans_up_gdi_handles(monkeypatch):
    payload = bytes(range(2 * 3 * 4))
    api, ops, blts = _gdi_api(payload)
    monkeypatch.setattr(screen, "_api", lambda: api)
    ws = screen.Win32Screen()
    assert ws.grab_screen(ScreenRect(0, 0, 0, 10)) is None and ws.grab_screen(ScreenRect(0, 0, 10, -1)) is None
    frame = ws.grab_screen(ScreenRect(10, 20, 2, 3))
    assert frame is not None and (frame.width, frame.height, frame.stride) == (2, 3, 8) and bytes(frame.data) == payload
    assert blts == [(102, 0, 0, 2, 3, 101, 10, 20, screen.SRCCOPY | screen.CAPTUREBLT)]
    assert ops == ["CreateDIBSection", "SelectObject:301", "BitBlt", "SelectObject:200", "DeleteObject:301", "DeleteDC:102",
                   "ReleaseDC:101"]

    api_fail, ops_fail, _ = _gdi_api(payload, bitblt_ok=False)
    monkeypatch.setattr(screen, "_api", lambda: api_fail)
    assert ws.grab_screen(ScreenRect(0, 0, 2, 3)) is None
    assert ops_fail[-4:] == ["SelectObject:200", "DeleteObject:301", "DeleteDC:102", "ReleaseDC:101"]

    api_nodc, _ops, _ = _gdi_api(payload, dc_ok=False)
    monkeypatch.setattr(screen, "_api", lambda: api_nodc)
    assert ws.grab_screen(ScreenRect(0, 0, 2, 3)) is None


def test_use_physical_pixels_checks_platform_and_dpi_awareness(monkeypatch):
    ws = screen.Win32Screen()
    monkeypatch.setattr(screen.sys, "platform", "linux")
    assert ws.use_physical_pixels() is False

    monkeypatch.setattr(screen.sys, "platform", "win32")
    state = {"set_ok": 1, "aware": screen.DPI_AWARENESS_PER_MONITOR}

    class _FakeU32:
        SetProcessDpiAwarenessContext = SimpleNamespace(argtypes=None)
        GetThreadDpiAwarenessContext = SimpleNamespace(restype=None)
        GetAwarenessFromDpiAwarenessContext = SimpleNamespace(argtypes=None)

    def make_dll(_name: str, **_kw: Any) -> Any:
        u32 = _FakeU32()
        u32.SetProcessDpiAwarenessContext = lambda _ctx: state["set_ok"]          # type: ignore[assignment]
        u32.GetThreadDpiAwarenessContext = lambda: 99                             # type: ignore[assignment]
        u32.GetAwarenessFromDpiAwarenessContext = lambda _ctx: state["aware"]     # type: ignore[assignment]
        return u32

    monkeypatch.setattr(ctypes, "WinDLL", make_dll, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    assert ws.use_physical_pixels() is True
    state["set_ok"] = 0
    assert ws.use_physical_pixels() is True                                       # já estava em per-monitor
    state["aware"] = 1
    assert ws.use_physical_pixels() is False                                      # recusado e sem per-monitor


def test_the_screen_modules_never_log_the_image_the_summary_or_the_title():
    """A-38 (D-053): nenhum módulo da tela passa ao log a imagem, a miniatura, o resumo, o título da janela ou o serviço."""
    from tests.log_privacy import F510_ALLOWED_CALLS, F521_FORBIDDEN, F521_MODULES, FORBIDDEN, leaks

    assert {m.name: leaks(m, F521_FORBIDDEN, F510_ALLOWED_CALLS) for m in F521_MODULES} == {m.name: [] for m in F521_MODULES}
    assert leaks(F521_MODULES[-1], FORBIDDEN) == []                       # `win32/screen.py`: nem título nem nome
