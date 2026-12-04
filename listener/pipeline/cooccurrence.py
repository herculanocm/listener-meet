"""F6.2 (Lote 6.2C): grafo leve de co-participação para priorizar candidatos de identificação.

Usa os clusters já decididos (`auto` e `confirmado`, sem mescla) em reuniões passadas para contar com quem os participantes
âncora da reunião atual costumam falar, excluindo `is_me = 1` das âncoras efetivas para que o próprio usuário não conecte o
banco inteiro igualmente. Em empate (ou sem âncoras além de `is_me`), desempata pela frequência de participação em reuniões
distintas e depois pelo nome.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING

from ..model import ClusterStatus

if TYPE_CHECKING:
    from ..store import Store

CLUSTERS_SCHEMA = 4
DEFAULT_CAP = 40
_DECIDED = (str(ClusterStatus.AUTO), str(ClusterStatus.CONFIRMED))

_COOCCURRENCE_SQL = (
    "WITH all_anchors AS ("
    "  SELECT CAST(value AS INTEGER) AS id FROM json_each(?)"
    "), effective_anchors AS ("
    "  SELECT p.id FROM people p"
    "  JOIN all_anchors aa ON aa.id = p.id"
    "  WHERE p.is_me = 0"
    "), anchor_meetings AS ("
    "  SELECT DISTINCT c.meeting_id FROM clusters c"
    "  JOIN effective_anchors ea ON ea.id = c.person_id"
    "  WHERE c.status IN (?, ?) AND c.merged_into IS NULL"
    "    AND (? IS NULL OR c.meeting_id != ?)"
    ") "
    "SELECT c.person_id, COUNT(DISTINCT c.meeting_id) AS score "
    "FROM clusters c "
    "JOIN anchor_meetings am ON am.meeting_id = c.meeting_id "
    "WHERE c.status IN (?, ?) AND c.merged_into IS NULL AND c.person_id IS NOT NULL "
    "  AND c.person_id NOT IN (SELECT id FROM all_anchors) "
    "GROUP BY c.person_id"
)

_SERIES_COOCCURRENCE_SQL = (
    "WITH all_anchors AS ("
    "  SELECT CAST(value AS INTEGER) AS id FROM json_each(?)"
    "), effective_anchors AS ("
    "  SELECT p.id FROM people p"
    "  JOIN all_anchors aa ON aa.id = p.id"
    "  WHERE p.is_me = 0"
    "), anchor_meetings AS ("
    "  SELECT DISTINCT c.meeting_id FROM clusters c"
    "  JOIN effective_anchors ea ON ea.id = c.person_id"
    "  WHERE c.status IN (?, ?) AND c.merged_into IS NULL"
    "    AND (? IS NULL OR c.meeting_id != ?)"
    "  UNION"
    "  SELECT m.id FROM meetings m WHERE m.series_id = ? AND (? IS NULL OR m.id != ?)"
    ") "
    "SELECT c.person_id, COUNT(DISTINCT c.meeting_id) AS score "
    "FROM clusters c "
    "JOIN anchor_meetings am ON am.meeting_id = c.meeting_id "
    "WHERE c.status IN (?, ?) AND c.merged_into IS NULL AND c.person_id IS NOT NULL "
    "  AND c.person_id NOT IN (SELECT id FROM all_anchors) "
    "GROUP BY c.person_id"
)

_RECENT_SQL = (
    "SELECT person_id, COUNT(DISTINCT meeting_id) AS n FROM clusters "
    "WHERE status IN (?, ?) AND merged_into IS NULL AND person_id IS NOT NULL "
    "  AND (? IS NULL OR meeting_id != ?) "
    "GROUP BY person_id"
)


def cooccurrence_scores(store: Store, anchor_ids: Collection[int], *, exclude_meeting_id: int | None = None,
                        series_id: int | None = None) -> dict[int, int]:
    """Em 1 consulta SQL, conta em quantas reuniões passadas (dos âncoras ou da mesma série) cada outro `person_id` falou."""
    anchors = sorted({int(pid) for pid in anchor_ids})
    sid = int(series_id) if (series_id is not None and store.schema_version() >= 14) else None
    if (not anchors and sid is None) or store.schema_version() < CLUSTERS_SCHEMA:
        return {}
    if sid is not None:
        rows = store._q(
            _SERIES_COOCCURRENCE_SQL,
            (json.dumps(anchors), *_DECIDED, exclude_meeting_id, exclude_meeting_id,
             sid, exclude_meeting_id, exclude_meeting_id, *_DECIDED),
        )
    else:
        rows = store._q(
            _COOCCURRENCE_SQL,
            (json.dumps(anchors), *_DECIDED, exclude_meeting_id, exclude_meeting_id, *_DECIDED),
        )
    return {int(r[0]): int(r[1]) for r in rows}


def recent_participation_counts(store: Store, *, exclude_meeting_id: int | None = None) -> dict[int, int]:
    """Conta em quantas reuniões distintas cada `person_id` falou (clusters decididos), para desempate."""
    if store.schema_version() < CLUSTERS_SCHEMA:
        return {}
    rows = store._q(_RECENT_SQL, (*_DECIDED, exclude_meeting_id, exclude_meeting_id))
    return {int(r[0]): int(r[1]) for r in rows}


def rank_candidates[T](
    store: Store,
    people: Sequence[T],
    anchor_ids: Collection[int],
    *,
    get_id: Callable[[T], int],
    get_name: Callable[[T], str],
    exclude_meeting_id: int | None = None,
    series_id: int | None = None,
    cap: int = DEFAULT_CAP,
) -> tuple[list[T], dict[int, int]]:
    """Ordena candidatos: âncoras primeiro, depois co-participação DESC (incl. série), frequência DESC e nome ASC."""
    if not people:
        return [], {}
    anchors = {int(pid) for pid in anchor_ids}
    co_scores = cooccurrence_scores(store, anchors, exclude_meeting_id=exclude_meeting_id, series_id=series_id)
    recent = recent_participation_counts(store, exclude_meeting_id=exclude_meeting_id)

    def _key(item: T) -> tuple[int, int, int, str]:
        pid = int(get_id(item))
        return (0 if pid in anchors else 1, -co_scores.get(pid, 0), -recent.get(pid, 0), get_name(item).casefold())

    ordered = sorted(people, key=_key)
    anchor_count = sum(1 for item in ordered if int(get_id(item)) in anchors)
    limit = max(int(cap), anchor_count)
    return ordered[:limit], co_scores


__all__ = ["CLUSTERS_SCHEMA", "DEFAULT_CAP", "cooccurrence_scores", "rank_candidates", "recent_participation_counts"]
