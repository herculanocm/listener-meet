"""F5.7 (L3, U-094): as Configurações do aviso de reunião sem gravação (`listener/detect/call_config.py`): as chaves e os
`Params`, as linhas de "Apps observados" (o Teams numa linha só, a dos navegadores, os acrescentados, os desligados pela
bandeja) e o que "Não avisar para o X" desliga."""
from __future__ import annotations

import logging

from listener.config.defaults import SPECS, validate_setting
from listener.detect import call_config as cfg
from listener.platform.base import KIND_BROWSER, KIND_MEETING, WatchedApp
from tests.fake_activity import FAKE_WATCHED

WATCHED = (WatchedApp("ms-teams.exe", "Teams", KIND_MEETING), WatchedApp("teams.exe", "Teams", KIND_MEETING),
           WatchedApp("zoom.exe", "Zoom", KIND_MEETING), WatchedApp("webex.exe", "Webex", KIND_MEETING),
           WatchedApp("slack.exe", "Slack", KIND_MEETING), WatchedApp("msedge.exe", "Edge", KIND_BROWSER),
           WatchedApp("chrome.exe", "Chrome", KIND_BROWSER))
DEFAULTS = tuple(SPECS[k].default_text for k in cfg.KEYS)


def _rows(apps: str = "", off: str = "") -> list[tuple[str, bool, bool]]:
    keys = cfg.exe_set(off)
    return [(r.label, r.checked(keys), r.added) for r in cfg.app_rows(WATCHED, apps, off)]


def test_the_defaults_and_the_params_of_the_rules():
    values = cfg.values_from(DEFAULTS)
    assert values == {"detect.enabled": True, "detect.seconds": 8, "detect.remind": True, "detect.apps": "", "detect.off": "",
                      "detect.other_apps": True}
    p = cfg.params_from({**values, "detect.apps": "Discord.exe", "detect.off": "Zoom.exe, WhatsApp.Root.exe"}, WATCHED)
    assert p.enabled and p.seconds == 8.0 and p.remind and p.other_apps and p.browsers
    assert p.apps == {"ms-teams.exe", "teams.exe", "zoom.exe", "webex.exe", "slack.exe", "discord.exe"}
    assert p.off == {"zoom.exe", "whatsapp.root.exe"}
    assert validate_setting("detect.seconds", "2") and validate_setting("detect.seconds", "121")
    assert validate_setting("detect.seconds", "3") is None


def test_an_invalid_saved_value_falls_back_to_the_default_with_one_warning(caplog):
    raw = list(DEFAULTS)
    raw[cfg.KEYS.index(cfg.SECONDS)] = "200"
    with caplog.at_level(logging.WARNING, logger="listener.detect.call_config"):
        values = cfg.values_from(raw)
    assert values[cfg.SECONDS] == 8 and "detect.seconds inválida" in caplog.text and "200" not in caplog.text


def test_the_rows_of_the_watched_apps():
    assert _rows() == [("Teams", True, False), ("Zoom", True, False), ("Reunião no navegador", True, False),
                       ("Webex", True, False), ("Slack", True, False)]
    rows = _rows("Discord.exe,discord.exe", "teams.exe,WhatsApp.Root.exe,Discord.exe")
    assert rows[0] == ("Teams", False, False)                                       # um executável do Teams desliga a linha
    assert rows[5:] == [("Discord", False, True), ("WhatsApp", False, False)]       # acrescentado e desligado pela bandeja (R-12)
    assert ("Chrome", False, False) in _rows("", "chrome.exe") and ("Reunião no navegador", True, False) in _rows("", "chrome.exe")
    both = _rows("", "chrome.exe,msedge.exe")
    assert ("Reunião no navegador", False, False) in both and not any(r[0] in ("Chrome", "Edge") for r in both)


def test_the_lists_come_back_from_the_screen_and_the_tray_switches_a_whole_app_off():
    rows = cfg.app_rows(WATCHED, "Discord.exe", "")
    on = {r.label: True for r in rows} | {"Teams": False, "Reunião no navegador": False}
    assert cfg.lists_from((r, on[r.label]) for r in rows) == ("Discord.exe", "chrome.exe,ms-teams.exe,msedge.exe,teams.exe")
    assert cfg.silence_names(WATCHED, "ms-teams.exe") == ("ms-teams.exe", "teams.exe")   # o Teams inteiro
    assert cfg.silence_names(WATCHED, "chrome.exe") == ("chrome.exe",)                     # só o navegador
    assert cfg.silence_names(WATCHED, "WhatsApp.Root.exe") == ("WhatsApp.Root.exe",)
    assert cfg.join(["b.exe", "A.exe", "a.exe", " "]) == "A.exe,b.exe" and cfg.names(" x.exe ,X.EXE,, y ") == ("x.exe", "y")


def test_the_fake_list_matches_the_fake_platform(platform):
    assert platform.watched_apps() == FAKE_WATCHED
