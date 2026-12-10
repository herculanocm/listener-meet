"""F6.17: testes unitários para extração de título da janela do Microsoft Teams e montagem de apps tocando."""
from __future__ import annotations

import pytest

from listener.detect.window_title import MAX_TITLE_LEN, clean_teams_title, extract_meeting_title
from listener.platform.win32 import platform as win32_platform
from listener.platform.win32 import playing_apps, processes
from listener.platform.win32.processes import ProcInfo
from listener.platform.win32.sessions import Session


@pytest.mark.parametrize(
    ("exe", "raw", "expected"),
    [
        ("ms-teams.exe", "Alinhamento semanal de produto | Microsoft Teams", "Alinhamento semanal de produto"),
        ("ms-teams.exe", "Alinhamento semanal - Microsoft Teams", "Alinhamento semanal"),
        ("ms-teams.exe", "(3) Planejamento Q4 | Microsoft Teams", "Planejamento Q4"),
        ("ms-teams.exe", "(99+) Revisão de arquitetura | Microsoft Teams", "Revisão de arquitetura"),
        ("teams.exe", "Daily Standup | Microsoft Teams classic", "Daily Standup"),
        ("ms-teams.exe", "Sync Financeiro | Microsoft Teams (Work or school)", "Sync Financeiro"),
        ("ms-teams.exe", "Sync RH | Microsoft Teams (Trabalho ou escola)", "Sync RH"),
        ("ms-teams.exe", "Projeto X | Alinhamento | Microsoft Teams", "Projeto X | Alinhamento"),
        ("ms-teams.exe", "Reunião | Equipe Dados | Microsoft Teams", "Reunião | Equipe Dados"),
        ("msedge.exe", "\u200bAlinhamento semanal | Microsoft Teams - Microsoft Edge", "Alinhamento semanal"),
        ("msedge.exe", "Sprint Review | Microsoft Teams - Perfil 1 - Microsoft Edge", "Sprint Review"),
        ("msedge.exe", "Sprint Review | Microsoft Teams - Profile 2 - Microsoft Edge", "Sprint Review"),
        ("chrome.exe", "(2) Review Arquitetura | Microsoft Teams - Google Chrome", "Review Arquitetura"),
        ("firefox.exe", "Weekly Sync | Microsoft Teams — Mozilla Firefox", "Weekly Sync"),
        ("brave.exe", "Design Critique | Microsoft Teams - Brave", "Design Critique"),
        ("opera.exe", "Comitê Técnico | Microsoft Teams - Opera", "Comitê Técnico"),
        ("vivaldi.exe", "1:1 Engenharia | Microsoft Teams - Vivaldi", "1:1 Engenharia"),
        ("ms-teams.exe", "Chat | Maria Silva | Microsoft Teams", ""),
        ("ms-teams.exe", "Bate-papo | João | Microsoft Teams", ""),
        ("ms-teams.exe", "Calendário | Microsoft Teams", ""),
        ("ms-teams.exe", "Calendar | Microsoft Teams", ""),
        ("ms-teams.exe", "Atividade | Microsoft Teams", ""),
        ("ms-teams.exe", "Activity | Microsoft Teams", ""),
        ("ms-teams.exe", "Equipes | Projeto Y | Microsoft Teams", ""),
        ("ms-teams.exe", "Chamadas | Microsoft Teams", ""),
        ("ms-teams.exe", "Arquivos | Microsoft Teams", ""),
        ("ms-teams.exe", "OneDrive | Microsoft Teams", ""),
        ("ms-teams.exe", "Meet | Microsoft Teams", ""),
        ("ms-teams.exe", "Microsoft Teams", ""),
        ("ms-teams.exe", "Meeting compact view | Microsoft Teams", ""),
        ("ms-teams.exe", "Exibição compacta da reunião | Microsoft Teams", ""),
        ("ms-teams.exe", "Chamada em espera | Microsoft Teams", ""),
        ("ms-teams.exe", "Sharing control bar | Microsoft Teams", ""),
        ("ms-teams.exe", "Reunião | Microsoft Teams", ""),
        ("ms-teams.exe", "A | Microsoft Teams", ""),
        ("chrome.exe", "YouTube - Google Chrome", ""),
        ("chrome.exe", "Meet - abc-defg-hij - Google Chrome", ""),
        ("zoom.exe", "Zoom Meeting", ""),
        ("Spotify.exe", "Minha Playlist - Spotify", ""),
    ],
)
def test_extract_meeting_title_handles_teams_desktop_browser_and_ignores_non_meetings(
    exe: str, raw: str, expected: str
) -> None:
    assert extract_meeting_title(exe, [raw]) == expected


