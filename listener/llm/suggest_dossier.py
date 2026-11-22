"""F5.20 (U-161) e F6.1 (D-122): o dossiê vivo dos participantes (ações abertas, decisões e pontos em aberto recentes das
atas anteriores e últimas reuniões compartilhadas), sem LLM e sem `email`/`notes` (`D-057`)."""
from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING

from ..model import SummaryKind, SummaryStatus
from .suggest_compact import clip

if TYPE_CHECKING:
    from ..store import Store

DOSSIER_MAX_CHARS = 1_500
DOSSIER_MAX_ACTIONS = 12
DOSSIER_MAX_MEETINGS = 3
DOSSIER_MAX_DECISIONS = 3
DOSSIER_MAX_OPEN_POINTS = 3
DOSSIER_ITEM_CHARS = 180
DOSSIER_SUMMARY_SCAN = 10


def _open_action_lines(store: Store, owners: set[int]) -> list[str]:
    if not owners:
        return []
    lines: list[str] = []
    for a in store.actions.list_open():
        if a.get("owner_person_id") not in owners:
            continue
        title = a.get("meeting_title") or a.get("meeting_title_llm") or f"reunião {a['meeting_id']}"
        owner = a.get("owner_name") or a.get("owner_text") or "sem dono"
        lines.append(f"- Ação aberta: {a.get('text') or ''} · dono: {owner} · prazo: {a.get('due') or 'sem prazo'} · reunião: {title} "
                     f"({str(a.get('started_at') or '')[:10]})")
        if len(lines) >= DOSSIER_MAX_ACTIONS:
            break
    return lines


def _extract_texts(items: object) -> list[str]:
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items:
        raw = item.get("text") if isinstance(item, dict) else item if isinstance(item, str) else ""
        flat = " ".join(str(raw or "").split())
        if flat:
            out.append(clip(flat, DOSSIER_ITEM_CHARS))
    return out


def _recent_minutes_lines(store: Store, meeting_ids: Sequence[int]) -> list[str]:
    """Lê em lote as atas atuais (`kind='minutes'`, `status='atual'`) das reuniões dos participantes e extrai até 3 decisões
    e 3 pontos em aberto recentes de `data_json` (nunca `email`, nunca `notes`, D-057)."""
    if not meeting_ids:
        return []
    marks = ",".join("?" * len(meeting_ids))
    rows = store.core.q(
        f"SELECT s.meeting_id, s.data_json, m.title, m.title_llm, m.started_at "  # noqa: S608
        f"FROM summaries s JOIN meetings m ON m.id = s.meeting_id "
        f"WHERE s.meeting_id IN ({marks}) AND s.kind = ? AND s.status = ? "
        f"ORDER BY m.started_at DESC, s.meeting_id DESC, s.id DESC",
        (*[int(i) for i in meeting_ids], str(SummaryKind.MINUTES), str(SummaryStatus.CURRENT)),
    )
    decisions: list[str] = []
    open_points: list[str] = []
    seen_meetings: set[int] = set()
    seen_dec: set[str] = set()
    seen_open: set[str] = set()
    for row in rows:
        mid = int(row["meeting_id"])
        if mid in seen_meetings:
            continue
        seen_meetings.add(mid)
        try:
            data = json.loads(str(row["data_json"] or "{}"))
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        title = row["title"] or row["title_llm"] or f"reunião {mid}"
        date = str(row["started_at"] or "")[:10]
        tag = f"{title} ({date})" if date else str(title)
        for text in _extract_texts(data.get("decisions")):
            key = text.casefold()
            if len(decisions) < DOSSIER_MAX_DECISIONS and key not in seen_dec:
                seen_dec.add(key)
                decisions.append(f"- Decisão recente: {text} · reunião: {tag}")
        for text in _extract_texts(data.get("open_points")):
            key = text.casefold()
            if len(open_points) < DOSSIER_MAX_OPEN_POINTS and key not in seen_open:
                seen_open.add(key)
                open_points.append(f"- Ponto em aberto: {text} · reunião: {tag}")
        if len(decisions) >= DOSSIER_MAX_DECISIONS and len(open_points) >= DOSSIER_MAX_OPEN_POINTS:
            break
    return decisions + open_points


def _recent_meeting_ids(store: Store, participants: set[int], exclude_meeting_id: int) -> list[int]:
    ids: set[int] = set()
    for pid in sorted(participants):
        ids.update(store.people.meetings_of(pid))
    ids.discard(exclude_meeting_id)
    return sorted(ids, reverse=True)


def dossier_text(store: Store, meeting_id: int, *, extra_person_ids: Collection[int] = ()) -> str:
    """U-161 / F6.1: ações abertas dos participantes (esperados + reconhecidos ao vivo + "Você"), decisões e pontos em aberto
    recentes das atas anteriores e as três últimas reuniões compartilhadas; vazio sem nada; cortado no fim de uma linha em
    1.500 caracteres. Só leitura; nenhuma chamada à LLM; nunca `email` nem `notes` (D-057)."""
    meeting = store.get_meeting(meeting_id)
    if meeting is None:
        return ""
    try:
        expected = [int(x) for x in json.loads(str(meeting.get("expected_people_json") or "[]"))]
    except (ValueError, TypeError):
        expected = []
    me = store.get_me()
    me_id = int(me["id"]) if me else None
    extra = [int(x) for x in extra_person_ids if isinstance(x, int) and not isinstance(x, bool) and x > 0]
    participants = (set(expected) | set(extra)) - ({me_id} if me_id is not None else set())
    owners = participants | ({me_id} if me_id is not None else set())
    lines = _open_action_lines(store, owners)
    if participants:
        recent_ids = _recent_meeting_ids(store, participants, meeting_id)
        lines.extend(_recent_minutes_lines(store, recent_ids[:DOSSIER_SUMMARY_SCAN]))
        parts = []
        for mid in recent_ids[:DOSSIER_MAX_MEETINGS]:
            m = store.get_meeting(mid)
            if m is not None:
                parts.append(f"{m.get('title') or m.get('title_llm') or f'reunião {mid}'} ({str(m.get('started_at') or '')[:10]})")
        if parts:
            lines.append("Últimas reuniões com estes participantes: " + "; ".join(parts))
    out: list[str] = []
    total = 0
    for line in lines:
        extra_len = len(line) + (1 if out else 0)
        if total + extra_len > DOSSIER_MAX_CHARS:
            break
        out.append(line)
        total += extra_len
    return "\n".join(out)


__all__ = ["DOSSIER_MAX_ACTIONS", "DOSSIER_MAX_CHARS", "DOSSIER_MAX_DECISIONS", "DOSSIER_MAX_MEETINGS",
           "DOSSIER_MAX_OPEN_POINTS", "dossier_text"]
