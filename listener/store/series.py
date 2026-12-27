"""Repositório de Séries / Projetos para agrupar reuniões recorrentes (F6.11, v14, CP3, CP9).

Privacidade: logs carregam apenas `series_id` e contagens, nunca o nome ou a descrição da série.
Exclusão: `ON DELETE SET NULL` desvincula reuniões sem apagar nenhuma reunião, transcrição ou ata (CP3).
"""
from __future__ import annotations

from typing import Any, TypedDict, cast

from ..llm.minutes_templates import normalize_template_id
from ..log import get_logger
from ..model import SummaryKind, SummaryStatus
from .core import Core, _now
from .rag_signatures import bump_vector_version

log = get_logger("store.series")

MAX_NAME_CHARS = 120
MAX_DESC_CHARS = 500
MAX_TEXT_CHARS = 1500
_UNSET = object()


class SeriesNameConflictError(Exception):
    """Já existe outra série com este nome (comparação case-insensitive)."""


class SeriesRow(TypedDict, total=False):
    id: int
    name: str
    description: str | None
    glossary: str | None
    default_participants: str | None
    minutes_template: str | None
    created_at: str
    updated_at: str
    meetings_count: int


def _clean_name(raw: str) -> str:
    name = " ".join((raw or "").split())
    if not name:
        raise ValueError("informe o nome da série")
    if len(name) > MAX_NAME_CHARS:
        raise ValueError(f"o nome da série passa de {MAX_NAME_CHARS} caracteres")
    return name


def _clean_opt(raw: Any, limit: int) -> str | None:
    if raw is None:
        return None
    val = str(raw).strip()
    if not val:
        return None
    if len(val) > limit:
        raise ValueError(f"texto acima do limite de {limit} caracteres")
    return val


