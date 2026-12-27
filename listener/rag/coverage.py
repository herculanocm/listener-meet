"""F6.26. O recorte da pergunta e o estado do índice antes de executar as consultas."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import JobKind
from ..store.jobs import ACTIVE
from ..store.rag import SearchFilters
from . import index, semantic

if TYPE_CHECKING:
    from collections.abc import Sequence
    from concurrent.futures import Future

    from ..store import Store
    from .citations import Citation

log = get_logger("rag.coverage")


@dataclass(frozen=True, slots=True)
class Scope:
    visible: frozenset[int]
    embedder: index.EmbedderStatus
    counts: dict[str, int] | None

    def narrow(self, filters: SearchFilters | None, requested: tuple[int, ...]) -> SearchFilters | None:
        """A IA só estreita a seleção. Uma tupla vazia nos filtros significaria liberar todas."""
        base = filters or SearchFilters()
        allowed = self.visible.intersection(requested) if requested else self.visible
        if not allowed:
            return None
        return replace(base, meeting_ids=tuple(sorted(allowed)))

    def record(self, steps: dict[str, Any], citations: Sequence[Citation]) -> None:
        if self.counts is None:
            return
        cited = {c["meeting_id"] for c in citations if c.get("meeting_id") in self.visible
                 and (c.get("cited_ms") is None or c.get("t_ms") is not None)}
        modes = {item["hibrida"] for r in steps["rodadas"] for item in r["itens"]
                 if item["tipo"] == "busca" and item["status"] == "ok"}
        sql = steps["consultas"] > steps["erros"]
        mode = "hibrida" if True in modes else "palavras" if modes else "sql" if sql else "sem_consulta"
        n = len(self.visible)
        gaps = self.counts["transcritas"] < n or self.counts["em_fila"] > 0
        missing = self.counts["com_vetores"] < n or self.counts["vetores_parciais"] > 0
        steps["cobertura"] = {
            **self.counts, "escopo": n, "citadas": len(cited), "modelo_vetores": self.embedder.model_key,
            "modo": mode, "sql": sql, "busca_lexical": False in modes,
            "parcial": gaps or (bool(modes) and (missing or False in modes)),
        }


def capture(store: Store, layer: Future[semantic.Layer], filters: SearchFilters | None) -> Scope | None:
    """Reusar a camada da sandbox. Uma falha na medição não invalida a resposta nem inventa zeros."""
    if layer.exception() is not None:
        log.warning("cobertura indisponível por falha na camada semântica")
        return None
    data = layer.result()
    visible = data.visible(filters)
    status = index.EmbedderStatus(False, "configuração de vetores indisponível", None)
    try:
        status = index.embedder_status(store)
        counts = _aggregate(store, visible, filters or SearchFilters(), status.model_key)
    except sqlite3.Error as exc:
        log.warning("cobertura indisponível (%s)", type(exc).__name__)
        return Scope(visible, status, None)
    counts["transcritas"] = sum(int(m[semantic.HAS_SPEECH]) for m in data.meetings if m[0] in visible)
    return Scope(visible, status, counts)


def _aggregate(store: Store, visible: frozenset[int], filters: SearchFilters, model: str | None) -> dict[str, int]:
    """Uma leitura. A pessoa precisa também aparecer no trecho, como na busca por palavras."""
    clause, params, _ = SearchFilters(person_ids=filters.person_ids).sql()
    row = store._q(
        f"""WITH scope AS (SELECT value AS mid FROM json_each(?)),
            chunks AS (
                SELECT c.meeting_id, COUNT(*) AS total, COUNT(v.id) AS vectors
                FROM scope s JOIN rag_chunks c ON c.meeting_id = s.mid
                LEFT JOIN rag_vectors v ON v.chunk_id = c.id AND v.model = ?
                WHERE 1 {clause} GROUP BY c.meeting_id
            )
            SELECT COUNT(*), COUNT(*) FILTER (WHERE vectors > 0),
                   COUNT(*) FILTER (WHERE vectors > 0 AND vectors < total),
                   (SELECT COUNT(DISTINCT j.meeting_id) FROM scope s JOIN processing_jobs j ON j.meeting_id = s.mid
                    WHERE j.kind = ? AND j.status IN (?, ?, ?))
            FROM chunks""",  # noqa: S608
        (json.dumps(list(visible)), model, *params, JobKind.INDEX, *ACTIVE),
    )[0]
    return dict(zip(("indexadas", "com_vetores", "vetores_parciais", "em_fila"), map(int, row), strict=True))
