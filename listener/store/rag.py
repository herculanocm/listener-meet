"""Base consultável (F5, v8): `rag_chunks` (trechos da reunião; `rag_fts` acompanha pelos gatilhos), `rag_vectors` (um vetor
float32 normalizado e a assinatura binária por trecho e modelo) e `rag_models` (a média `mu` de cada modelo). Só SQL: montar
trechos, comparar e calcular vetores e assinaturas é de `listener/rag/`. O índice é derivado e refeito (CP3: a reunião e a
transcrição nunca saem daqui); apagar a reunião leva trechos, FTS e vetores pela cascata. L3: a busca por palavra (FTS5 com
os filtros, `snippet()` com marcadores que `rag.fts` troca por negrito depois do `html.escape`), os ids que passam nos
filtros (a referência SQL do filtro da busca por sentido) e as linhas dos trechos achados com a reunião.
F5.18 (PF-19): `rag.vector_version` é o contador da versão do índice, incrementado (`bump_vector_version`, na transação em
curso) por todo caminho que cria ou remove vetores ou muda o que a busca por sentido guarda deles (trechos, pessoas, a
cascata da reunião); o cache das assinaturas do app o compara (`get_setting`, 4 µs) em vez de contar o índice a cada busca.
`signatures` lê, numa consulta só e sem `row_factory`, as assinaturas com a reunião e as pessoas de cada vetor (CSR), e
`meeting_dates` as datas das reuniões: os filtros da busca viram máscaras numpy (`rag.filters`)."""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any, NamedTuple, TypedDict, cast

import numpy as np

from ..model import PIPELINE_JOB_KINDS, ChunkKind, JobStatus
from .core import Core, _now
from .rag_signatures import VECTOR_VERSION_KEY, SignatureRows, bump_vector_version, empty_signature_rows, people_csr

BATCH = 500                     # ids por instrução (`IN (...)` abaixo do limite de variáveis do SQLite)
SNIPPET_OPEN, SNIPPET_CLOSE = "\x02", "\x03"   # marcadores do `snippet()` (char(2), char(3)): negrito só depois do escape
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class RagChunkRow(TypedDict, total=False):
    id: int
    meeting_id: int
    kind: str
    t_start_ms: int | None
    t_end_ms: int | None
    seg_first: int | None
    seg_last: int | None
    title: str | None
    speakers: str | None
    person_ids: str | None
    text: str
    text_hash: str
    job_id: int | None
    created_at: str


class RagModelRow(TypedDict, total=False):
    model: str
    dim: int
    mu: np.ndarray | None
    mu_n: int
    backfill: int                # 1 = confirmado para completar as reuniões antigas ("reindexar agora", R5-09)
    updated_at: str


@dataclass(frozen=True, slots=True)
class ChunkInsert:
    meeting_id: int
    kind: str
    t_start_ms: int | None
    t_end_ms: int | None
    seg_first: int | None
    seg_last: int | None
    title: str
    speakers: str
    person_ids: tuple[int, ...]
    text: str
    text_hash: str
    job_id: int | None


@dataclass(frozen=True, slots=True)
class ChunkMeta:
    """O que muda num trecho mantido pelo diff sem mexer no texto (e, portanto, sem tocar os vetores). F5.18 (PF-29): `text_hash`
    é o hash novo de um trecho casado pelo hash legado (a migração no lugar) e `title` o título novo de um trecho de
    transcrição mantido depois de renomear a reunião (o gatilho refaz só a linha dele no FTS); None = como está."""
    chunk_id: int
    t_start_ms: int | None
    t_end_ms: int | None
    seg_first: int | None
    seg_last: int | None
    person_ids: tuple[int, ...]
    job_id: int | None
    text_hash: str | None = None
    title: str | None = None


@dataclass(frozen=True, slots=True)
class VectorInsert:
    chunk_id: int
    text_hash: str                 # o vetor só entra se o trecho ainda existe com este hash (F5A-18)
    vector: bytes                  # float32 normalizado
    sig: bytes                     # sinal de v - mu, empacotado


