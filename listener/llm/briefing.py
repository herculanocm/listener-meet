"""Briefing pré-reunião local e termos históricos dos participantes (F6.1 Lote 1B, D-122, U-192).

Consulta puramente local em SQLite (< 10 ms, sem rede nem LLM): reúne ações abertas/atrasadas,
pontos em aberto e decisões das últimas atas (`kind='minutes'`, `status='atual'`) envolvendo os
participantes resolvidos, além de termos recorrentes de `meetings.glossary` e títulos anteriores.
Privacidade (`D-057`): nunca lê `people.email`, `people.notes` nem `meetings.notes`."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ..model import SummaryKind
from ..store import minutes_review, series_changes
from ..store.meetings import effective_title

if TYPE_CHECKING:
    from ..store import Store

GOAL_MAX_CHARS = 160
TERM_MAX_CHARS = 60
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TOKEN_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9_-]*")
_TWO_LETTER_SKIP = frozenset({
    "de", "da", "do", "em", "na", "no", "os", "as", "ao", "ou", "se", "um", "eu", "el", "la",
    "in", "on", "of", "to", "at", "by", "or", "an", "is", "it", "we", "us", "my",
})
_TITLE_STOPWORDS = frozenset({
    "reunião", "reuniao", "alinhamento", "comitê", "comite", "revisão", "revisao", "semanal",
    "mensal", "quinzenal", "diária", "diaria", "daily", "weekly", "monthly", "sync", "call",
    "meeting", "status", "update", "follow", "followup", "check", "checkin", "pauta", "ata",
    "projeto", "equipe", "time", "geral", "interno", "interna", "cliente", "clientes", "sobre",
    "para", "com", "das", "dos", "que", "uma", "uns", "umas", "por", "sem", "nos", "nas", "aos",
    "the", "and", "for", "with", "from", "this", "that", "review", "planning", "retro", "sprint",
    "kickoff", "onboarding", "checkpoint", "one", "título", "titulo", "conversa", "bate-papo",
})


@dataclass(frozen=True, slots=True)
class BriefingAction:
    action_id: int
    text: str
    owner: str
    due: str | None
    overdue: bool
    meeting_title: str


@dataclass(frozen=True, slots=True)
class BriefingPoint:
    text: str
    meeting_title: str


@dataclass(frozen=True, slots=True)
class PreMeetingBriefing:
    person_ids: tuple[int, ...]
    overdue_actions: tuple[BriefingAction, ...]
    open_actions: tuple[BriefingAction, ...]
    open_points: tuple[BriefingPoint, ...]
    decisions: tuple[BriefingPoint, ...]
    recent_meetings: tuple[str, ...]
    suggested_goal: str
    edited_minutes: tuple[BriefingPoint, ...] = ()
    confirmed_changes: tuple[dict[str, Any], ...] = ()


def _unique_ids(person_ids: Sequence[int]) -> tuple[int, ...]:
    return tuple(dict.fromkeys(int(pid) for pid in person_ids))


def _is_overdue(due: str | None, today_iso: str) -> bool:
    raw = (due or "").strip()
    return bool(_ISO_DATE_RE.match(raw)) and raw < today_iso


def _ordered_meetings(store: Store, pids: Sequence[int], *,
                      series_id: int | None = None) -> tuple[list[int], dict[int, dict[str, Any]]]:
    if series_id is not None:
        mids = set(store.series.meeting_ids(int(series_id)))
    else:
        uniq = sorted({int(pid) for pid in pids})
        if not uniq:
            return [], {}
        marks = ", ".join("?" for _ in uniq)
        rows = store._q(
            f"SELECT meeting_id AS m FROM segments WHERE person_id IN ({marks}) "  # noqa: S608
            f"UNION SELECT meeting_id FROM clusters WHERE person_id IN ({marks}) OR llm_person_id IN ({marks}) "
            f"UNION SELECT meeting_id FROM captions WHERE person_id IN ({marks}) "
            f"UNION SELECT meeting_id FROM action_items WHERE owner_person_id IN ({marks}) "
            "UNION SELECT mt.id FROM meetings mt, "
            "  json_each(CASE WHEN json_valid(mt.expected_people_json) THEN mt.expected_people_json ELSE '[]' END) je "
            f"  WHERE je.value IN ({marks})",
            (*uniq, *uniq, *uniq, *uniq, *uniq, *uniq),
        )
        mids = {int(r["m"]) for r in rows}
    if not mids:
        return [], {}
    meta = store.meetings.titles_for(mids)
    ordered = sorted(meta, key=lambda mid: (str(meta[mid].get("started_at") or ""), mid), reverse=True)
    return ordered, meta


def _collect_actions(store: Store, pid_set: set[int], meeting_ids: set[int], max_actions: int,
                     today_iso: str, *, series_id: int | None = None) -> tuple[tuple[BriefingAction, ...], tuple[BriefingAction, ...]]:
    overdue: list[BriefingAction] = []
    open_items: list[BriefingAction] = []
    for row in store.actions.list_open(series_id=series_id):
        owner_id = row.get("owner_person_id")
        mid = int(row["meeting_id"])
        if series_id is None and owner_id not in pid_set and mid not in meeting_ids:
            continue
        minutes = store.summaries.current(mid, SummaryKind.MINUTES)
        if minutes and minutes.get("pending_review"):
            continue
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        due = str(row.get("due") or "").strip() or None
        is_late = _is_overdue(due, today_iso)
        owner = str(row.get("owner_name") or row.get("owner_text") or "").strip()
        title = str(row.get("meeting_title") or row.get("meeting_title_llm") or f"Reunião {mid}").strip()
        item = BriefingAction(int(row["id"]), text, owner, due, is_late, title)
        (overdue if is_late else open_items).append(item)
    picked_overdue = tuple(overdue[:max_actions])
    remaining = max(0, max_actions - len(picked_overdue))
    return picked_overdue, tuple(open_items[:remaining])


def _extract_summary_items(data: dict[str, Any], key: str, title: str, seen: set[str],
                           out: list[BriefingPoint], limit: int) -> None:
    if len(out) >= limit:
        return
    raw_items = data.get(key)
    if not isinstance(raw_items, list):
        return
    for entry in raw_items:
        text = str(entry.get("text") if isinstance(entry, dict) else entry or "").strip()
        norm = text.casefold()
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append(BriefingPoint(text, title))
        if len(out) >= limit:
            break


def _collect_points_and_decisions(store: Store, recent_mids: Sequence[int], meta: dict[int, dict[str, Any]],
                                  max_points: int) -> tuple[tuple[BriefingPoint, ...], tuple[BriefingPoint, ...]]:
    points: list[BriefingPoint] = []
    decisions: list[BriefingPoint] = []
    seen_pts: set[str] = set()
    seen_dec: set[str] = set()
    for mid in recent_mids:
        row = store.summaries.current(mid, SummaryKind.MINUTES)
        if not row:
            continue
        data = minutes_review.points(store, row)
        title = effective_title(meta.get(mid, {})) or f"Reunião {mid}"
        _extract_summary_items(data, "open_points", title, seen_pts, points, max_points)
        _extract_summary_items(data, "decisions", title, seen_dec, decisions, max_points)
    return tuple(points), tuple(decisions)


def _trim(text: str, limit: int) -> str:
    clean = " ".join(text.split()).rstrip(".;, ")
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)].rstrip(" .;,:-") + "…"


def suggest_goal(overdue_actions: Sequence[BriefingAction], open_actions: Sequence[BriefingAction],
                 open_points: Sequence[BriefingPoint], decisions: Sequence[BriefingPoint]) -> str:
    """Sugestão curta determinística (<= 160 chars) combinando até 2 prioridades do briefing."""
    priorities: list[str] = []
    seen: set[str] = set()
    for group in (overdue_actions, open_points, open_actions, decisions):
        for item in group:
            clean = " ".join(item.text.split()).rstrip(".;, ")
            key = clean.casefold()
            if clean and key not in seen:
                seen.add(key)
                priorities.append(clean)
            if len(priorities) >= 2:
                break
        if len(priorities) >= 2:
            break
    if not priorities:
        return ""
    has_pending = bool(overdue_actions or open_actions or open_points)
    prefix = "Alinhar pendências: " if has_pending else "Retomar decisões: "
    budget = GOAL_MAX_CHARS - len(prefix)
    if len(priorities) == 1:
        return prefix + _trim(priorities[0], budget)
    first_full = priorities[0]
    second_full = priorities[1]
    if len(first_full) + 2 + len(second_full) <= budget:
        return f"{prefix}{first_full}; {second_full}"
    half = max(20, (budget - 2) // 2)
    first = _trim(first_full, min(len(first_full), max(half, budget - 2 - min(len(second_full), half))))
    rem = budget - len(first) - 2
    if rem < 16:
        return prefix + _trim(first_full, budget)
    return f"{prefix}{first}; {_trim(second_full, rem)}"


def build_briefing(store: Store, person_ids: Sequence[int], *, max_actions: int = 5, max_points: int = 4,
                   max_meetings: int = 3, series_id: int | None = None) -> PreMeetingBriefing | None:
    """Monta o briefing pré-reunião local para `person_ids` e/ou `series_id`; devolve `None` sem dados relevantes."""
    pids = _unique_ids(person_ids)
    if not pids and series_id is None:
        return None
    ordered_mids, meta = _ordered_meetings(store, pids, series_id=series_id)
    recent_mids = ordered_mids[:max_meetings]
    today_iso = datetime.now(UTC).astimezone().date().isoformat()
    overdue, open_actions = _collect_actions(store, set(pids), set(ordered_mids), max_actions, today_iso, series_id=series_id)
    open_points, decisions = _collect_points_and_decisions(store, recent_mids, meta, max_points)
    edited = tuple(BriefingPoint(str(row["text_edited"]), effective_title(meta[mid]) or f"Reunião {mid}")
                   for mid in recent_mids if (row := store.summaries.current(mid, SummaryKind.MINUTES)) and row.get("pending_review"))
    confirmed = tuple(series_changes.confirmed(store, series_id)) if series_id else ()
    if not (overdue or open_actions or open_points or decisions or edited or confirmed):
        return None
    recent_labels: list[str] = []
    for mid in recent_mids:
        info = meta.get(mid, {})
        title = effective_title(info) or f"Reunião {mid}"
        day = str(info.get("started_at") or "")[:10]
        recent_labels.append(f"{title} ({day})" if day else title)
    goal = suggest_goal(overdue, open_actions, open_points, decisions)
    return PreMeetingBriefing(pids, overdue, open_actions, open_points, decisions, tuple(recent_labels), goal, edited, confirmed)


def _title_terms(text: str | None) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    for raw in _TOKEN_RE.findall(text):
        token = raw.strip("-_")
        if len(token) < 2 or len(token) > TERM_MAX_CHARS or token.isdigit():
            continue
        folded = token.casefold()
        if folded in _TITLE_STOPWORDS:
            continue
        letters = [c for c in token if c.isalpha()]
        if not letters:
            continue
        is_acronym = all(c.isupper() for c in letters) and (len(token) >= 3 or folded not in _TWO_LETTER_SKIP)
        has_camel = any(c.isupper() for c in token[1:]) and any(c.islower() for c in token)
        is_proper = len(token) >= 3 and token[0].isupper()
        if is_acronym or has_camel or is_proper:
            out.append(token)
    return out


def collect_recent_terms(store: Store, person_ids: Sequence[int], *, max_meetings: int = 5,
                         max_terms: int = 12, series_id: int | None = None) -> tuple[str, ...]:
    """Reúne termos únicos de `series.glossary`, `meetings.glossary` e siglas/termos distintos de títulos (`title` /
    `title_llm`) das últimas reuniões dos `person_ids` ou da série, sem ler `notes` nem `email` (`D-057`)."""
    pids = _unique_ids(person_ids)
    if (not pids and series_id is None) or max_meetings <= 0 or max_terms <= 0:
        return ()
    glossary_pool: list[str] = []
    if series_id is not None:
        srow = store.series.get(int(series_id))
        if srow and srow.get("glossary"):
            glossary_pool.extend(t.strip() for t in re.split(r"[,;\n]", str(srow["glossary"])) if t.strip())
    ordered_mids, _meta = _ordered_meetings(store, pids, series_id=series_id)
    recent_mids = ordered_mids[:max_meetings]
    title_pool: list[str] = []
    for mid in recent_mids:
        meeting = store.get_meeting(mid)
        if meeting is None:
            continue
        raw_glossary = str(meeting.get("glossary") or "")
        if raw_glossary:
            glossary_pool.extend(t.strip() for t in re.split(r"[,;\n]", raw_glossary) if t.strip())
        title_pool.extend(_title_terms(meeting.get("title")))
        title_pool.extend(_title_terms(meeting.get("title_llm")))
    seen: set[str] = set()
    out: list[str] = []
    for term in (*glossary_pool, *title_pool):
        clean = term.strip()
        key = clean.casefold()
        if not key or len(clean) > TERM_MAX_CHARS or key in seen:
            continue
        seen.add(key)
        out.append(clean)
        if len(out) >= max_terms:
            break
    return tuple(out)


__all__ = [
    "GOAL_MAX_CHARS",
    "BriefingAction",
    "BriefingPoint",
    "PreMeetingBriefing",
    "build_briefing",
    "collect_recent_terms",
    "suggest_goal",
]
