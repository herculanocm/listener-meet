"""Migrações Python e motor de aplicação/verificação de versões do Store (F6.14: extraído de `store/core.py`).

Todas as constantes e mapas de migração são lidos em tempo de execução a partir de `store.core` para preservar
compatibilidade com testes que fazem monkeypatch no namespace de `store/core.py`. O log usa a categoria `listener.store`."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from ..log import get_logger
from ..model import StoreRole
from .schema import (AUDIO_DATE_COLUMNS, AUDIO_NEW_FILE, AUDIO_PAGE_SIZE, CHAT_V8_INDEXES, CHAT_V8_TABLE, FTS5_MISSING,
                     MAIN_DATE_COLUMNS, MAIN_V4_COLUMNS, MAIN_V5_COLUMNS, MAIN_V6_INDEXES, MAIN_V7_INDEXES, MAIN_V8_RAG,
                     MAIN_V9_COLUMNS, MAIN_V10_COLUMNS, MAIN_V11_COLUMNS, MAIN_V12_COLUMNS, MAIN_V13_COLUMNS, MAIN_V14_COLUMNS,
                     MAIN_V14_INDEXES, MAIN_V16_COLUMNS, RAG_TABLES, RAG_TRIGGERS)
from .screen_file import relink_meetings

if TYPE_CHECKING:
    from .core import Core

log = get_logger("store")

type PyMigration = Callable[["Core", sqlite3.Connection, str], None]


def _rewrite_dates(conn: sqlite3.Connection, schema: str, columns: dict[str, tuple[str, ...]]) -> None:
    from . import core as store_core

    for table, cols in columns.items():
        for col in cols:
            rows = conn.execute(f"SELECT rowid, {col} FROM {schema}.{table} WHERE {col} IS NOT NULL").fetchall()  # noqa: S608
            for rowid, value in rows:
                new = store_core.with_offset(value)
                if new != value:
                    conn.execute(f"UPDATE {schema}.{table} SET {col} = ? WHERE rowid = ?", (new, rowid))  # noqa: S608


def _main_v2_dates(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    _rewrite_dates(conn, schema, MAIN_DATE_COLUMNS)


def _audio_v2_dates(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    _rewrite_dates(conn, schema, AUDIO_DATE_COLUMNS)


def _main_v3_audio_file(core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """`meetings.audio_file` (idempotente: só cria a coluna se faltar). Reuniões anteriores à v3 apontam para o arquivo
    legado, se ele existir; sem ele, ficam sem áudio (CP3: nada se apaga; se o arquivo voltar, ele é achado pelo nome)."""
    from . import core as store_core

    cols = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info(meetings)")}
    if "audio_file" not in cols:
        conn.execute(f"ALTER TABLE {schema}.meetings ADD COLUMN audio_file TEXT")
    legacy = store_core.LEGACY_AUDIO_FILE
    if (core.base_dir / legacy).exists():
        conn.execute(f"UPDATE {schema}.meetings SET audio_file = ? WHERE audio_file IS NULL", (legacy,))  # noqa: S608
    else:
        n = conn.execute(f"SELECT COUNT(*) FROM {schema}.meetings WHERE audio_file IS NULL").fetchone()[0]  # noqa: S608
        if n:
            log.warning("%d reunião(ões) anteriores sem o arquivo de áudio legado %s na pasta", n, legacy)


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
    """`voice_profiles.calib_n` (desde a F5.15, as notas do limiar refeito das amostras) e `voice_embeddings.cluster_id`
    (invalidação por voz)."""
    _add_columns(conn, schema, MAIN_V5_COLUMNS)


def _main_v6_llm(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F3: colunas da camada de LLM em tabelas existentes, índice sobre `summaries.job_id`, sementes de `llm_prices` e as
    linhas dos três provedores (Gemini ativo por padrão para texto e embeddings quando nenhum está, CP14)."""
    from ..llm.costs import PRICE_SEEDS
    from . import core as store_core

    _add_columns(conn, schema, store_core.MAIN_V6_COLUMNS)
    for sql in MAIN_V6_INDEXES:
        conn.execute(sql.format(s=schema))
    now = store_core._now()
    conn.executemany(
        f"INSERT OR IGNORE INTO {schema}.llm_prices(provider, model, input_usd_m, output_usd_m, cached_usd_m, audio_usd_m, "  # noqa: S608
        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(p.provider, p.model, p.input_usd_m, p.output_usd_m, p.cached_usd_m, p.audio_usd_m, now) for p in PRICE_SEEDS],
    )
    for pid in ("gemini", "openai", "anthropic"):
        conn.execute(f"INSERT OR IGNORE INTO {schema}.providers(id, kind, updated_at) VALUES (?, ?, ?)", (pid, pid, now))  # noqa: S608
    for col in ("is_active_llm", "is_active_embed"):
        active = conn.execute(f"SELECT COUNT(*) FROM {schema}.providers WHERE {col} = 1").fetchone()[0]  # noqa: S608
        if not active:
            conn.execute(f"UPDATE {schema}.providers SET {col} = 1 WHERE id = 'gemini'")  # noqa: S608