class SeriesRepo:
    def __init__(self, core: Core):
        self.core = core

    def _check_unique(self, name: str, *, exclude_id: int | None = None) -> None:
        key = name.casefold()
        for row in self.core.q("SELECT id, name FROM series"):
            rid = int(row["id"])
            if exclude_id is not None and rid == exclude_id:
                continue
            if str(row["name"]).strip().casefold() == key:
                raise SeriesNameConflictError("já existe uma série com este nome")

    def list_all(self) -> list[SeriesRow]:
        """Lista todas as séries com a contagem de reuniões vinculadas numa única consulta SQL."""
        if self.core.main_version < 14:
            return []
        rows = self.core.q(
            "SELECT s.id, s.name, s.description, s.glossary, s.default_participants, s.minutes_template, "
            "s.created_at, s.updated_at, COUNT(m.id) AS meetings_count "
            "FROM series s LEFT JOIN meetings m ON m.series_id = s.id "
            "GROUP BY s.id ORDER BY LOWER(s.name), s.id"
        )
        return [cast(SeriesRow, dict(r)) for r in rows]

    def get(self, series_id: int) -> SeriesRow | None:
        if self.core.main_version < 14:
            return None
        rows = self.core.q(
            "SELECT s.id, s.name, s.description, s.glossary, s.default_participants, s.minutes_template, "
            "s.created_at, s.updated_at, COUNT(m.id) AS meetings_count "
            "FROM series s LEFT JOIN meetings m ON m.series_id = s.id "
            "WHERE s.id = ? GROUP BY s.id",
            (int(series_id),),
        )
        return cast(SeriesRow, dict(rows[0])) if rows else None

    def exists(self, series_id: int) -> bool:
        if self.core.main_version < 14:
            return False
        return bool(self.core.q("SELECT 1 FROM series WHERE id = ?", (int(series_id),)))

    def create(
        self,
        name: str,
        *,
        description: str | None = None,
        glossary: str | None = None,
        default_participants: str | None = None,
        minutes_template: str | None = None,
    ) -> int:
        clean_name = _clean_name(name)
        desc = _clean_opt(description, MAX_DESC_CHARS)
        gloss = _clean_opt(glossary, MAX_TEXT_CHARS)
        parts = _clean_opt(default_participants, MAX_TEXT_CHARS)
        raw_tpl = None if minutes_template is None else str(minutes_template)
        tpl = normalize_template_id(raw_tpl, allow_none=True)
        now = _now()
        with self.core.transaction():
            self._check_unique(clean_name)
            sid = self.core.insert(
                "INSERT INTO series(name, description, glossary, default_participants, minutes_template, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (clean_name, desc, gloss, parts, tpl, now, now),
            )
        log.info("série %d criada", sid)
        return sid

    def update(
        self,
        series_id: int,
        *,
        name: Any = _UNSET,
        description: Any = _UNSET,
        glossary: Any = _UNSET,
        default_participants: Any = _UNSET,
        minutes_template: Any = _UNSET,
    ) -> bool:
        sid = int(series_id)
        cur = self.get(sid)
        if cur is None:
            raise KeyError(f"série {sid} não encontrada")
        sets: list[str] = []
        params: list[Any] = []
        new_name: str | None = None
        if name is not _UNSET:
            new_name = _clean_name(str(name or ""))
            sets.append("name = ?")
            params.append(new_name)
        if description is not _UNSET:
            sets.append("description = ?")
            params.append(_clean_opt(description, MAX_DESC_CHARS))
        if glossary is not _UNSET:
            sets.append("glossary = ?")
            params.append(_clean_opt(glossary, MAX_TEXT_CHARS))
        if default_participants is not _UNSET:
            sets.append("default_participants = ?")
            params.append(_clean_opt(default_participants, MAX_TEXT_CHARS))
        if minutes_template is not _UNSET:
            raw_tpl = None if minutes_template is None else str(minutes_template)
            sets.append("minutes_template = ?")
            params.append(normalize_template_id(raw_tpl, allow_none=True))
        if not sets:
            return False
        sets.append("updated_at = ?")
        params.append(_now())
        params.append(sid)
        with self.core.transaction():
            if new_name is not None:
                self._check_unique(new_name, exclude_id=sid)
            n = self.core.execute(f"UPDATE series SET {', '.join(sets)} WHERE id = ?", tuple(params))  # noqa: S608
        if n:
            log.info("série %d atualizada", sid)
        return n > 0

    def delete(self, series_id: int) -> tuple[bool, list[int]]:
        """Exclui a série desvinculando as reuniões (`ON DELETE SET NULL`, CP3). Retorna `(apagou, ids_desvinculados)`."""
        sid = int(series_id)
        with self.core.transaction():
            mids = [int(r["id"]) for r in self.core.q("SELECT id FROM meetings WHERE series_id = ?", (sid,))]
            n = self.core.execute("DELETE FROM series WHERE id = ?", (sid,))
            if n and mids:
                bump_vector_version(self.core)
        if n:
            log.info("série %d excluída (%d reunião(ões) desvinculada(s))", sid, len(mids))
        return n > 0, mids

    def memory_history(self, series_id: int) -> list[dict[str, Any]]:
        """F6.23. Inclui lacunas e desempata pelo ID, sem carregar textos de atas antigas."""
        rows = self.core.q(
            "SELECT m.id, m.title, m.title_llm, m.started_at, EXISTS (SELECT 1 FROM summaries s "
            "WHERE s.meeting_id=m.id AND s.kind=? AND s.status=?) AS has_minutes "
            "FROM meetings m WHERE m.series_id=? ORDER BY julianday(m.started_at) DESC, m.id DESC",
            (SummaryKind.MINUTES, SummaryStatus.CURRENT, series_id))
        return [dict(r) for r in rows]

    def meeting_ids(self, series_id: int) -> list[int]:
        if self.core.main_version < 14:
            return []
        rows = self.core.q("SELECT id FROM meetings WHERE series_id = ? ORDER BY started_at DESC, id DESC", (int(series_id),))
        return [int(r["id"]) for r in rows]


__all__ = ["MAX_DESC_CHARS", "MAX_NAME_CHARS", "MAX_TEXT_CHARS", "SeriesNameConflictError", "SeriesRepo", "SeriesRow"]
