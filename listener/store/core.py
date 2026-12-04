"""Núcleo do Store (F1.2 M-01, M-02, M-18, M-19; F2): caminhos, uma conexão SQLite por thread, arquivos de áudio mensais
anexados sob demanda, migrações atômicas por arquivo, `transaction()`, papéis (app, worker, só leitura) e utilidades.

Papéis (`StoreRole`): APP abre o main em escrita, migra e faz VACUUM de legado; WORKER (F2) abre o main em escrita sem
migrar (recusa se a versão for diferente da do código) e anexa o áudio com `mode=ro` e `mmap_size` de 256 MB; READONLY
abre tudo com `mode=ro` (`--check`). F5.18 (PF-26): nos dois papéis em escrita, o main tem `cache_size` de 32 MB e
`mmap_size` de 256 MB (M-09); o READONLY fica nos padrões do SQLite.

Arquivos: `listener.db` (main) e um `listener-audio-AAAA-MM.db` por mês de `meetings.started_at` (D-039); o
`listener-audio.db` da F1 continua sendo lido pelas reuniões antigas e nunca é apagado nem renomeado (CP3).
Cada arquivo de áudio tem `schema_migrations` e `audio_chunks` próprios, páginas de 32 KB e WAL; os novos (F5.6), `auto_vacuum` incremental.
F5.27: os arquivos mensais da tela (`listener-screen-AAAA-MM.db`) entram na mesma fila de anexos por conexão (`store/screen.py`).
"""
from __future__ import annotations

import dataclasses
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

import numpy as np

from ..log import get_logger
from ..model import StoreRole
from .attached import AttachedFiles
from .schema import (AUDIO_DATE_COLUMNS, AUDIO_MIGRATIONS, AUDIO_NEW_FILE, AUDIO_PAGE_SIZE, AUDIO_SCHEMA_VERSION, CHAT_V8_INDEXES,
                     CHAT_V8_TABLE, FTS5_MISSING, MAIN_DATE_COLUMNS, MAIN_MIGRATIONS, MAIN_SCHEMA_VERSION, MAIN_V4_COLUMNS,
                     MAIN_V5_COLUMNS, MAIN_V6_COLUMNS, MAIN_V6_INDEXES, MAIN_V7_COLUMNS, MAIN_V7_INDEXES, MAIN_V8_RAG, MAIN_V9_COLUMNS,
                     MAIN_V10_COLUMNS, MAIN_V11_COLUMNS, MAIN_V12_COLUMNS, MAIN_V13_COLUMNS, MAIN_V14_COLUMNS, MAIN_V14_INDEXES,
                     RAG_TABLES, RAG_TRIGGERS, fts5_error)
from .screen_file import relink_meetings, screen_files

log = get_logger("store")

MAIN_FILE = "listener.db"
LEGACY_AUDIO_FILE = "listener-audio.db"
AUDIO_FILE_PREFIX = "listener-audio-"
WAL_AUTOCHECKPOINT = 4000        # páginas de 4 KB (~16 MB); no SQLite vale para a conexão inteira
WAL_AUTOCHECKPOINT_32K = 500     # F5.28: ~16 MB em bancos de 32 KB (audio_* e screen_*)
WAL_32K_BYTES = WAL_AUTOCHECKPOINT_32K * AUDIO_PAGE_SIZE
MAX_ATTACHED = 8                 # anexos simultâneos por conexão (áudio e, F5.27, tela); os menos usados são desanexados
VACUUM_MAX_BYTES = 100_000_000   # só arquivos legados pequenos recebem VACUUM para mudar o page_size
BUSY_TIMEOUT_S = 5.0
AUDIO_MMAP_BYTES = 256 * 1024 * 1024   # worker da F2: horas de FLAC lidas por mmap, sem cópia para o cache de páginas
# F5.18 (PF-26, M-09): o main do app e dos workers com 32 MB de cache de páginas e 256 MB de mapa (carga das assinaturas -21 %,
# 200 vetores por id -22 %, FTS onipresente -13 %); o SQLite só gasta o que o arquivo ocupa (o main é pequeno)
MAIN_CACHE_KIB = 32768
MAIN_MMAP_BYTES = 256 * 1024 * 1024

type PyMigration = Callable[["Core", sqlite3.Connection, str], None]