def _main_v7_live(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F4: colunas das legendas ao vivo (`captions`) e das caixas do warm-up no preset; o índice vem depois do ALTER."""
    from . import core as store_core

    _add_columns(conn, schema, store_core.MAIN_V7_COLUMNS)
    for sql in MAIN_V7_INDEXES:
        conn.execute(sql.format(s=schema))


def _free_name(conn: sqlite3.Connection, schema: str, base: str) -> str:
    """`rag_chunks_v1`, ou `rag_chunks_v1_2`... se o nome já existir (uma guarda anterior)."""
    name, n = f"{base}_v1", 1
    while conn.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE name = ?", (name,)).fetchone():  # noqa: S608
        n += 1
        name = f"{base}_v1_{n}"
    return name


def _backup_v1_rag_tables(conn: sqlite3.Connection, schema: str) -> None:
    """Remove gatilhos/FTS antigos e guarda tabelas `rag_*` da v1 que tenham linhas como `*_v1` (CP3)."""
    for trigger in RAG_TRIGGERS:
        conn.execute(f"DROP TRIGGER IF EXISTS {schema}.{trigger}")
    conn.execute(f"DROP TABLE IF EXISTS {schema}.rag_fts")
    for table in RAG_TABLES:
        if not has_table(conn, schema, table):
            continue
        rows = conn.execute(f"SELECT COUNT(*) FROM {schema}.{table}").fetchone()[0]  # noqa: S608
        if not rows:
            conn.execute(f"DROP TABLE {schema}.{table}")
            continue
        target = _free_name(conn, schema, table)
        indexes = [r[0] for r in conn.execute(
            f"SELECT name FROM {schema}.sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",  # noqa: S608
            (table,),
        )]
        for index in indexes:
            conn.execute(f"DROP INDEX {schema}.{index}")
        conn.execute(f"ALTER TABLE {schema}.{table} RENAME TO {target}")
        log.warning("%s tinha %d linha(s): guardada como %s (CP3)", table, rows, target)


def _rebuild_chat_messages_v8(conn: sqlite3.Connection, schema: str) -> None:
    """Reconstrói `chat_messages` aceitando `meeting_id` nulo e preservando mensagens órfãs com FK nula (CP3, R5-01)."""
    old_cols = [r[1] for r in conn.execute(f"PRAGMA {schema}.table_info(chat_messages)")]
    conn.execute(f"DROP TABLE IF EXISTS {schema}.chat_messages_v8")
    conn.execute(CHAT_V8_TABLE)
    new_cols = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info(chat_messages_v8)")}
    common = [c for c in old_cols if c in new_cols]
    if common:
        parents = {"meeting_id": "meetings", "thread_id": "chat_threads"}           # a FK das duas: órfã vira nula
        for col, parent in parents.items():
            if col in common:
                orphans = conn.execute(
                    f"SELECT COUNT(*) FROM {schema}.chat_messages o WHERE o.{col} IS NOT NULL AND NOT EXISTS "  # noqa: S608
                    f"(SELECT 1 FROM {schema}.{parent} p WHERE p.id = o.{col})"
                ).fetchone()[0]
                if orphans:
                    log.warning("chat_messages: %d mensagem(ns) com %s apontando para linha que não existe; ficam com %s nulo (CP3)",
                                orphans, col, col)
        picks = ", ".join(
            f"(SELECT p.id FROM {schema}.{parents[c]} p WHERE p.id = o.{c})" if c in parents else f"o.{c}"  # noqa: S608
            for c in common
        )
        conn.execute(f"INSERT INTO {schema}.chat_messages_v8({', '.join(common)}) SELECT {picks} "  # noqa: S608
                     f"FROM {schema}.chat_messages o")
    conn.execute(f"DROP TABLE IF EXISTS {schema}.chat_messages")
    conn.execute(f"ALTER TABLE {schema}.chat_messages_v8 RENAME TO chat_messages")
    for sql in CHAT_V8_INDEXES:
        conn.execute(sql)


def _main_v8_rag(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F5: base consultável, numa transação só (F5A-21). Sem FTS5, falha antes de tocar em qualquer tabela (é requisito)."""
    from . import core as store_core

    error = store_core.fts5_error()
    if error is not None:
        raise RuntimeError(FTS5_MISSING.format(error=error))
    _backup_v1_rag_tables(conn, schema)
    for sql in MAIN_V8_RAG:
        conn.execute(sql)
    _rebuild_chat_messages_v8(conn, schema)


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


def _main_v16_nickname(_core: Core, conn: sqlite3.Connection, schema: str) -> None:
    """F6.14: `people.nickname`, apelido/nome preferido opcional na exibição da reunião (a volta é `store/downgrade.py`)."""
    _add_columns(conn, schema, MAIN_V16_COLUMNS)


MAIN_PY_MIGRATIONS: dict[int, PyMigration] = {
    2: _main_v2_dates, 3: _main_v3_audio_file, 4: _main_v4_pipeline, 5: _main_v5_review_columns,
    6: _main_v6_llm, 7: _main_v7_live, 8: _main_v8_rag, 9: _main_v9_trace,
    10: _main_v10_suggest, 11: _main_v11_screen, 12: _main_v12_screen_file, 13: _main_v13_minutes_template,
    14: _main_v14_series, 16: _main_v16_nickname,
}
AUDIO_PY_MIGRATIONS: dict[int, PyMigration] = {2: _audio_v2_dates}


# ---------------------------------------------------------------- execução de migrações
def has_table(c: sqlite3.Connection, schema: str, table: str) -> bool:
    return bool(c.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE type = 'table' AND name = ?",  # noqa: S608
                          (table,)).fetchone())