@dataclass(frozen=True, slots=True)
class SearchFilters:
    """Filtros da busca (F5 item 4: pessoa, período, reunião; F6.1: exclusão de reuniões; F6.11: série), aplicados nas duas
    listas antes do top-k: pessoas (qualquer uma delas no trecho, por `json_each` em `person_ids`), período pela data da reunião
    (`AAAA-MM-DD`, inclusivo nas duas pontas), reuniões incluídas, reuniões excluídas e `series_id`. Vazio = sem filtro."""
    person_ids: tuple[int, ...] = ()
    date_from: str | None = None
    date_to: str | None = None
    meeting_ids: tuple[int, ...] = ()
    exclude_meeting_ids: tuple[int, ...] = ()
    series_id: int | None = None

    def __post_init__(self) -> None:
        for d in (self.date_from, self.date_to):
            if d is not None and not DATE_RE.match(d):
                raise ValueError(f"data do filtro fora do formato AAAA-MM-DD: {d!r}")

    @property
    def active(self) -> bool:
        return bool(self.person_ids or self.date_from or self.date_to or self.meeting_ids
                    or self.exclude_meeting_ids or self.series_id is not None)

    def sql(self) -> tuple[str, tuple[Any, ...], bool]:
        """(" AND ..." sobre `c` = `rag_chunks` e `m` = `meetings`, parâmetros, precisa do JOIN com `meetings`)."""
        parts: list[str] = []
        params: list[Any] = []
        if self.meeting_ids:
            parts.append(f"c.meeting_id IN ({','.join('?' * len(self.meeting_ids))})")
            params += [int(i) for i in self.meeting_ids]
        if self.exclude_meeting_ids:
            parts.append(f"c.meeting_id NOT IN ({','.join('?' * len(self.exclude_meeting_ids))})")
            params += [int(i) for i in self.exclude_meeting_ids]
        if self.person_ids:
            marks = ",".join("?" * len(self.person_ids))
            parts.append(f"EXISTS (SELECT 1 FROM json_each(c.person_ids) p WHERE p.value IN ({marks}))")  # noqa: S608
            params += [int(i) for i in self.person_ids]
        if self.date_from:
            parts.append("substr(m.started_at, 1, 10) >= ?")
            params.append(self.date_from)
        if self.date_to:
            parts.append("substr(m.started_at, 1, 10) <= ?")
            params.append(self.date_to)
        if self.series_id is not None:
            parts.append("m.series_id = ?")
            params.append(int(self.series_id))
        return "".join(f" AND {p}" for p in parts), tuple(params), bool(self.date_from or self.date_to or self.series_id is not None)


class FtsHit(NamedTuple):
    chunk_id: int
    rank: float                  # bm25 com pesos (menor = melhor)
    snippet: str | None          # texto com SNIPPET_OPEN/SNIPPET_CLOSE em volta dos termos; None sem `snippet_tokens`


def person_ids_json(ids: Iterable[int]) -> str:
    return json.dumps(sorted({int(i) for i in ids}))


def blob_to_vec(blob: bytes | memoryview | None) -> np.ndarray | None:
    return None if blob is None else np.frombuffer(bytes(blob), np.float32).copy()