def test_clean_teams_title_truncates_long_meeting_titles_at_limit() -> None:
    long_name = "A" * (MAX_TITLE_LEN + 40)
    got = clean_teams_title(f"{long_name} | Microsoft Teams")
    assert len(got) == MAX_TITLE_LEN
    assert got == "A" * MAX_TITLE_LEN


def test_extract_meeting_title_skips_chat_and_returns_first_valid_meeting_window() -> None:
    titles = [
        "Chat | João Souza | Microsoft Teams",
        "Calendário | Microsoft Teams",
        "Revisão Trimestral | Microsoft Teams",
    ]
    assert extract_meeting_title("ms-teams.exe", titles) == "Revisão Trimestral"


def test_window_titles_by_pid_delegates_to_all_window_titles_picking_largest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        processes,
        "all_window_titles_by_pid",
        lambda only=None: {100: [(2_000_000, "Maior"), (500_000, "Menor")], 200: []},
    )
    assert processes.window_titles_by_pid() == {100: "Maior"}


def test_build_playing_apps_picks_smaller_meeting_popout_over_larger_chat_window() -> None:
    procs = {
        1: ProcInfo(1, "explorer.exe", 0),
        100: ProcInfo(100, "ms-teams.exe", 1),
        101: ProcInfo(101, "msedgewebview2.exe", 100),
    }
    fake_reading = {"ep-fone": [Session(101, 0.4)]}
    all_titles = {
        100: [
            (2_000_000, "Chat | Fulano | Microsoft Teams"),
            (800_000, "Alinhamento Arquitetura | Microsoft Teams"),
        ],
    }
    apps = playing_apps.build_playing_apps(fake_reading, procs, {100: "Chat | Fulano | Microsoft Teams"}, all_titles)
    assert len(apps) == 1
    assert apps[0].title == "Chat | Fulano | Microsoft Teams"
    assert apps[0].suggested_title == "Alinhamento Arquitetura"
    assert apps[0].is_meeting_app is True


def test_build_playing_apps_collects_meeting_title_from_sibling_teams_pid() -> None:
    procs = {
        1: ProcInfo(1, "explorer.exe", 0),
        100: ProcInfo(100, "ms-teams.exe", 1),
        101: ProcInfo(101, "msedgewebview2.exe", 100),
        200: ProcInfo(200, "ms-teams.exe", 1),
    }
    fake_reading = {"ep-fone": [Session(101, 0.5)]}
    all_titles = {
        100: [(1_900_000, "Chat | Equipe | Microsoft Teams")],
        200: [(900_000, "Retrospectiva Sprint 12 | Microsoft Teams")],
    }
    apps = playing_apps.build_playing_apps(fake_reading, procs, {100: "Chat | Equipe | Microsoft Teams"}, all_titles)
    assert len(apps) == 1
    assert apps[0].suggested_title == "Retrospectiva Sprint 12"


def test_build_playing_apps_marks_browser_with_teams_secondary_window_as_meeting() -> None:
    procs = {1: ProcInfo(1, "explorer.exe", 0), 300: ProcInfo(300, "chrome.exe", 1)}
    fake_reading = {"ep-padrao": [Session(300, 0.25)]}
    all_titles = {
        300: [
            (1_500_000, "Documentação Interna - Google Chrome"),
            (700_000, "Comitê Produto | Microsoft Teams - Google Chrome"),
        ],
    }
    apps = playing_apps.build_playing_apps(fake_reading, procs, {300: "Documentação Interna - Google Chrome"}, all_titles)
    assert len(apps) == 1
    assert apps[0].suggested_title == "Comitê Produto"
    assert apps[0].is_meeting_app is True


def test_win32_platform_list_playing_apps_supports_legacy_two_tuple_processes_monkeypatch(monkeypatch: pytest.MonkeyPatch) -> None:
    plat = win32_platform.Win32Platform()
    procs = {1: ProcInfo(1, "explorer.exe", 0), 100: ProcInfo(100, "ms-teams.exe", 1)}
    monkeypatch.setattr(plat._render_sessions, "read", lambda: {"ep-a": [Session(100, 0.3)]})
    monkeypatch.setattr(plat, "_processes", lambda: (procs, {100: "Planejamento 2027 | Microsoft Teams"}))
    apps = plat.list_playing_apps()
    assert len(apps) == 1
    assert apps[0].suggested_title == "Planejamento 2027"