def version(c: sqlite3.Connection, schema: str) -> int:
    row = c.execute(f"SELECT MAX(version) FROM {schema}.schema_migrations").fetchone()  # noqa: S608
    return int(row[0] or 0)


def apply(core: Core, c: sqlite3.Connection, schema: str, ver: int, statements: tuple[str, ...] | None,
          py: PyMigration | None) -> None:
    """Uma migração inteira (SQL, Python, linha de versão e `user_version`) num único `BEGIN IMMEDIATE`."""
    from . import core as store_core

    with core.transaction():
        for sql in statements or ():
            c.execute(sql.format(s=schema))
        if py is not None:
            py(core, c, schema)
        c.execute(f"INSERT OR IGNORE INTO {schema}.schema_migrations(version, applied_at) VALUES (?, ?)",  # noqa: S608
                  (ver, store_core._now()))
        c.execute(f"PRAGMA {schema}.user_version = {int(ver)}")
    log.info("%s migrado para a versão %d", schema, ver)


def migrate_main(core: Core, c: sqlite3.Connection) -> None:
    from . import core as store_core

    c.execute("CREATE TABLE IF NOT EXISTS main.schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    current = version(c, "main")
    max_ver = store_core.MAIN_SCHEMA_VERSION
    if current > max_ver:
        raise RuntimeError(f"o banco está na versão {current} e este app conhece até a {max_ver}: atualize o app")
    for ver, statements in store_core.MAIN_MIGRATIONS:
        if ver > current:
            apply(core, c, "main", ver, statements, store_core.MAIN_PY_MIGRATIONS.get(ver))


def check_audio(c: sqlite3.Connection, schema: str, path: Path) -> None:
    try:
        c.execute(f"SELECT 1 FROM {schema}.audio_chunks LIMIT 0")  # noqa: S608
    except sqlite3.OperationalError as e:
        raise RuntimeError(f"arquivo de áudio {path.name} sem a tabela audio_chunks ({e}); restaure o arquivo "
                           "certo ou mova este de lugar antes de gravar") from e


def maybe_vacuum(c: sqlite3.Connection, schema: str, path: Path) -> None:
    """Arquivo legado com páginas de 4 KB: `VACUUM` para 32 KB enquanto é pequeno; grande fica como está."""
    from . import core as store_core

    page = int(c.execute(f"PRAGMA {schema}.page_size").fetchone()[0])
    if page == AUDIO_PAGE_SIZE:
        return
    if path.stat().st_size > store_core.VACUUM_MAX_BYTES:
        log.info("%s mantém page_size %d (arquivo grande demais para VACUUM)", path.name, page)
        return
    try:
        c.execute(f"PRAGMA {schema}.journal_mode = DELETE")      # em WAL o page_size não muda
        c.execute(f"PRAGMA {schema}.page_size = {AUDIO_PAGE_SIZE}")
        c.execute(f"VACUUM {schema}")
    finally:
        c.execute(f"PRAGMA {schema}.journal_mode = WAL")
    log.info("%s: page_size %d -> %d (VACUUM)", path.name, page, AUDIO_PAGE_SIZE)


def prepare_audio(core: Core, c: sqlite3.Connection, schema: str, path: Path, new_file: bool) -> None:
    """Migra (ou só verifica, fora do papel APP) um arquivo de áudio recém-anexado; erro claro se estiver errado."""
    from . import core as store_core

    if core.role != StoreRole.APP:
        check_audio(c, schema, path)
        return
    for sql in AUDIO_NEW_FILE if new_file else ():                  # antes da primeira tabela (F5.6: o auto_vacuum)
        c.execute(sql.format(s=schema))
    c.execute(f"CREATE TABLE IF NOT EXISTS {schema}.schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    current = version(c, schema)
    max_ver = store_core.AUDIO_SCHEMA_VERSION
    if current > max_ver:
        raise RuntimeError(f"{path.name} está na versão {current} e este app conhece até a {max_ver}: atualize o app")
    for ver, statements in store_core.AUDIO_MIGRATIONS:
        if ver > current:
            apply(core, c, schema, ver, statements, store_core.AUDIO_PY_MIGRATIONS.get(ver))
    c.execute(f"PRAGMA {schema}.journal_mode = WAL")
    check_audio(c, schema, path)
    maybe_vacuum(c, schema, path)
