"""F6.1 (U-193): reconciliação de ações abertas de reuniões anteriores na geração da ata.
Carrega ações abertas relevantes aos participantes da reunião, valida as propostas devolvidas pela LLM
(`resolved_actions`) contra os ids efetivamente enviados e os segmentos válidos, lê as propostas ainda
pendentes para a faixa da `ActionsTab` e persiste o descarte da proposta (`ignored`) em `summaries.data_json`.
Regra dura (CP3): nunca altera `action_items.status` automaticamente; só o clique explícito do usuário fecha."""
from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..model import ActionStatus, SummaryKind

if TYPE_CHECKING:
    from ..store import Store

RESOLVED_STATUSES: frozenset[str] = frozenset({str(ActionStatus.DONE), str(ActionStatus.DISCARDED)})
DEFAULT_OPEN_LIMIT = 25


@dataclass(frozen=True, slots=True)
class OpenActionRef:
    """Referência compacta de uma ação aberta anterior enviada no contexto da ata."""
    action_id: int
    text: str
    owner: str
    due: str
    meeting_date: str
    meeting_title: str


def load_open_actions(store: Store, meeting_id: int, person_ids: Collection[int], *,
                      limit: int = DEFAULT_OPEN_LIMIT, series_id: int | None = None) -> tuple[OpenActionRef, ...]:
    """Lê ações abertas de outras reuniões relevantes a `person_ids` e/ou `series_id`, sem `email` nem `notes` (D-057)."""
    if not person_ids and series_id is None:
        return ()
    rows = store.actions.list_open_for_people(list(person_ids), exclude_meeting_id=meeting_id, limit=limit, series_id=series_id)
    out: list[OpenActionRef] = []
    for r in rows:
        text = str(r.get("text") or "").strip()
        if not text:
            continue
        owner = str(r.get("owner_name") or r.get("owner_text") or "").strip()
        due = str(r.get("due") or "").strip()
        mdate = str(r.get("started_at") or "")[:10]
        title = str(r.get("meeting_title") or r.get("meeting_title_llm") or f"reunião {r['meeting_id']}").strip()
        out.append(OpenActionRef(int(r["id"]), text, owner, due, mdate, title))
    return tuple(out)


def _valid_segments(raw_ids: Any, valid_ids: set[int]) -> list[int]:
    if not isinstance(raw_ids, list):
        return []
    out: list[int] = []
    for sid in raw_ids:
        if isinstance(sid, int) and not isinstance(sid, bool) and sid in valid_ids and sid not in out:
            out.append(sid)
    return out


def validate_resolved_actions(raw: Any, sent: Sequence[OpenActionRef], valid_ids: set[int]) -> list[dict[str, Any]]:
    """Valida `resolved_actions` da LLM: só ids presentes em `sent`, status em feita/descartada, motivo não vazio e
    `segment_ids` em `valid_ids`, deduplicados por `action_id` e enriquecidos para a faixa da UI."""
    if not isinstance(raw, list) or not sent:
        return []
    sent_by_id = {ref.action_id: ref for ref in sent}
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        aid = item.get("action_id")
        if not isinstance(aid, int) or isinstance(aid, bool) or aid not in sent_by_id or aid in seen:
            continue
        status = str(item.get("status") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if status not in RESOLVED_STATUSES or not reason:
            continue
        ref = sent_by_id[aid]
        out.append({
            "action_id": aid,
            "status": status,
            "reason": reason,
            "segment_ids": _valid_segments(item.get("segment_ids"), valid_ids),
            "text": ref.text,
            "owner": ref.owner,
            "meeting_title": ref.meeting_title,
        })
        seen.add(aid)
    return out


def _minutes_data(store: Store, meeting_id: int) -> tuple[int, dict[str, Any]] | None:
    row = store.summaries.current(meeting_id, SummaryKind.MINUTES)
    if row is None or not row.get("data_json"):
        return None
    try:
        data = json.loads(str(row["data_json"]))
    except (ValueError, TypeError):
        return None
    return (int(row["id"]), data) if isinstance(data, dict) else None


def pending_proposals(store: Store, meeting_id: int) -> list[dict[str, Any]]:
    """Propostas de reconciliação da ata `atual` de `meeting_id` cujas ações ainda estão `aberta` e não foram ignoradas."""
    loaded = _minutes_data(store, meeting_id)
    if loaded is None:
        return []
    _sid, data = loaded
    raw = data.get("resolved_actions")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or item.get("ignored"):
            continue
        aid = item.get("action_id")
        status = str(item.get("status") or "").strip()
        if not isinstance(aid, int) or isinstance(aid, bool) or status not in RESOLVED_STATUSES:
            continue
        action = store.actions.get(aid)
        if action is None or str(action.get("status") or "") != str(ActionStatus.OPEN):
            continue
        proposal = dict(item)
        proposal.setdefault("text", str(action.get("text") or ""))
        proposal["action_meeting_id"] = int(action["meeting_id"])
        out.append(proposal)
    return out


def ignore_proposal(store: Store, meeting_id: int, action_id: int) -> bool:
    """Marca a proposta como ignorada em `summaries.data_json` sem tocar em `action_items` (CP3)."""
    loaded = _minutes_data(store, meeting_id)
    if loaded is None:
        return False
    summary_id, data = loaded
    raw = data.get("resolved_actions")
    if not isinstance(raw, list):
        return False
    changed = False
    for item in raw:
        if isinstance(item, dict) and item.get("action_id") == int(action_id) and not item.get("ignored"):
            item["ignored"] = True
            changed = True
    if not changed:
        return False
    with store.transaction():
        store.core.execute("UPDATE summaries SET data_json = ? WHERE id = ?",
                           (json.dumps(data, ensure_ascii=False), summary_id))
    return True


__all__ = ["DEFAULT_OPEN_LIMIT", "RESOLVED_STATUSES", "OpenActionRef", "ignore_proposal", "load_open_actions",
           "pending_proposals", "validate_resolved_actions"]
