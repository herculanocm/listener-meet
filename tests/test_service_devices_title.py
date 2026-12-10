"""F6.17: testes de `/api/devices` com `suggested_title` e privacidade no log (D-053)."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from listener.platform.base import PlayingApp
from listener.platform.win32 import platform as win32_platform
from listener.platform.win32.processes import ProcInfo
from listener.platform.win32.sessions import Session
from listener.service import ServiceRuntime, devices_api
from listener.store import Store
from tests import log_privacy
from tests.fake_platform import FakePlatform

F617_FORBIDDEN = log_privacy.FORBIDDEN | frozenset({"suggested_title", "suggested", "win_titles", "raw"})
F617_MODULES = (
    log_privacy.ROOT / "listener/detect/window_title.py",
    log_privacy.ROOT / "listener/platform/win32/playing_apps.py",
    log_privacy.ROOT / "listener/service/devices_api.py",
)


def test_devices_api_exposes_suggested_title_for_playing_apps(store: Store, tmp_path: Path) -> None:
    plat = FakePlatform(tmp_path / "plat")
    plat.apps = [
        PlayingApp(
            pid=4242,
            exe="ms-teams.exe",
            title="Alinhamento semanal | Microsoft Teams",
            peak=0.5,
            is_meeting_app=True,
            suggested_title="Alinhamento semanal",
        ),
        PlayingApp(pid=9999, exe="Spotify.exe", title="Playlist", peak=0.2, is_meeting_app=False),
    ]
    rt = ServiceRuntime(store, plat)
    try:
        snap = devices_api.list_devices(rt)
    finally:
        rt.shutdown()
    assert [a["suggested_title"] for a in snap["apps"]] == ["Alinhamento semanal", ""]


def test_window_title_and_playing_apps_modules_never_pass_titles_to_logs() -> None:
    found = {path.name: log_privacy.leaks(path, forbidden=F617_FORBIDDEN) for path in F617_MODULES}
    assert all(not items for items in found.values()), found


def test_runtime_debug_logs_never_contain_meeting_title(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    meeting_title = "Confidencial Fusão Projeto X"
    plat = FakePlatform(tmp_path / "plat")
    plat.apps = [
        PlayingApp(
            pid=4242,
            exe="ms-teams.exe",
            title=f"{meeting_title} | Microsoft Teams",
            peak=0.6,
            is_meeting_app=True,
            suggested_title=meeting_title,
        ),
    ]
    win_plat = win32_platform.Win32Platform()
    procs = {1: ProcInfo(1, "explorer.exe", 0), 100: ProcInfo(100, "ms-teams.exe", 1)}
    monkeypatch.setattr(win_plat._render_sessions, "read", lambda: {"ep-a": [Session(100, 0.5)]})
    monkeypatch.setattr(win_plat, "_processes", lambda: (procs, {100: f"{meeting_title} | Microsoft Teams"}))

    rt = ServiceRuntime(store, plat)
    try:
        with caplog.at_level(logging.DEBUG, logger="listener"):
            apps = win_plat.list_playing_apps()
            snap = devices_api.list_devices(rt)
    finally:
        rt.shutdown()

    assert apps[0].suggested_title == meeting_title
    assert snap["apps"][0]["suggested_title"] == meeting_title
    assert meeting_title not in caplog.text