def _now() -> str:
    """Hora local com offset (ISO 8601), por exemplo 2026-10-24T18:03:12.345-03:00 (F1.1 A5)."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def with_offset(value: str | None) -> str | None:
    """Reescreve uma data ISO sem fuso como hora local com offset; datas já com offset ou vazias voltam iguais."""
    if not value:
        return value
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="milliseconds")


def json_default(o: object) -> Any:
    """Serializa numpy, datas, dataclasses (`asdict`), enumerações e conjuntos (lista ordenada) em `events.data`,
    `config_json` e `llm_calls`; o resto levanta `TypeError` em vez de virar texto (M-14, F3 item 16)."""
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, datetime | date):
        return o.isoformat()
    if isinstance(o, Enum):
        return o.value
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return dataclasses.asdict(o)
    if isinstance(o, frozenset | set):
        return sorted(o, key=lambda v: (str(type(v)), str(v)))
    if isinstance(o, bytes | bytearray | memoryview):
        return f"<{len(o)} bytes>"
    raise TypeError(f"não sei serializar {type(o).__name__} em JSON")


def audio_file_for(started_at: str) -> str:
    """Nome do arquivo de áudio do mês de uma data ISO: 2026-10-24T... -> listener-audio-2026-10.db."""
    month = datetime.fromisoformat(started_at).strftime("%Y-%m")
    return f"{AUDIO_FILE_PREFIX}{month}.db"


def schema_for(file_name: str) -> str:
    """Nome do schema anexado: legado -> `audio`; listener-audio-2026-10.db -> `audio_2026_10`."""
    if file_name == LEGACY_AUDIO_FILE:
        return "audio"
    stem = file_name.removeprefix(AUDIO_FILE_PREFIX).removesuffix(".db").replace("-", "_")
    if not stem.replace("_", "").isdigit():
        raise ValueError(f"nome de arquivo de áudio inesperado: {file_name}")
    return f"audio_{stem}"


def _rewrite_dates(conn: sqlite3.Connection, schema: str, columns: dict[str, tuple[str, ...]]) -> None:
    for table, cols in columns.items():
        for col in cols:
            rows = conn.execute(f"SELECT rowid, {col} FROM {schema}.{table} WHERE {col} IS NOT NULL").fetchall()  # noqa: S608
            for rowid, value in rows:
                new = with_offset(value)
                if new != value:
                    conn.execute(f"UPDATE {schema}.{table} SET {col} = ? WHERE rowid = ?", (new, rowid))  # noqa: S608


def _main_v2_dates(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    _rewrite_dates(conn, schema, MAIN_DATE_COLUMNS)


def _audio_v2_dates(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    _rewrite_dates(conn, schema, AUDIO_DATE_COLUMNS)


def _main_v3_audio_file(core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """`meetings.audio_file` (idempotente: só cria a coluna se faltar). Reuniões anteriores à v3 apontam para o arquivo
    legado, se ele existir; sem ele, ficam sem áudio (CP3: nada se apaga; se o arquivo voltar, ele é achado pelo nome)."""
    cols = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info(meetings)")}
    if "audio_file" not in cols:
        conn.execute(f"ALTER TABLE {schema}.meetings ADD COLUMN audio_file TEXT")
    if (core.base_dir / LEGACY_AUDIO_FILE).exists():
        conn.execute(f"UPDATE {schema}.meetings SET audio_file = ? WHERE audio_file IS NULL", (LEGACY_AUDIO_FILE,))  # noqa: S608
    else:
        n = conn.execute(f"SELECT COUNT(*) FROM {schema}.meetings WHERE audio_file IS NULL").fetchone()[0]  # noqa: S608
        if n:
            log.warning("%d reunião(ões) anteriores sem o arquivo de áudio legado %s na pasta", n, LEGACY_AUDIO_FILE)


def _add_columns(conn: sqlite3.Connection, schema: str, columns: tuple[tuple[str, str, str], ...]) -> None:
    """`ALTER TABLE ADD COLUMN` só se a coluna faltar (o ALTER não é idempotente)."""
    for table, column, type_ in columns:
        cols = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({table})")}
        if column not in cols:
            conn.execute(f"ALTER TABLE {schema}.{table} ADD COLUMN {column} {type_}")


def _main_v4_pipeline(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """Colunas da F2 em tabelas que já existem; as tabelas novas e os índices vêm de `MAIN_V4` na mesma transação."""
    _add_columns(conn, schema, MAIN_V4_COLUMNS)


def _main_v5_review_columns(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """`voice_profiles.calib_n` (desde a F5.15, as notas do limiar refeito das amostras) e `voice_embeddings.cluster_id` (invalidação
    por voz)."""
    _add_columns(conn, schema, MAIN_V5_COLUMNS)


def _main_v6_llm(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F3: colunas da camada de LLM em tabelas existentes, índice sobre `summaries.job_id`, sementes de `llm_prices` e as
    linhas dos três provedores (Gemini ativo por padrão para texto e embeddings quando nenhum está, CP14)."""
    from ..llm.costs import PRICE_SEEDS

    _add_columns(conn, schema, MAIN_V6_COLUMNS)
    for sql in MAIN_V6_INDEXES:
        conn.execute(sql.format(s=schema))
    now = _now()
    conn.executemany(f"INSERT OR IGNORE INTO {schema}.llm_prices(provider, model, input_usd_m, output_usd_m, cached_usd_m, audio_usd_m, "  # noqa: S608
                     "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     [(p.provider, p.model, p.input_usd_m, p.output_usd_m, p.cached_usd_m, p.audio_usd_m, now) for p in PRICE_SEEDS])
    for pid in ("gemini", "openai", "anthropic"):
        conn.execute(f"INSERT OR IGNORE INTO {schema}.providers(id, kind, updated_at) VALUES (?, ?, ?)", (pid, pid, now))  # noqa: S608
    for col in ("is_active_llm", "is_active_embed"):
        active = conn.execute(f"SELECT COUNT(*) FROM {schema}.providers WHERE {col} = 1").fetchone()[0]  # noqa: S608
        if not active:
            conn.execute(f"UPDATE {schema}.providers SET {col} = 1 WHERE id = 'gemini'")  # noqa: S608


def _main_v7_live(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F4: colunas das legendas ao vivo (`captions`) e das caixas do warm-up no preset; o índice vem depois do ALTER."""
    _add_columns(conn, schema, MAIN_V7_COLUMNS)
    for sql in MAIN_V7_INDEXES:
        conn.execute(sql.format(s=schema))


def _free_name(conn: sqlite3.Connection, schema: str, base: str) -> str:
    """`rag_chunks_v1`, ou `rag_chunks_v1_2`... se o nome já existir (uma guarda anterior)."""
    name, n = f"{base}_v1", 1
    while conn.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE name = ?", (name,)).fetchone():  # noqa: S608
        n += 1
        name = f"{base}_v1_{n}"
    return name


def _main_v8_rag(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F5: base consultável, numa transação só (F5A-21). Sem FTS5, falha antes de tocar em qualquer tabela (é requisito).
    `rag_chunks` e `rag_vectors` da v1 (nunca escritas) são recriadas; com linhas, viram `*_v1` em vez de sumir (CP3), sem os
    índices e gatilhos (os nomes ficam livres para as novas). `rag_fts` é derivado de `rag_chunks` e nasce de novo. A
    `chat_messages` é reconstruída com os mesmos ids (nada referencia a tabela: seguro com a FK ligada); a mensagem órfã (a
    reunião sumiu com a FK desligada, por uma ferramenta de fora) fica com a reunião nula e o texto intacto (CP3), em vez
    de derrubar a migração pela FK (R5-01)."""
    error = fts5_error()
    if error is not None:
        raise RuntimeError(FTS5_MISSING.format(error=error))
    for trigger in RAG_TRIGGERS:
        conn.execute(f"DROP TRIGGER IF EXISTS {schema}.{trigger}")
    conn.execute(f"DROP TABLE IF EXISTS {schema}.rag_fts")
    for table in RAG_TABLES:
        if not Core._has_table(conn, schema, table):
            continue
        rows = conn.execute(f"SELECT COUNT(*) FROM {schema}.{table}").fetchone()[0]  # noqa: S608
        if not rows:
            conn.execute(f"DROP TABLE {schema}.{table}")
            continue
        target = _free_name(conn, schema, table)
        indexes = [r[0] for r in conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type = 'index' AND tbl_name = ? "  # noqa: S608
                                              "AND sql IS NOT NULL", (table,))]
        for index in indexes:
            conn.execute(f"DROP INDEX {schema}.{index}")
        conn.execute(f"ALTER TABLE {schema}.{table} RENAME TO {target}")
        log.warning("%s tinha %d linha(s): guardada como %s (CP3)", table, rows, target)
    for sql in MAIN_V8_RAG:
        conn.execute(sql)
    old_cols = [r[1] for r in conn.execute(f"PRAGMA {schema}.table_info(chat_messages)")]
    conn.execute(f"DROP TABLE IF EXISTS {schema}.chat_messages_v8")
    conn.execute(CHAT_V8_TABLE)
    new_cols = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info(chat_messages_v8)")}
    common = [c for c in old_cols if c in new_cols]
    if common:
        parents = {"meeting_id": "meetings", "thread_id": "chat_threads"}           # a FK das duas: órfã vira nula
        for col, parent in parents.items():
            if col in common:
                orphans = conn.execute(f"SELECT COUNT(*) FROM {schema}.chat_messages o WHERE o.{col} IS NOT NULL AND NOT EXISTS "  # noqa: S608
                                       f"(SELECT 1 FROM {schema}.{parent} p WHERE p.id = o.{col})").fetchone()[0]
                if orphans:
                    log.warning("chat_messages: %d mensagem(ns) com %s apontando para linha que não existe; ficam com %s nulo (CP3)",
                                orphans, col, col)
        picks = ", ".join(f"(SELECT p.id FROM {schema}.{parents[c]} p WHERE p.id = o.{c})" if c in parents else f"o.{c}"  # noqa: S608
                          for c in common)
        conn.execute(f"INSERT INTO {schema}.chat_messages_v8({', '.join(common)}) SELECT {picks} "  # noqa: S608
                     f"FROM {schema}.chat_messages o")
    conn.execute(f"DROP TABLE IF EXISTS {schema}.chat_messages")
    conn.execute(f"ALTER TABLE {schema}.chat_messages_v8 RENAME TO chat_messages")
    for sql in CHAT_V8_INDEXES:
        conn.execute(sql)


def _main_v9_trace(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F5.10: `chat_messages.trace_json`, os passos de "Perguntar à base" (a volta é `store/downgrade.py`)."""
    _add_columns(conn, schema, MAIN_V9_COLUMNS)


def _main_v10_suggest(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F5.20: `meetings.goal`, o objetivo da reunião que as sugestões ao vivo leem; as duas tabelas vêm de `MAIN_V10` na mesma
    transação (a volta é `store/downgrade.py`)."""
    _add_columns(conn, schema, MAIN_V10_COLUMNS)


def _main_v11_screen(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F5.21: `suggestions.screen_summary` e `suggestion_options.screen`; `suggestion_screens` vem de `MAIN_V11` na mesma
    transação (a volta é `store/downgrade.py`)."""
    _add_columns(conn, schema, MAIN_V11_COLUMNS)


def _main_v12_screen_file(core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F5.27: `meetings.screen_file` e a religação aos arquivos da tela da pasta (a volta é `store/downgrade.py`)."""
    _add_columns(conn, schema, MAIN_V12_COLUMNS)
    relink_meetings(conn, schema, core.base_dir)


def _main_v13_minutes_template(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F6.10: `meetings.minutes_template`, modelo de ata por tipo de reunião (a volta é `store/downgrade.py`)."""
    _add_columns(conn, schema, MAIN_V13_COLUMNS)


def _main_v14_series(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F6.11: `meetings.series_id` + índice (`series` vem de `MAIN_V14` na mesma transação; volta em `store/downgrade.py`)."""
    _add_columns(conn, schema, MAIN_V14_COLUMNS)
    for sql in MAIN_V14_INDEXES:
        conn.execute(sql)


MAIN_PY_MIGRATIONS: dict[int, PyMigration] = {2: _main_v2_dates, 3: _main_v3_audio_file, 4: _main_v4_pipeline,
                                              5: _main_v5_review_columns, 6: _main_v6_llm, 7: _main_v7_live, 8: _main_v8_rag,
                                              9: _main_v9_trace, 10: _main_v10_suggest, 11: _main_v11_screen,
                                              12: _main_v12_screen_file, 13: _main_v13_minutes_template, 14: _main_v14_series}
AUDIO_PY_MIGRATIONS: dict[int, PyMigration] = {2: _audio_v2_dates}


class _Local(threading.local):
    def __init__(self) -> None:
        self.conn: sqlite3.Connection | None = None
        self.attached: OrderedDict[str, str] = OrderedDict()   # schema -> arquivo, do menos ao mais recente
        self.in_tx = False
        self.wal_bytes: dict[str, int] = {}                    # F5.28: bytes gravados por anexo de 32 KB desde o último checkpoint


class Core:
    """Conexões, anexos e migrações. Os repositórios (`settings`, `meetings`, `audio`) só conhecem isto."""

    def __init__(self, base_dir: str | Path, role: StoreRole = StoreRole.APP):
        self.base_dir = Path(base_dir)
        self.role = role
        self.main_path = self.base_dir / MAIN_FILE
        self._local = _Local()
        self._conns: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._ready_files: set[str] = set()          # arquivos de áudio já migrados ou verificados neste processo
        self._meeting_files: dict[int, str] = {}
        self.files = AttachedFiles()                  # F5.6 (R-02): os anexos de áudio deste processo, por arquivo
        self._closed = False
        self._local_writes = 0                        # F5.28: contador monotônico de escritas desta instância (PRAGMA data_version)
        self.main_version = 0
        if role == StoreRole.APP:
            self.base_dir.mkdir(parents=True, exist_ok=True)
        elif not self.main_path.exists():
            raise FileNotFoundError(f"não existe banco em {self.base_dir}")
        conn = self.conn()
        if role == StoreRole.APP:
            self._migrate_main(conn)
            self.main_version = self._version(conn, "main")
        else:
            self.main_version = self._version(conn, "main") if self._has_table(conn, "main", "schema_migrations") else 0
            if self.main_version > MAIN_SCHEMA_VERSION:
                raise RuntimeError(f"o banco está na versão {self.main_version} e este app conhece até a "
                                   f"{MAIN_SCHEMA_VERSION}: atualize o app")
            if role == StoreRole.WORKER and self.main_version < MAIN_SCHEMA_VERSION:
                raise RuntimeError(f"o banco está na versão {self.main_version} e o worker precisa da {MAIN_SCHEMA_VERSION}: "
                                   "abra o app uma vez para migrar")
        current = self.current_audio_file()
        if role == StoreRole.APP or (self.base_dir / current).exists():
            self.attach(current)                     # o legado, o `Store` anexa (F5.6: só sem o VACUUM pendente, R-02)

    @property
    def readonly(self) -> bool:
        return self.role == StoreRole.READONLY

    # ---------------------------------------------------------------- conexões
    def conn(self) -> sqlite3.Connection:
        """Conexão desta thread, criada sob demanda com os mesmos pragmas e o arquivo de áudio do mês anexado."""
        c = self._local.conn
        if c is not None:
            return c
        if self._closed:
            raise RuntimeError("Store fechado")
        c = self._connect()
        self._local.conn = c
        self._local.attached = OrderedDict()
        self._local.wal_bytes = {}
        with self._lock:
            self._conns.append(c)
        return c

    def _connect(self) -> sqlite3.Connection:
        # `uri=True` sempre: o ATTACH do áudio em `file:...?mode=ro` só é interpretado como URI quando a conexão foi aberta
        # com SQLITE_OPEN_URI (a sqlite3.dll do Windows não tem SQLITE_USE_URI); caminho simples continua aceito (R2-02)
        if self.readonly:
            c = sqlite3.connect(f"{self.main_path.as_uri()}?mode=ro", uri=True, autocommit=True, timeout=BUSY_TIMEOUT_S,
                                check_same_thread=False)
        else:
            c = sqlite3.connect(str(self.main_path), uri=True, autocommit=True, timeout=BUSY_TIMEOUT_S, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        if not self.readonly:
            c.execute("PRAGMA journal_mode = WAL")
            c.execute("PRAGMA synchronous = NORMAL")
            c.execute(f"PRAGMA wal_autocheckpoint = {WAL_AUTOCHECKPOINT}")
            # F5.18 (PF-26): com o nome do schema, para que o limite não vire o padrão da conexão e alcance os arquivos de áudio
            # anexados depois: no app, um mapa deles impediria o encolhimento (F5.6 R-01); o worker os mapeia por conta própria em
            # `attach`. Conferido: `PRAGMA mmap_size = N` sem schema vale para todo ATTACH seguinte; `main.mmap_size`, só para o main.
            c.execute(f"PRAGMA main.cache_size = -{MAIN_CACHE_KIB}")
            c.execute(f"PRAGMA main.mmap_size = {MAIN_MMAP_BYTES}")
        return c

    def close_thread(self) -> None:
        """Fecha a conexão da thread atual (a thread de trabalho chama ao terminar)."""
        c = self._local.conn
        if c is None:
            return
        self._local.conn = None
        self.files.detached(self._local.attached.values())
        self._local.attached = OrderedDict()
        self._local.wal_bytes = {}
        with self._lock, suppress(ValueError):
            self._conns.remove(c)
        with suppress(sqlite3.Error):
            c.close()

    def close(self) -> None:
        """Fecha todas as conexões; checkpoint PASSIVE antes (não espera leitores de outro processo)."""
        if self._closed:
            return
        self._closed = True
        with self._lock:
            conns, self._conns = list(self._conns), []
        for i, c in enumerate(conns):
            if i == 0 and not self.readonly:
                with suppress(sqlite3.Error):
                    c.execute("PRAGMA wal_checkpoint(PASSIVE)")
            with suppress(sqlite3.Error):
                c.close()
        self.files.clear()
        self._local.conn = None
        self._local.attached = OrderedDict()
        self._local.wal_bytes = {}

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """`BEGIN IMMEDIATE` ... `COMMIT` (ou `ROLLBACK`) na conexão desta thread; reentrante dentro da mesma thread."""
        c = self.conn()
        if self._local.in_tx:
            yield c
            return
        c.execute("BEGIN IMMEDIATE")
        self._local.in_tx = True
        try:
            yield c
        except BaseException:
            with suppress(sqlite3.Error):
                c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")
            self._local_writes += 1
        finally:
            self._local.in_tx = False

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        """Leitura consistente (`BEGIN` adiado ... `COMMIT`): todas as consultas dentro veem o mesmo estado do banco, mesmo
        com outro processo gravando no meio (WAL); não trava quem grava. Só leitura (nada de `ATTACH` nem escrita dentro).
        Reentrante: dentro de uma transação já aberta nesta thread, só a reaproveita (F5 R5-03: o cache das assinaturas lê a
        versão, as assinaturas e o `mu` do mesmo instante)."""
        c = self.conn()
        if self._local.in_tx:
            yield c
            return
        c.execute("BEGIN")
        self._local.in_tx = True
        try:
            yield c
        finally:
            self._local.in_tx = False
            with suppress(sqlite3.Error):
                c.execute("COMMIT")

    # ---------------------------------------------------------------- linhas
    def q(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return self.conn().execute(sql, params).fetchall()

    def insert(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        cur = self.conn().execute(sql, params)
        self._local_writes += 1
        return int(cur.lastrowid or 0)

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        n = int(self.conn().execute(sql, params).rowcount)
        self._local_writes += 1
        return n

    def main_stamp(self) -> tuple[int, int]:
        """F5.28: `(PRAGMA main.data_version, escritas locais)`: muda com commit de outra conexão ou desta instância."""
        dv = int(self.conn().execute("PRAGMA main.data_version").fetchone()[0])
        return dv, self._local_writes

    def maybe_checkpoint_32k(self, schema: str, written_bytes: int) -> bool:
        """F5.28: no SQLite, `PRAGMA <schema>.wal_autocheckpoint` altera a conexão inteira (inclusive `main` de 4 KB).
        Para limitar o WAL dos anexos de 32 KB a ~500 páginas (~16 MB) mantendo `main` em 4000, fazemos checkpoint PASSIVE
        só nesse schema ao atingir `WAL_32K_BYTES`."""
        if self.readonly or written_bytes <= 0:
            return False
        c = self.conn()
        total = self._local.wal_bytes.get(schema, 0) + int(written_bytes)
        if total < WAL_32K_BYTES or self._local.in_tx or c.in_transaction:
            self._local.wal_bytes[schema] = total
            return False
        self._local.wal_bytes[schema] = 0
        try:
            c.execute(f"PRAGMA {schema}.wal_checkpoint(PASSIVE)")
        except sqlite3.Error as e:
            log.debug("checkpoint 32k em %s adiado: %s", schema, e)
            return False
        return True

    # ---------------------------------------------------------------- migrações
    @staticmethod
    def _has_table(c: sqlite3.Connection, schema: str, table: str) -> bool:
        return bool(c.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE type = 'table' AND name = ?",  # noqa: S608
                              (table,)).fetchone())

    @staticmethod
    def _version(c: sqlite3.Connection, schema: str) -> int:
        row = c.execute(f"SELECT MAX(version) FROM {schema}.schema_migrations").fetchone()  # noqa: S608
        return int(row[0] or 0)

    def _apply(self, c: sqlite3.Connection, schema: str, version: int, statements: tuple[str, ...] | None,
               py: PyMigration | None) -> None:
        """Uma migração inteira (SQL, Python, linha de versão e `user_version`) num único `BEGIN IMMEDIATE`."""
        with self.transaction():
            for sql in statements or ():
                c.execute(sql.format(s=schema))
            if py is not None:
                py(self, c, schema)
            c.execute(f"INSERT OR IGNORE INTO {schema}.schema_migrations(version, applied_at) VALUES (?, ?)",  # noqa: S608
                      (version, _now()))
            c.execute(f"PRAGMA {schema}.user_version = {int(version)}")
        log.info("%s migrado para a versão %d", schema, version)

    def _migrate_main(self, c: sqlite3.Connection) -> None:
        c.execute("CREATE TABLE IF NOT EXISTS main.schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        current = self._version(c, "main")
        if current > MAIN_SCHEMA_VERSION:
            raise RuntimeError(f"o banco está na versão {current} e este app conhece até a {MAIN_SCHEMA_VERSION}: atualize o app")
        for version, statements in MAIN_MIGRATIONS:
            if version > current:
                self._apply(c, "main", version, statements, MAIN_PY_MIGRATIONS.get(version))

    def _prepare_audio(self, c: sqlite3.Connection, schema: str, path: Path, new_file: bool) -> None:
        """Migra (ou só verifica, fora do papel APP) um arquivo de áudio recém-anexado; erro claro se estiver errado."""
        if self.role != StoreRole.APP:
            self._check_audio(c, schema, path)
            return
        for sql in AUDIO_NEW_FILE if new_file else ():                  # antes da primeira tabela (F5.6: o auto_vacuum)
            c.execute(sql.format(s=schema))
        c.execute(f"CREATE TABLE IF NOT EXISTS {schema}.schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        current = self._version(c, schema)
        if current > AUDIO_SCHEMA_VERSION:
            raise RuntimeError(f"{path.name} está na versão {current} e este app conhece até a {AUDIO_SCHEMA_VERSION}: atualize o app")
        for version, statements in AUDIO_MIGRATIONS:
            if version > current:
                self._apply(c, schema, version, statements, AUDIO_PY_MIGRATIONS.get(version))
        c.execute(f"PRAGMA {schema}.journal_mode = WAL")
        self._check_audio(c, schema, path)
        self._maybe_vacuum(c, schema, path)

    @staticmethod
    def _check_audio(c: sqlite3.Connection, schema: str, path: Path) -> None:
        try:
            c.execute(f"SELECT 1 FROM {schema}.audio_chunks LIMIT 0")  # noqa: S608
        except sqlite3.OperationalError as e:
            raise RuntimeError(f"arquivo de áudio {path.name} sem a tabela audio_chunks ({e}); restaure o arquivo "
                               "certo ou mova este de lugar antes de gravar") from e

    def _maybe_vacuum(self, c: sqlite3.Connection, schema: str, path: Path) -> None:
        """Arquivo legado com páginas de 4 KB: `VACUUM` para 32 KB enquanto é pequeno; grande fica como está."""
        page = int(c.execute(f"PRAGMA {schema}.page_size").fetchone()[0])
        if page == AUDIO_PAGE_SIZE:
            return
        if path.stat().st_size > VACUUM_MAX_BYTES:
            log.info("%s mantém page_size %d (arquivo grande demais para VACUUM)", path.name, page)
            return
        try:
            c.execute(f"PRAGMA {schema}.journal_mode = DELETE")      # em WAL o page_size não muda
            c.execute(f"PRAGMA {schema}.page_size = {AUDIO_PAGE_SIZE}")
            c.execute(f"VACUUM {schema}")
        finally:
            c.execute(f"PRAGMA {schema}.journal_mode = WAL")
        log.info("%s: page_size %d -> %d (VACUUM)", path.name, page, AUDIO_PAGE_SIZE)

    # ---------------------------------------------------------------- arquivos de áudio
    def current_audio_file(self) -> str:
        return audio_file_for(_now())

    def audio_files(self) -> list[str]:
        """Arquivos de áudio presentes na pasta: o legado primeiro, depois os mensais em ordem."""
        out = [LEGACY_AUDIO_FILE] if (self.base_dir / LEGACY_AUDIO_FILE).exists() else []
        out += sorted(p.name for p in self.base_dir.glob(f"{AUDIO_FILE_PREFIX}????-??.db"))
        return out

    def attach(self, file_name: str) -> str:
        """Garante o arquivo anexado na conexão desta thread (migrado uma vez por processo); devolve o schema."""
        c = self.conn()
        schema = schema_for(file_name)
        attached = self._local.attached
        if schema in attached:
            attached.move_to_end(schema)
            return schema
        path = self.base_dir / file_name
        new_file = not path.exists() or path.stat().st_size == 0
        audio_ro = self.role != StoreRole.APP          # worker e --check nunca escrevem no áudio
        if audio_ro and new_file:
            raise FileNotFoundError(f"arquivo de áudio ausente: {path}")
        self.release_audio(MAX_ATTACHED - 1)
        self.files.attaching(file_name)               # F5.6 (R-02): conta e interrompe o VACUUM inteiro deste arquivo
        if audio_ro:
            c.execute(f"ATTACH DATABASE ? AS {schema}", (f"{path.as_uri()}?mode=ro",))
        else:
            c.execute(f"ATTACH DATABASE ? AS {schema}", (str(path),))
        attached[schema] = file_name
        with self._lock:
            ready = file_name in self._ready_files
        if not ready:
            self._prepare_audio(c, schema, path, new_file)
            with self._lock:
                self._ready_files.add(file_name)
        if self.role == StoreRole.APP:
            c.execute(f"PRAGMA {schema}.synchronous = NORMAL")
        elif self.role == StoreRole.WORKER:
            c.execute(f"PRAGMA {schema}.mmap_size = {AUDIO_MMAP_BYTES}")
        return schema

    def release_audio(self, keep: int = 0) -> None:
        """Desanexa desta conexão os arquivos (de áudio e, F5.27, da tela) menos usados até sobrarem `keep` (nunca no meio de uma
        transação). F5.6: o worker ocioso solta os mapas, que impedem o arquivo de encolher (R-01), e um arquivo sem anexo
        pode receber o VACUUM inteiro (R-02)."""
        c, attached = self._local.conn, self._local.attached
        while c is not None and len(attached) > keep and not self._local.in_tx:
            schema, file_name = attached.popitem(last=False)
            self._local.wal_bytes.pop(schema, None)
            c.execute(f"DETACH DATABASE {schema}")
            self.files.detached([file_name])

    def audio_schema_for_meeting(self, meeting_id: int) -> str | None:
        """Schema do arquivo de áudio da reunião, anexando se preciso; None quando a reunião não tem arquivo."""
        file = self._meeting_files.get(meeting_id)
        if file is None:
            if self.main_version >= 3:
                row = self.conn().execute("SELECT audio_file FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
                if row is None:
                    return None
                file = row[0]
            if file is None and (self.base_dir / LEGACY_AUDIO_FILE).exists():
                file = LEGACY_AUDIO_FILE
            if file is None:
                return None
            self._meeting_files[meeting_id] = file
        return self.attach(file)

    def forget_meeting(self, meeting_id: int) -> None:
        self._meeting_files.pop(meeting_id, None)

    def db_sizes(self) -> dict[str, Any]:
        def size(p: Path) -> int:
            return sum(f.stat().st_size for s in ("", "-wal", "-shm") if (f := Path(str(p) + s)).exists())
        files = {name: size(self.base_dir / name) for name in self.audio_files()}
        screen = {name: size(self.base_dir / name) for name in screen_files(self.base_dir)}      # F5.27
        return {"main": size(self.main_path), "audio": sum(files.values()), "audio_files": files, "screen": sum(screen.values()),
                "screen_files": screen}
