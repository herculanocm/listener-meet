"""Ações da ata (`action_items`, F3 item 6): uma linha por ação com `summary_id`, `segment_id` da evidência, dono casado com
`people` quando houver, prazo absoluto devolvido pela LLM e `status` (`ActionStatus`). Mudanças humanas vão para
`revisions`; reprocessar religa `segment_id` pelo tempo em `SegmentsRepo.swap_job` (F3 item 8)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, TypedDict, cast

from ..model import ActionStatus, SummaryKind, SummaryStatus
from .core import Core, _now


def _rev(core: Core, entity: str, entity_id: int, field: str, before: Any, after: Any, author: str) -> None:
    core.insert("INSERT INTO revisions(entity, entity_id, field, before, after, author, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (entity, entity_id, field, None if before is None else str(before), None if after is None else str(after), author, _now()))


class ActionRow(TypedDict, total=False):
    id: int
    meeting_id: int
    text: str | None
    owner_person_id: int | None
    owner_text: str | None
    due: str | None
    t_ms: int | None
    status: str | None
    summary_id: int | None
    segment_id: int | None
    job_id: int | None
    created_at: str | None
    owner_name: str | None
    meeting_title: str | None
    meeting_title_llm: str | None
    started_at: str | None


@dataclass(frozen=True, slots=True)
class ActionInsert:
    meeting_id: int
    summary_id: int
    text: str
    owner_text: str | None
    owner_person_id: int | None
    due: str | None                   # AAAA-MM-DD (texto livre do prazo fica em `text` quando a LLM não resolveu)
    t_ms: int | None
    segment_id: int | None
    job_id: int | None
    status: ActionStatus = ActionStatus.OPEN


class ActionsRepo:
    def __init__(self, core: Core):
        self.core = core

    def insert_many(self, rows: list[ActionInsert]) -> list[int]:
        sql = ("INSERT INTO action_items(meeting_id, summary_id, text, owner_text, owner_person_id, due, t_ms, segment_id, job_id, "
               "status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
        with self.core.transaction():
            return [self.core.insert(sql, (a.meeting_id, a.summary_id, a.text, a.owner_text, a.owner_person_id, a.due, a.t_ms, a.segment_id,
                                           a.job_id, str(a.status), _now())) for a in rows]

    def list_for_meeting(self, meeting_id: int, summary_id: int | None = None, include_superseded: bool = False) -> list[ActionRow]:
        sql = "SELECT * FROM action_items WHERE meeting_id = ?"
        params: list[Any] = [meeting_id]
        if summary_id is not None:
            sql += " AND summary_id = ?"
            params.append(summary_id)
        if not include_superseded:
            sql += " AND (status IS NULL OR status != ?)"
            params.append(str(ActionStatus.SUPERSEDED))
        return [cast(ActionRow, dict(r)) for r in self.core.q(sql + " ORDER BY t_ms, id", tuple(params))]

    def list_open(self, person_id: int | None = None, date_from: str | None = None, date_to: str | None = None) -> list[dict[str, Any]]:
        """"Ações abertas" de todas as reuniões (U-026): só as da ata atual de cada uma, com o dono (pessoa casada ou texto
        livre), a reunião de origem (título atual e data) e o filtro de pessoa (dono) e período (data da reunião). As com
        prazo primeiro, do mais próximo ao mais distante; depois as sem prazo, das reuniões mais recentes."""
        where = ""
        params: list[Any] = [str(ActionStatus.OPEN), str(SummaryStatus.CURRENT), str(SummaryKind.MINUTES)]
        if person_id is not None:
            where += " AND a.owner_person_id = ?"
            params.append(int(person_id))
        if date_from:
            where += " AND substr(m.started_at, 1, 10) >= ?"
            params.append(date_from)
        if date_to:
            where += " AND substr(m.started_at, 1, 10) <= ?"
            params.append(date_to)
        rows = self.core.q(
            "SELECT a.id, a.meeting_id, a.text, a.owner_person_id, a.owner_text, a.due, a.t_ms, a.segment_id, a.status, "  # noqa: S608
            "p.name AS owner_name, m.title AS meeting_title, m.title_llm AS meeting_title_llm, m.started_at "
            "FROM action_items a JOIN summaries s ON s.id = a.summary_id JOIN meetings m ON m.id = a.meeting_id "
            "LEFT JOIN people p ON p.id = a.owner_person_id "
            f"WHERE a.status = ? AND s.status = ? AND s.kind = ?{where} "
            "ORDER BY (COALESCE(a.due, '') = ''), a.due, m.started_at DESC, a.id", tuple(params))
        return [dict(r) for r in rows]

    def list_open_for_people(self, person_ids: Sequence[int], *, exclude_meeting_id: int, limit: int = 25) -> list[ActionRow]:
        """F6.1 (U-193): ações abertas da ata atual de outras reuniões relevantes aos participantes (dono em `person_ids`
        ou oriundas de reuniões anteriores com os outros participantes, excluindo `is_me` da expansão por reunião para
        não puxar reuniões não relacionadas), ordenadas por prazo e data."""
        ids = sorted({int(pid) for pid in person_ids})
        if not ids or limit <= 0:
            return []
        owner_marks = ", ".join("?" for _ in ids)
        me_rows = self.core.q("SELECT id FROM people WHERE is_me = 1")
        me_ids = {int(r["id"]) for r in me_rows}
        peer_ids = [pid for pid in ids if pid not in me_ids]
        if peer_ids:
            peer_marks = ", ".join("?" for _ in peer_ids)
            cte = (
                "WITH relevant_meetings(mid) AS ("  # noqa: S608
                f"  SELECT meeting_id FROM segments WHERE person_id IN ({peer_marks}) "
                f"  UNION SELECT meeting_id FROM clusters WHERE person_id IN ({peer_marks}) "
                f"  UNION SELECT meeting_id FROM captions WHERE person_id IN ({peer_marks}) "
                f"  UNION SELECT m2.id FROM meetings m2, "
                "    json_each(CASE WHEN json_valid(m2.expected_people_json) THEN m2.expected_people_json ELSE '[]' END) je "
                f"    WHERE je.value IN ({peer_marks})"
                ") "
            )
            match_clause = (
                f"AND (a.owner_person_id IN ({owner_marks}) OR a.meeting_id IN (SELECT mid FROM relevant_meetings)) "  # noqa: S608
            )
            cte_params: tuple[Any, ...] = (*peer_ids, *peer_ids, *peer_ids, *peer_ids)
        else:
            cte = ""
            match_clause = f"AND a.owner_person_id IN ({owner_marks}) "
            cte_params = ()
        sql = (
            f"{cte}"  # noqa: S608
            "SELECT a.id, a.meeting_id, a.text, a.owner_person_id, a.owner_text, a.due, a.t_ms, a.segment_id, a.status, "
            "a.summary_id, a.job_id, a.created_at, "
            "p.name AS owner_name, m.title AS meeting_title, m.title_llm AS meeting_title_llm, m.started_at "
            "FROM action_items a JOIN summaries s ON s.id = a.summary_id JOIN meetings m ON m.id = a.meeting_id "
            "LEFT JOIN people p ON p.id = a.owner_person_id "
            "WHERE a.status = ? AND s.status = ? AND s.kind = ? AND a.meeting_id != ? "
            f"{match_clause}"
            "ORDER BY (COALESCE(a.due, '') = ''), a.due, m.started_at DESC, a.id LIMIT ?"
        )
        params: tuple[Any, ...] = (
            *cte_params,
            str(ActionStatus.OPEN), str(SummaryStatus.CURRENT), str(SummaryKind.MINUTES), int(exclude_meeting_id),
            *ids, int(limit),
        )
        return [cast(ActionRow, dict(r)) for r in self.core.q(sql, params)]

    def get(self, action_id: int) -> ActionRow | None:
        rows = self.core.q("SELECT * FROM action_items WHERE id = ?", (action_id,))
        return cast(ActionRow, dict(rows[0])) if rows else None

    def set_status(self, action_id: int, status: ActionStatus, author: str = "usuario") -> bool:
        """Recusa (False) ação superada: uma tabela desatualizada não a ressuscita (F3.1, revisão de R3-01)."""
        row = self.get(action_id)
        if row is None or str(row.get("status")) in (str(status), str(ActionStatus.SUPERSEDED)):
            return False
        with self.core.transaction():
            self.core.execute("UPDATE action_items SET status = ? WHERE id = ?", (str(status), action_id))
            _rev(self.core, "action_item", action_id, "status", row.get("status"), str(status), author)
        return True

    def set_text(self, action_id: int, text: str, author: str = "usuario") -> bool:
        row = self.get(action_id)
        if row is None or (row.get("text") or "") == text or str(row.get("status")) == ActionStatus.SUPERSEDED:
            return False
        with self.core.transaction():
            self.core.execute("UPDATE action_items SET text = ? WHERE id = ?", (text, action_id))
            _rev(self.core, "action_item", action_id, "text", row.get("text"), text, author)
        return True