class RagRepo:
    def __init__(self, core: Core):
        self.core = core

    # ---------------------------------------------------------------- trechos
    def list_chunks(self, meeting_id: int) -> list[RagChunkRow]:
        rows = self.core.q("SELECT * FROM rag_chunks WHERE meeting_id = ? ORDER BY id", (meeting_id,))
        return [cast(RagChunkRow, dict(r)) for r in rows]

    def get_chunk(self, chunk_id: int) -> RagChunkRow | None:
        rows = self.core.q("SELECT * FROM rag_chunks WHERE id = ?", (chunk_id,))
        return cast(RagChunkRow, dict(rows[0])) if rows else None

    def bump_version(self) -> int:
        """O contador do índice (`rag.vector_version`, F5.18 PF-19): chamado por todo caminho que cria ou remove vetores ou muda
        o que a busca guarda deles; o cache das assinaturas recarrega quando ele muda."""
        return bump_vector_version(self.core)

    def index_version(self) -> int:
        """O valor atual do contador (0 num banco anterior a ele): lido a cada busca, em vez de contar o índice."""
        rows = self.core.q("SELECT value FROM settings WHERE key = ?", (VECTOR_VERSION_KEY,))
        try:
            return int(rows[0][0]) if rows else 0
        except (TypeError, ValueError):
            return 0

    def insert_chunks(self, rows: Sequence[ChunkInsert]) -> list[int]:
        """Na transação de quem chama (o `sync_text` faz ler, comparar e gravar numa só); o gatilho alimenta o FTS."""
        now = _now()
        ids = [self.core.insert(
            "INSERT INTO rag_chunks(meeting_id, kind, t_start_ms, t_end_ms, seg_first, seg_last, title, speakers, person_ids, text, "
            "text_hash, job_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (c.meeting_id, c.kind, c.t_start_ms, c.t_end_ms, c.seg_first, c.seg_last, c.title, c.speakers, person_ids_json(c.person_ids),
             c.text, c.text_hash, c.job_id, now)) for c in rows]
        if ids:
            self.bump_version()                      # a contagem de trechos sem vetor ("índice incompleto") sai do cache
        return ids

    def update_meta(self, rows: Sequence[ChunkMeta]) -> int:
        """Tempos, segmentos, pessoas e job novos dos trechos mantidos; o gatilho do FTS só dispara em título, falantes e texto.
        F5.18 (PF-29): o `text_hash` migrado vai numa instrução à parte (fora do gatilho; `rag_vectors` não o guarda) e o título
        novo noutra, só para os trechos em que mudou (cada `UPDATE OF title` refaz a linha do FTS, mesmo com o valor igual); a
        versão dos vetores só sobe se as pessoas de algum trecho mudaram (R-03: cada subida relê as assinaturas na busca)."""
        c = self.core.conn()
        c.executemany(
            "UPDATE rag_chunks SET t_start_ms = ?, t_end_ms = ?, seg_first = ?, seg_last = ?, job_id = ? WHERE id = ?",
            [(m.t_start_ms, m.t_end_ms, m.seg_first, m.seg_last, m.job_id, m.chunk_id) for m in rows])
        people = c.executemany("UPDATE rag_chunks SET person_ids = ? WHERE id = ? AND person_ids IS NOT ?",
                               [(person_ids_json(m.person_ids), m.chunk_id, person_ids_json(m.person_ids)) for m in rows])
        if hashes := [(m.text_hash, m.chunk_id) for m in rows if m.text_hash is not None]:
            c.executemany("UPDATE rag_chunks SET text_hash = ? WHERE id = ?", hashes)
        if titles := [(m.title, m.chunk_id) for m in rows if m.title is not None]:
            c.executemany("UPDATE rag_chunks SET title = ? WHERE id = ?", titles)
        if people.rowcount > 0:
            self.bump_version()                      # as pessoas de um trecho mantido mudaram: o filtro de pessoa relê
        return len(rows)

    def delete_chunks(self, ids: Iterable[int]) -> int:
        n = 0
        for part in batched((int(i) for i in ids), BATCH):
            marks = ",".join("?" * len(part))
            n += self.core.execute(f"DELETE FROM rag_chunks WHERE id IN ({marks})", part)  # noqa: S608
        if n:
            self.bump_version()                      # a cascata levou os vetores dos trechos
        return n

    def count_chunks(self, meeting_id: int | None = None) -> int:
        if meeting_id is None:
            return int(self.core.q("SELECT COUNT(*) FROM rag_chunks")[0][0])
        return int(self.core.q("SELECT COUNT(*) FROM rag_chunks WHERE meeting_id = ?", (meeting_id,))[0][0])

    def chunks_by_kind(self, meeting_id: int) -> dict[str, int]:
        rows = self.core.q("SELECT kind, COUNT(*) FROM rag_chunks WHERE meeting_id = ? GROUP BY kind ORDER BY kind", (meeting_id,))
        return {str(r[0]): int(r[1]) for r in rows}

    # ---------------------------------------------------------------- vetores
    def missing_vectors(self, meeting_id: int, model: str) -> list[RagChunkRow]:
        """Trechos da reunião sem vetor do modelo (o `index` só pede estes)."""
        rows = self.core.q("SELECT c.* FROM rag_chunks c WHERE c.meeting_id = ? AND NOT EXISTS "
                           "(SELECT 1 FROM rag_vectors v WHERE v.chunk_id = c.id AND v.model = ?) ORDER BY c.id", (meeting_id, model))
        return [cast(RagChunkRow, dict(r)) for r in rows]

    def count_missing(self, meeting_id: int, model: str) -> int:
        return int(self.core.q("SELECT COUNT(*) FROM rag_chunks c WHERE c.meeting_id = ? AND NOT EXISTS "
                               "(SELECT 1 FROM rag_vectors v WHERE v.chunk_id = c.id AND v.model = ?)", (meeting_id, model))[0][0])

    def insert_vectors(self, model: str, dim: int, rows: Sequence[VectorInsert]) -> int:
        """Grava os vetores de um lote numa transação; o que mudou (ou saiu) no meio do caminho fica de fora."""
        n = 0
        now = _now()
        with self.core.transaction() as c:
            for r in rows:
                n += c.execute("INSERT OR IGNORE INTO rag_vectors(chunk_id, model, dim, vector, sig, created_at) "
                               "SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM rag_chunks WHERE id = ? AND text_hash = ?)",
                               (r.chunk_id, model, int(dim), r.vector, r.sig, now, r.chunk_id, r.text_hash)).rowcount
            if n:
                self.bump_version()
        return n

    def has_vectors(self, model: str) -> bool:
        """Há algum vetor do modelo? (pelo índice (model, id); a busca não chama a rede com o índice ainda vazio, R6-06)."""
        return bool(self.core.q("SELECT 1 FROM rag_vectors WHERE model = ? LIMIT 1", (model,)))

    def count_vectors(self, model: str | None = None, meeting_id: int | None = None) -> int:
        sql = "SELECT COUNT(*) FROM rag_vectors v"
        params: list[Any] = []
        where: list[str] = []
        if meeting_id is not None:
            sql += " JOIN rag_chunks c ON c.id = v.chunk_id"
            where.append("c.meeting_id = ?")
            params.append(meeting_id)
        if model is not None:
            where.append("v.model = ?")
            params.append(model)
        if where:
            sql += " WHERE " + " AND ".join(where)
        return int(self.core.q(sql, tuple(params))[0][0])

    def vectors_by_model(self, model: str) -> tuple[np.ndarray, np.ndarray]:
        """(ids de `rag_vectors`, matriz float32) de todos os vetores do modelo, em ordem de id: recalcular o `mu`."""
        rows = self.core.q("SELECT id, vector FROM rag_vectors WHERE model = ? ORDER BY id", (model,))
        ids = np.fromiter((int(r[0]) for r in rows), np.int64, len(rows))
        if not rows:
            return ids, np.zeros((0, 0), np.float32)
        return ids, np.frombuffer(b"".join(bytes(r[1]) for r in rows), np.float32).reshape(len(rows), -1).copy()

    def vectors_by_ids(self, ids: Sequence[int]) -> dict[int, np.ndarray]:
        """Vetores float32 por id de `rag_vectors` (a reordenação exata da busca lê só os candidatos)."""
        out: dict[int, np.ndarray] = {}
        for part in batched((int(i) for i in ids), BATCH):
            marks = ",".join("?" * len(part))
            for r in self.core.q(f"SELECT id, vector FROM rag_vectors WHERE id IN ({marks})", part):  # noqa: S608
                out[int(r[0])] = np.frombuffer(bytes(r[1]), np.float32)
        return out

    def candidate_vectors(self, ids: Sequence[int]) -> dict[int, tuple[int, int, np.ndarray]]:
        """(trecho, reunião, vetor float32) por id de `rag_vectors`: a reordenação da busca lê só os candidatos, confere que o
        vetor ainda é do trecho que o cache das assinaturas conhece (saiu no meio da busca: fica de fora) e corta por reunião
        (R6-01)."""
        out: dict[int, tuple[int, int, np.ndarray]] = {}
        for part in batched((int(i) for i in ids), BATCH):
            marks = ",".join("?" * len(part))
            for r in self.core.q("SELECT v.id, v.chunk_id, c.meeting_id, v.vector FROM rag_vectors v "  # noqa: S608
                                 f"JOIN rag_chunks c ON c.id = v.chunk_id WHERE v.id IN ({marks})", part):
                out[int(r[0])] = (int(r[1]), int(r[2]), np.frombuffer(bytes(r[3]), np.float32))
        return out

    def signatures(self, model: str) -> SignatureRows:
        """Todas as assinaturas do modelo em ordem de id, com a reunião e as pessoas (CSR) de cada vetor, numa consulta só e sem
        `row_factory` (F5.18, PF-19: as `sqlite3.Row` custavam 97 ms a 60 mil): o que o cache da busca carrega."""
        cur = self.core.conn().cursor()
        cur.row_factory = None
        rows = cur.execute("SELECT v.id, v.chunk_id, v.sig, c.meeting_id, c.person_ids FROM rag_vectors v "
                           "JOIN rag_chunks c ON c.id = v.chunk_id WHERE v.model = ? ORDER BY v.id", (model,)).fetchall()
        n = len(rows)
        if not n:
            return empty_signature_rows()
        sigs = np.frombuffer(b"".join(bytes(r[2]) for r in rows), np.uint8).reshape(n, -1).copy()
        offsets, people = people_csr(r[4] for r in rows)
        return SignatureRows(np.fromiter((r[0] for r in rows), np.int64, n), np.fromiter((r[1] for r in rows), np.int64, n), sigs,
                             np.fromiter((r[3] for r in rows), np.int64, n), offsets, people)

    def meeting_dates(self) -> tuple[np.ndarray, np.ndarray]:
        """(ids, datas `AAAA-MM-DD` como `S10`) das reuniões com data: o filtro de período da busca por sentido em numpy, com a
        mesma comparação de texto do `substr(started_at, 1, 10)` do SQL (`SearchFilters.sql`)."""
        cur = self.core.conn().cursor()
        cur.row_factory = None
        rows = cur.execute("SELECT id, substr(started_at, 1, 10) FROM meetings WHERE started_at IS NOT NULL").fetchall()
        ids = np.fromiter((r[0] for r in rows), np.int64, len(rows))
        dates = np.array([str(r[1]).encode("utf-8", "replace") for r in rows], dtype="S10") if rows else np.zeros(0, "S10")
        return ids, dates

    def meeting_series(self) -> tuple[np.ndarray, np.ndarray]:
        """(meeting_ids, series_ids) das reuniões vinculadas a uma série: filtro `series_id` em numpy (F6.11)."""
        if self.core.main_version < 14:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        cur = self.core.conn().cursor()
        cur.row_factory = None
        rows = cur.execute("SELECT id, series_id FROM meetings WHERE series_id IS NOT NULL").fetchall()
        mids = np.fromiter((r[0] for r in rows), np.int64, len(rows))
        sids = np.fromiter((r[1] for r in rows), np.int64, len(rows))
        return mids, sids

    def set_signatures(self, rows: Sequence[tuple[int, bytes]]) -> int:
        """Regrava assinaturas (id de `rag_vectors`, sig) na transação de quem chama (o `mu` refeito vale para todas)."""
        self.core.conn().executemany("UPDATE rag_vectors SET sig = ? WHERE id = ?", [(sig, int(vid)) for vid, sig in rows])
        if rows:
            self.bump_version()
        return len(rows)

    # ---------------------------------------------------------------- modelos (média por modelo)
    def get_model(self, model: str) -> RagModelRow | None:
        rows = self.core.q("SELECT * FROM rag_models WHERE model = ?", (model,))
        if not rows:
            return None
        d = dict(rows[0])
        d["mu"] = blob_to_vec(d.get("mu"))
        return cast(RagModelRow, d)

    def set_model(self, model: str, dim: int, mu: np.ndarray, mu_n: int) -> None:
        self.core.execute("INSERT INTO rag_models(model, dim, mu, mu_n, updated_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(model) DO UPDATE "
                          "SET dim = excluded.dim, mu = excluded.mu, mu_n = excluded.mu_n, updated_at = excluded.updated_at",
                          (model, int(dim), np.asarray(mu, np.float32).tobytes(), int(mu_n), _now()))

    def mark_backfill(self, model: str, dim: int) -> None:
        """"Reindexar agora" (L5): o modelo passa a ser completado pela varredura nas reuniões antigas (R5-09). Cria a linha
        sem `mu` quando o modelo ainda não tem vetor; nunca mexe no `mu`."""
        self.core.execute("INSERT INTO rag_models(model, dim, mu_n, backfill, updated_at) VALUES (?, ?, 0, 1, ?) ON CONFLICT(model) "
                          "DO UPDATE SET backfill = 1, updated_at = excluded.updated_at", (model, int(dim), _now()))

    def model_confirmed(self, model: str) -> bool:
        """A varredura pode completar este modelo nas reuniões antigas? Sim quando ele é o primeiro do índice (nenhum vetor de
        outro modelo: a primeira abertura depois da F5, padrão da Q1) ou foi confirmado pelo "reindexar agora" (R5-09). As
        duas buscas por intervalo usam o índice (model, id)."""
        row = self.core.q("SELECT EXISTS (SELECT 1 FROM rag_vectors WHERE model < ?) OR EXISTS (SELECT 1 FROM rag_vectors "
                          "WHERE model > ?), COALESCE((SELECT backfill FROM rag_models WHERE model = ?), 0)", (model, model, model))[0]
        return not bool(row[0]) or bool(row[1])

    def list_models(self) -> list[RagModelRow]:
        out: list[RagModelRow] = []
        for r in self.core.q("SELECT * FROM rag_models ORDER BY model"):
            d = dict(r)
            d["mu"] = blob_to_vec(d.get("mu"))
            out.append(cast(RagModelRow, d))
        return out

    # ---------------------------------------------------------------- cobertura e varredura
    def meetings_without_chunks(self) -> list[int]:
        """Reuniões com pipeline concluído (`meeting` ou `reprocess`) e nenhum trecho: a varredura da abertura (F5A-12). O
        `NOT EXISTS` dos trechos vem antes (a maioria das reuniões tem trecho) e o job usa o índice por reunião (R5-02)."""
        rows = self.core.q("SELECT m.id FROM meetings m WHERE NOT EXISTS (SELECT 1 FROM rag_chunks c WHERE c.meeting_id = m.id) "
                           "AND EXISTS (SELECT 1 FROM processing_jobs j WHERE j.meeting_id = m.id AND j.kind IN (?, ?) AND j.status = ?) "
                           "ORDER BY m.id", (*PIPELINE_JOB_KINDS, JobStatus.DONE))
        return [int(r[0]) for r in rows]

    def processed_meetings(self) -> list[int]:
        """Reuniões com pipeline concluído (as que o "reindexar agora" põe na fila)."""
        rows = self.core.q("SELECT m.id FROM meetings m WHERE EXISTS (SELECT 1 FROM processing_jobs j WHERE j.meeting_id = m.id "
                           "AND j.kind IN (?, ?) AND j.status = ?) ORDER BY m.id", (*PIPELINE_JOB_KINDS, JobStatus.DONE))
        return [int(r[0]) for r in rows]

    def meetings_missing_vectors(self, model: str) -> list[int]:
        """Reuniões com algum trecho sem vetor do modelo (a varredura só pede com o embedder pronto)."""
        rows = self.core.q("SELECT DISTINCT c.meeting_id FROM rag_chunks c WHERE NOT EXISTS "
                           "(SELECT 1 FROM rag_vectors v WHERE v.chunk_id = c.id AND v.model = ?) ORDER BY c.meeting_id", (model,))
        return [int(r[0]) for r in rows]

    def coverage(self, model: str | None = None) -> dict[str, int]:
        """Totais do índice: trechos, reuniões com trechos e, com o modelo, vetores e trechos sem vetor dele."""
        row = self.core.q("SELECT COUNT(*), COUNT(DISTINCT meeting_id) FROM rag_chunks")[0]
        out = {"chunks": int(row[0]), "meetings": int(row[1])}
        if model is not None:
            out["vectors"] = self.count_vectors(model)
            out["missing"] = int(self.core.q("SELECT COUNT(*) FROM rag_chunks c WHERE NOT EXISTS "
                                             "(SELECT 1 FROM rag_vectors v WHERE v.chunk_id = c.id AND v.model = ?)", (model,))[0][0])
        return out

    def missing_stats(self, model: str) -> list[tuple[int, int, int]]:
        """(reunião, trechos sem vetor do modelo, caracteres da entrada do embedding) por reunião: a estimativa do "reindexar"
        (L5). A entrada é o cabeçalho "título · AAAA-MM-DD" (até 200 caracteres; sem título, e nos trechos de transcrição desde
        a F5.18 (PF-29), só a data) e o corpo, como `rag.chunker.embed_input`, contada aqui sem ler os textos para o Python."""
        rows = self.core.q(
            "SELECT c.meeting_id, COUNT(*), SUM(LENGTH(c.text) + 1 + MIN(CASE WHEN c.kind = ? OR TRIM(COALESCE(c.title, '')) = '' "
            "THEN 10 ELSE LENGTH(TRIM(c.title)) + 13 END, 200)) FROM rag_chunks c WHERE NOT EXISTS "
            "(SELECT 1 FROM rag_vectors v WHERE v.chunk_id = c.id AND v.model = ?) GROUP BY c.meeting_id ORDER BY c.meeting_id",
            (str(ChunkKind.TRANSCRIPT), model))
        return [(int(r[0]), int(r[1]), int(r[2] or 0)) for r in rows]

    def vector_counts(self, meeting_id: int | None = None) -> dict[str, int]:
        """Vetores por modelo (da reunião ou do índice inteiro): o `--check` do G5."""
        if meeting_id is None:
            rows = self.core.q("SELECT model, COUNT(*) FROM rag_vectors GROUP BY model ORDER BY model")
        else:
            rows = self.core.q("SELECT v.model, COUNT(*) FROM rag_vectors v JOIN rag_chunks c ON c.id = v.chunk_id WHERE c.meeting_id = ? "
                               "GROUP BY v.model ORDER BY v.model", (meeting_id,))
        return {str(r[0]): int(r[1]) for r in rows}

    # ---------------------------------------------------------------- busca (L3)
    def fts_hits(self, match: str, limit: int, filters: SearchFilters | None = None, *, snippet_tokens: int = 16,
                 per_meeting: int | None = None) -> list[FtsHit]:
        """Trechos que casam a expressão FTS5 (montada e segura em `rag.fts`; o usuário nunca escreve a sintaxe), do melhor
        para o pior pelo `rank` (bm25 com pesos 3, 2, 1 em título, falantes e texto), com os filtros antes do `LIMIT`.
        `per_meeting` corta por reunião ANTES do `LIMIT` (`ROW_NUMBER() OVER (PARTITION BY reunião)`, R6-01): uma reunião com
        muitos trechos, ou com a palavra no título (peso 3 em todos), não ocupa a lista inteira. `snippet()` só da coluna do
        texto, com até `snippet_tokens` palavras (0 = sem trecho destacado: o chat não usa); com o corte, numa segunda
        consulta só para as linhas que ficaram (no meio da janela ele seria calculado para todo trecho que casa)."""
        where, params, meetings = (filters or SearchFilters()).sql()
        tokens = max(1, min(64, int(snippet_tokens))) if snippet_tokens > 0 else 0
        snippet = f"snippet(rag_fts, 2, char(2), char(3), '…', {tokens})"
        join = ""
        if where or per_meeting:
            join = " JOIN rag_chunks c ON c.id = rag_fts.rowid" + (" JOIN meetings m ON m.id = c.meeting_id" if meetings else "")
        if not per_meeting:
            rows = self.core.q(f"SELECT rag_fts.rowid, rag_fts.rank, {snippet if tokens else 'NULL'} FROM rag_fts{join} "  # noqa: S608
                               f"WHERE rag_fts MATCH ?{where} ORDER BY rag_fts.rank LIMIT ?", (match, *params, int(limit)))
            return [FtsHit(int(r[0]), float(r[1]), r[2]) for r in rows]
        ranked = self.core.q("SELECT id, r FROM (SELECT rag_fts.rowid AS id, rag_fts.rank AS r, ROW_NUMBER() OVER "  # noqa: S608
                             f"(PARTITION BY c.meeting_id ORDER BY rag_fts.rank, rag_fts.rowid) AS rn FROM rag_fts{join} "
                             f"WHERE rag_fts MATCH ?{where}) WHERE rn <= ? ORDER BY r, id LIMIT ?",
                             (match, *params, int(per_meeting), int(limit)))
        snippets: dict[int, str] = {}
        if tokens and ranked:
            ids = [int(r[0]) for r in ranked]
            snippets = {int(r[0]): str(r[1]) for r in self.core.q(
                f"SELECT rowid, {snippet} FROM rag_fts WHERE rag_fts MATCH ? AND rowid IN ({','.join('?' * len(ids))})",  # noqa: S608
                (match, *ids))}
        return [FtsHit(int(r[0]), float(r[1]), snippets.get(int(r[0]))) for r in ranked]

    def chunk_ids_where(self, filters: SearchFilters) -> np.ndarray:
        """Ids dos trechos que passam nos filtros: a referência SQL da máscara da busca por sentido (F5.18, PF-19: a máscara é
        feita em numpy sobre o cache, `rag.filters`; esta consulta fica como oráculo do teste de paridade)."""
        where, params, meetings = filters.sql()
        join = " JOIN meetings m ON m.id = c.meeting_id" if meetings else ""
        rows = self.core.q(f"SELECT c.id FROM rag_chunks c{join} WHERE 1 = 1{where}", params)  # noqa: S608
        return np.fromiter((int(r[0]) for r in rows), np.int64, len(rows))

    def any_chunk_where(self, filters: SearchFilters) -> bool:
        """Algum trecho passa nos filtros? Só quando nenhum vetor passou (R6-04: distingue "nada passa nos filtros" de "há
        trechos filtrados sem vetor do modelo")."""
        where, params, meetings = filters.sql()
        join = " JOIN meetings m ON m.id = c.meeting_id" if meetings else ""
        return bool(self.core.q(f"SELECT 1 FROM rag_chunks c{join} WHERE 1 = 1{where} LIMIT 1", params))  # noqa: S608

    def hit_rows(self, ids: Sequence[int]) -> dict[int, dict[str, Any]]:
        """Os trechos achados com a reunião (título atual do usuário ou da LLM, `started_at`), por id; os que saíram no meio
        do caminho ficam de fora."""
        out: dict[int, dict[str, Any]] = {}
        for part in batched((int(i) for i in ids), BATCH):
            marks = ",".join("?" * len(part))
            sql = ("SELECT c.id, c.meeting_id, c.kind, c.t_start_ms, c.t_end_ms, c.seg_first, c.seg_last, c.title, c.speakers, "  # noqa: S608
                   "c.person_ids, c.text, m.title AS meeting_title, m.title_llm AS meeting_title_llm, m.started_at AS started_at "
                   f"FROM rag_chunks c JOIN meetings m ON m.id = c.meeting_id WHERE c.id IN ({marks})")
            for r in self.core.q(sql, part):
                out[int(r["id"])] = dict(r)
        return out
