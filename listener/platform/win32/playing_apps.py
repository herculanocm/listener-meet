"""F6.17: montagem de `PlayingApp` e extração de título de reunião no Windows (extraído de `platform.py`)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ...detect.window_title import BROWSER_EXES, TEAMS_EXES, extract_meeting_title
from ..base import PlayingApp
from . import processes, sessions

BROWSERS = set(BROWSER_EXES)
MEETING_EXES = {
    "ms-teams.exe",
    "teams.exe",
    "zoom.exe",
    "cpthost.exe",
    "webex.exe",
    "atmgr.exe",
    "slack.exe",
    "discord.exe",
    "skype.exe",
    "googlemeet.exe",
}
MEETING_TITLE_HINTS = ("meet", "teams", "zoom", "webex", "reunião", "meeting", "chamada", "call")
SLOW_LIST_APPS_MS = 500.0


def collect_window_titles(
    root: int,
    exe: str,
    members: Sequence[int],
    procs: dict[int, processes.ProcInfo],
    all_titles: Mapping[int, Sequence[tuple[int, str]]],
) -> list[str]:
    """Coleta os títulos visíveis da árvore de `root` (e PIDs irmãos no Teams), ordenados por área decrescente."""
    tree_pids = {root, *members}
    for pid in procs:
        if pid not in tree_pids and processes.app_root(pid, procs) == root:
            tree_pids.add(pid)
    low = exe.strip().lower()
    if low in TEAMS_EXES:
        for pid, info in procs.items():
            if info.name.lower() == low:
                tree_pids.add(pid)
    ranked: list[tuple[int, bool, int, str]] = []
    for pid in tree_pids:
        for area, text in all_titles.get(pid, ()):
            if text:
                ranked.append((area, pid == root, -pid, text))
    ranked.sort(reverse=True)
    seen: set[str] = set()
    out: list[str] = []
    for _area, _is_root, _neg_pid, text in ranked:
        if text not in seen:
            seen.add(text)
            out.append(text)
    return out


def build_playing_apps(
    reading: Mapping[str, Sequence[Any]],
    procs: dict[int, processes.ProcInfo],
    titles: Mapping[int, str],
    all_titles: Mapping[int, Sequence[tuple[int, str]]] | None = None,
) -> list[PlayingApp]:
    """Constrói a lista ordenada de `PlayingApp` a partir das sessões de áudio, processos e janelas."""
    peaks = sessions.peaks_by_pid(reading.values())
    if not peaks:
        return []
    effective_all: Mapping[int, Sequence[tuple[int, str]]] = (
        all_titles if all_titles is not None else {pid: [(0, t)] for pid, t in titles.items() if t}
    )
    per_output = {eid: processes.group_by_app(sessions.peaks_by_pid([group]), procs) for eid, group in reading.items()}
    apps: list[PlayingApp] = []
    for root, (peak, members) in processes.group_by_app(peaks, procs).items():
        info = procs.get(root)
        exe = info.name if info else f"pid {root}"
        title = titles.get(root) or next((titles[m] for m in members if titles.get(m)), "")
        low = exe.lower()
        win_titles = collect_window_titles(root, exe, members, procs, effective_all)
        suggested = extract_meeting_title(exe, win_titles)
        meeting = (
            low in MEETING_EXES
            or (low in BROWSERS and (bool(suggested) or any(h in title.lower() for h in MEETING_TITLE_HINTS)))
        )
        outputs = tuple((eid, roots[root][0]) for eid, roots in per_output.items() if root in roots)
        apps.append(
            PlayingApp(
                pid=root,
                exe=exe,
                title=title,
                peak=peak,
                is_meeting_app=meeting,
                outputs=outputs,
                suggested_title=suggested,
            )
        )
    apps.sort(key=lambda a: (not a.is_meeting_app, -a.peak, a.exe.lower()))
    return apps
