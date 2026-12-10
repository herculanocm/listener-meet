"""F6.17: extração e validação do título de reunião a partir do título de janela do Microsoft Teams.

Puro e multiplataforma (CP15): sem chamadas de SO e sem registro de títulos em log (D-053)."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

TEAMS_EXES: frozenset[str] = frozenset({"ms-teams.exe", "teams.exe"})
BROWSER_EXES: frozenset[str] = frozenset({
    "msedge.exe",
    "chrome.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
    "vivaldi.exe",
})
MAX_TITLE_LEN = 160

_NAV_SECTIONS: frozenset[str] = frozenset({
    "chat",
    "bate-papo",
    "atividade",
    "activity",
    "calendario",
    "calendar",
    "equipes",
    "teams",
    "chamadas",
    "calls",
    "arquivos",
    "files",
    "aplicativos",
    "apps",
    "configuracoes",
    "settings",
    "onedrive",
    "feed",
    "planner",
    "approvals",
    "aprovacoes",
    "shifts",
    "turnos",
    "meet",
    "reunir",
    "copilot",
})

_GENERIC_TITLES: frozenset[str] = frozenset({
    "microsoft teams",
    "teams",
    "reuniao",
    "meeting",
    "chamada",
    "call",
    "nova reuniao",
    "new meeting",
    "meeting compact view",
    "exibicao compacta da reuniao",
    "chamada em espera",
    "call on hold",
    "sharing control bar",
    "barra de controle de compartilhamento",
    "notificacao",
    "notification",
})

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u200e\u200f]")
_UNREAD_PREFIX_RE = re.compile(r"^\(\d+\+?\)\s+")
_BROWSER_SUFFIX_RE = re.compile(
    r"(?:\s*[-\N{EN DASH}\N{EM DASH}]\s*(?:Perfil|Profile)\s+\d+)?\s*[-\N{EN DASH}\N{EM DASH}]\s*"
    r"(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Brave|Opera|Vivaldi)\s*$",
    re.IGNORECASE,
)
_TEAMS_SUFFIX_RE = re.compile(
    r"\s*[|\-\N{EN DASH}\N{EM DASH}]\s*Microsoft Teams(?:\s+classic)?(?:\s*\([^)]*\))?\s*$",
    re.IGNORECASE,
)
_WORK_SCHOOL_RE = re.compile(r"\s*\((?:Work or school|Trabalho ou escola)\)\s*$", re.IGNORECASE)


def _norm(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_like = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(ascii_like.split()).strip().lower()


def _strip_zero_width(text: str) -> str:
    return " ".join(_ZERO_WIDTH_RE.sub("", text).split()).strip()


def clean_teams_title(raw: str, *, is_browser: bool = False) -> str:
    """Limpa o título de uma janela do Microsoft Teams; devolve vazio se for aba de navegação ou genérico."""
    cleaned = _strip_zero_width(raw)
    if not cleaned:
        return ""
    if is_browser:
        cleaned = _BROWSER_SUFFIX_RE.sub("", cleaned).strip()
    cleaned = _UNREAD_PREFIX_RE.sub("", cleaned).strip()
    without_teams = _TEAMS_SUFFIX_RE.sub("", cleaned).strip()
    had_teams_suffix = without_teams != cleaned
    cleaned = _WORK_SCHOOL_RE.sub("", without_teams).strip()
    if is_browser and not had_teams_suffix:
        return ""
    cleaned = _UNREAD_PREFIX_RE.sub("", cleaned).strip()
    if not cleaned:
        return ""
    parts = [p.strip() for p in cleaned.split("|")]
    if _norm(parts[0]) in _NAV_SECTIONS:
        return ""
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) < 2 or _norm(cleaned) in _GENERIC_TITLES:
        return ""
    return cleaned[:MAX_TITLE_LEN].rstrip()


def extract_meeting_title(exe: str, window_titles: Sequence[str]) -> str:
    """Devolve o primeiro título válido de reunião para o executável informado, ou string vazia."""
    low = exe.strip().lower()
    if low in TEAMS_EXES:
        is_browser = False
    elif low in BROWSER_EXES:
        is_browser = True
    else:
        return ""
    for raw in window_titles:
        if extracted := clean_teams_title(raw, is_browser=is_browser):
            return extracted
    return ""
