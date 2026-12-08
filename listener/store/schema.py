"""Esquema do banco: migrações numeradas por arquivo (F1.1 A6, F1.2 M-01/M-02). Tabelas em specs/dados.md.

main (`listener.db`): v1 = F1; v2 = datas com fuso (A5); v3 = `meetings.audio_file` (áudio mensal, M-19/D-039);
v4 = fila de processamento, clusters, artefatos de job e colunas dos perfis (F2); v5 = `voice_profiles.calib_n` e
`voice_embeddings.cluster_id` (correções da revisão da F2); v6 = camada de LLM (F3): `llm_calls`, `chat_messages`,
`llm_prices` (com sementes), colunas em `summaries`, `action_items`, `clusters`, `meetings` e `providers`, índices;
v7 = ao vivo (F4): colunas em `captions` (canal, confiança, rótulo, modelo, atraso) e em `presets` (caixas do warm-up),
índice das legendas por reunião e tempo; v8 = base consultável (F5): `rag_chunks` e `rag_vectors` recriadas (as da v1, se
tiverem linhas, viram `*_v1`, CP3), `rag_models`, `rag_fts` (FTS5 com conteúdo externo e gatilhos; requisito), `chat_threads`
e `chat_messages` reconstruída com `meeting_id` nulo (chat global), `thread_id` e `rating`; v9 = `chat_messages.trace_json`
(F5.10: os passos de "Perguntar à base"), a primeira com volta (`store/downgrade.py`); v10 = as sugestões ao vivo (F5.20):
`suggestions`, `suggestion_options` e `meetings.goal`, também com volta; v11 = a tela das sugestões (F5.21), com volta;
v12 = `meetings.screen_file` (F5.27: o arquivo mensal da tela, `store/screen_file.py`), com volta;
v13 = `meetings.minutes_template` (F6.10: modelo de ata por tipo de reunião), com volta;
v14 = `series` e `meetings.series_id` (F6.11: séries/projetos para reuniões recorrentes), com volta;
v15 = `screen_chapters` (F6.9: capítulos visuais da tela gravada), com volta;
v16 = `people.nickname` (F6.14: apelido/nome preferido opcional da pessoa), com volta.
Cada arquivo de áudio (`listener-audio.db` legado ou `listener-audio-AAAA-MM.db`): v1 = tabela; v2 = datas com fuso.
Cada migração é uma lista de statements (não um script), executada inteira num `BEGIN IMMEDIATE` junto com a linha de
versão e o `PRAGMA user_version`; `{s}` é o nome do schema anexado. Migrações em Python ficam em `migrations.py`
(reexportadas em `core.py`).
"""
from __future__ import annotations

import sqlite3

MAIN_V1: tuple[str, ...] = (
    ("CREATE TABLE IF NOT EXISTS settings ("
    "  key TEXT PRIMARY KEY, value TEXT NOT NULL, scope TEXT NOT NULL DEFAULT 'now', updated_at TEXT NOT NULL)"),
    ("CREATE TABLE IF NOT EXISTS presets ("
    "  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, mic_device_id TEXT, mic_device_name TEXT,"
    "  source_kind TEXT NOT NULL DEFAULT 'system', source_exe TEXT, sample_rate INTEGER NOT NULL DEFAULT 16000,"
    "  is_in_room INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL)"),
    ("CREATE TABLE IF NOT EXISTS people ("
    "  id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT, role TEXT, company TEXT, notes TEXT,"
    "  is_me INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"),
    ("CREATE TABLE IF NOT EXISTS providers ("
    "  id TEXT PRIMARY KEY, kind TEXT NOT NULL, api_key TEXT, model TEXT, params TEXT,"
    "  is_active_llm INTEGER NOT NULL DEFAULT 0, is_active_embed INTEGER NOT NULL DEFAULT 0, updated_at TEXT)"),
    ("CREATE TABLE IF NOT EXISTS meetings ("
    "  id INTEGER PRIMARY KEY, title TEXT, title_llm TEXT, started_at TEXT NOT NULL, ended_at TEXT, duration_ms INTEGER,"
    "  platform TEXT, preset_id INTEGER, status TEXT NOT NULL, expected_participants TEXT,"
    "  is_in_room INTEGER NOT NULL DEFAULT 0, notes TEXT)"),
    ("CREATE TABLE IF NOT EXISTS markers ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,"
    "  t_ms INTEGER NOT NULL, note TEXT, created_at TEXT NOT NULL)"),
    "CREATE INDEX IF NOT EXISTS idx_markers_meeting ON markers(meeting_id, t_ms)",
    ("CREATE TABLE IF NOT EXISTS events ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER REFERENCES meetings(id) ON DELETE CASCADE,"
    "  t_ms INTEGER, type TEXT NOT NULL, data TEXT, created_at TEXT NOT NULL)"),
    "CREATE INDEX IF NOT EXISTS idx_events_meeting ON events(meeting_id, t_ms)",
    ("CREATE TABLE IF NOT EXISTS revisions ("
    "  id INTEGER PRIMARY KEY, entity TEXT NOT NULL, entity_id INTEGER NOT NULL, field TEXT NOT NULL,"
    "  before TEXT, after TEXT, author TEXT NOT NULL, created_at TEXT NOT NULL)"),
    # fases seguintes (vazias na F1)
    ("CREATE TABLE IF NOT EXISTS segments ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE, channel TEXT,"
    "  t_start_ms INTEGER, t_end_ms INTEGER, text TEXT, text_llm TEXT, cluster TEXT, person_id INTEGER,"
    "  role_at_time TEXT, confidence REAL, attribution TEXT, source TEXT)"),
    ("CREATE TABLE IF NOT EXISTS captions ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,"
    "  t_start_ms INTEGER, t_end_ms INTEGER, text TEXT, person_id INTEGER, created_at TEXT)"),
    ("CREATE TABLE IF NOT EXISTS summaries ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE, kind TEXT,"
    "  t_until_ms INTEGER, text_llm TEXT, text_edited TEXT, provider TEXT, model TEXT, created_at TEXT)"),
    ("CREATE TABLE IF NOT EXISTS action_items ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE, text TEXT,"
    "  owner_person_id INTEGER, owner_text TEXT, due TEXT, t_ms INTEGER, status TEXT)"),
    ("CREATE TABLE IF NOT EXISTS voice_profiles ("
    "  id INTEGER PRIMARY KEY, person_id INTEGER REFERENCES people(id), model TEXT NOT NULL, dim INTEGER NOT NULL,"
    "  centroid BLOB NOT NULL, n_samples INTEGER NOT NULL DEFAULT 0, updated_at TEXT)"),
    ("CREATE TABLE IF NOT EXISTS voice_embeddings ("
    "  id INTEGER PRIMARY KEY, profile_id INTEGER REFERENCES voice_profiles(id), meeting_id INTEGER, segment_id INTEGER,"
    "  vector BLOB NOT NULL, source TEXT, created_at TEXT)"),
    ("CREATE TABLE IF NOT EXISTS rag_chunks ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,"
    "  t_start_ms INTEGER, t_end_ms INTEGER, text TEXT, speakers TEXT)"),
    "CREATE TABLE IF NOT EXISTS rag_vectors (chunk_id INTEGER PRIMARY KEY, model TEXT, dim INTEGER, vector BLOB)",
)

# F2: tabelas novas (idempotentes); as colunas novas em tabelas existentes entram por `ALTER TABLE` em `core.py`
MAIN_V4: tuple[str, ...] = (
    ("CREATE TABLE IF NOT EXISTS processing_jobs ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,"
    "  kind TEXT NOT NULL DEFAULT 'meeting', status TEXT NOT NULL DEFAULT 'pendente', step TEXT,"
    "  progress REAL NOT NULL DEFAULT 0, error TEXT, attempts INTEGER NOT NULL DEFAULT 0, params_json TEXT, config_json TEXT,"
    "  cancel_requested INTEGER NOT NULL DEFAULT 0, heartbeat_at TEXT, worker_pid INTEGER, claimed_at TEXT,"
    "  started_at TEXT, finished_at TEXT, timings_json TEXT, created_at TEXT NOT NULL)"),
    "CREATE INDEX IF NOT EXISTS idx_jobs_status ON processing_jobs(status, id)",
    ("CREATE TABLE IF NOT EXISTS clusters ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,"
    "  job_id INTEGER NOT NULL, channel TEXT NOT NULL, cluster TEXT NOT NULL, speech_ms INTEGER NOT NULL DEFAULT 0,"
    "  centroid BLOB, model TEXT, person_id INTEGER, similarity REAL, margin REAL, status TEXT NOT NULL,"
    "  merged_into INTEGER, created_at TEXT NOT NULL)"),
    "CREATE INDEX IF NOT EXISTS idx_clusters_meeting ON clusters(meeting_id)",
    ("CREATE TABLE IF NOT EXISTS job_artifacts ("
    "  job_id INTEGER NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE, step TEXT NOT NULL, idx INTEGER NOT NULL,"
    "  data BLOB NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (job_id, step, idx))"),
    "CREATE INDEX IF NOT EXISTS idx_segments_meeting_time ON segments(meeting_id, t_start_ms)",
    "CREATE INDEX IF NOT EXISTS idx_embeddings_profile ON voice_embeddings(profile_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_profiles_person_model ON voice_profiles(person_id, model)",
)
# (tabela, coluna, tipo) acrescentadas pela v4 se faltarem (`ALTER TABLE ADD COLUMN` não é idempotente)
MAIN_V4_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("segments", "words_json", "TEXT"), ("segments", "cluster_id", "INTEGER"), ("segments", "job_id", "INTEGER"),
    ("voice_profiles", "threshold", "REAL"), ("voice_profiles", "sim_mean", "REAL"), ("voice_profiles", "sim_std", "REAL"),
    ("voice_embeddings", "platform", "TEXT"), ("meetings", "language", "TEXT"),
)
# v5: um banco que já estava em v4 não ganharia colunas acrescentadas à lista da v4 (migração é versionada)
MAIN_V5_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("voice_profiles", "calib_n", "INTEGER"), ("voice_embeddings", "cluster_id", "INTEGER"),
)

# F3 (v6): tabelas novas; colunas em tabelas existentes e índices sobre elas em Python (`MAIN_V6_COLUMNS`, `MAIN_V6_INDEXES`)
MAIN_V6: tuple[str, ...] = (
    ("CREATE TABLE IF NOT EXISTS llm_calls ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER REFERENCES meetings(id) ON DELETE CASCADE, job_id INTEGER, task TEXT NOT NULL,"
    "  provider TEXT NOT NULL, model TEXT NOT NULL, prompt_version TEXT, schema_hash TEXT, input_tokens INTEGER NOT NULL DEFAULT 0,"
    "  output_tokens INTEGER NOT NULL DEFAULT 0, cached_tokens INTEGER NOT NULL DEFAULT 0, audio_tokens INTEGER NOT NULL DEFAULT 0,"
    "  cost_usd REAL, latency_ms INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, error TEXT, strategy TEXT,"
    "  request_blob BLOB, response_blob BLOB, created_at TEXT NOT NULL)"),
    "CREATE INDEX IF NOT EXISTS idx_llm_calls_meeting ON llm_calls(meeting_id, id)",
    ("CREATE TABLE IF NOT EXISTS chat_messages ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE, role TEXT NOT NULL,"
    "  text TEXT NOT NULL, provider TEXT, model TEXT, citations_json TEXT, cost_usd REAL, created_at TEXT NOT NULL)"),
    "CREATE INDEX IF NOT EXISTS idx_chat_meeting ON chat_messages(meeting_id, id)",
    ("CREATE TABLE IF NOT EXISTS llm_prices ("
    "  provider TEXT NOT NULL, model TEXT NOT NULL, input_usd_m REAL NOT NULL DEFAULT 0, output_usd_m REAL NOT NULL DEFAULT 0,"
    "  cached_usd_m REAL NOT NULL DEFAULT 0, audio_usd_m REAL NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,"
    "  PRIMARY KEY (provider, model))"),
    "CREATE INDEX IF NOT EXISTS idx_summaries_meeting_kind ON summaries(meeting_id, kind)",
    "CREATE INDEX IF NOT EXISTS idx_action_items_meeting ON action_items(meeting_id)",
)
MAIN_V6_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("summaries", "data_json", "TEXT"), ("summaries", "prompt_version", "TEXT"), ("summaries", "job_id", "INTEGER"),
    ("summaries", "call_id", "INTEGER"), ("summaries", "status", "TEXT"), ("summaries", "language", "TEXT"),
    ("action_items", "summary_id", "INTEGER"), ("action_items", "segment_id", "INTEGER"), ("action_items", "job_id", "INTEGER"),
    ("action_items", "created_at", "TEXT"),
    ("clusters", "llm_person_id", "INTEGER"), ("clusters", "llm_name", "TEXT"), ("clusters", "llm_confidence", "REAL"),
    ("clusters", "llm_evidence_json", "TEXT"), ("clusters", "decision_source", "TEXT"),
    ("meetings", "glossary", "TEXT"), ("meetings", "expected_people_json", "TEXT"),
    ("providers", "fast_model", "TEXT"), ("providers", "strong_model", "TEXT"), ("providers", "models_json", "TEXT"),
    ("providers", "tested_at", "TEXT"), ("providers", "latency_ms", "INTEGER"), ("providers", "base_url", "TEXT"),
)
MAIN_V6_INDEXES: tuple[str, ...] = (          # sobre colunas que a própria v6 acrescenta: depois do ALTER
    "CREATE INDEX IF NOT EXISTS idx_summaries_job ON summaries(job_id)",
)

# F4 (v7): legendas ao vivo gravadas pelo processo `--live` e as caixas "Legenda ao vivo" e "Nomes ao vivo" do preset
# (nulo = padrão das Configurações); só colunas e índice, em Python (`MAIN_V7_COLUMNS`, `MAIN_V7_INDEXES`)
MAIN_V7_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("captions", "channel", "TEXT"), ("captions", "confidence", "REAL"), ("captions", "label", "TEXT"),
    ("captions", "model", "TEXT"), ("captions", "latency_ms", "INTEGER"),
    ("presets", "live_enabled", "INTEGER"), ("presets", "live_names", "INTEGER"),
)
MAIN_V7_INDEXES: tuple[str, ...] = (          # depois do ALTER, como na v6
    "CREATE INDEX IF NOT EXISTS idx_captions_meeting_time ON captions(meeting_id, t_start_ms)",
)

# F5 (v8): base consultável. Tudo em Python (`core._main_v8_rag`): a guarda da CP3 antes de recriar as tabelas da v1 e a
# reconstrução de `chat_messages` (o `meeting_id` deixa de ser NOT NULL) não cabem numa lista fixa de statements.
# `rag_chunks` e `rag_vectors` com AUTOINCREMENT: um id nunca volta com outro conteúdo (o cache das assinaturas e a
# reordenação da busca casam por id). `rag_models.backfill` = o modelo foi confirmado para completar as reuniões antigas
# ("reindexar agora", L5). O índice de `processing_jobs` por reunião serve à varredura e ao `current_job_id` (R5-02).
RAG_FTS_WEIGHTS: tuple[float, float, float] = (3.0, 2.0, 1.0)      # bm25 de título, falantes e texto (F5 item 2)
RAG_TABLES: tuple[str, ...] = ("rag_vectors", "rag_models", "rag_chunks")   # ordem da guarda: filhas antes de `rag_chunks`
RAG_TRIGGERS: tuple[str, ...] = ("rag_chunks_ai", "rag_chunks_ad", "rag_chunks_au")
MAIN_V8_RAG: tuple[str, ...] = (
    ("CREATE TABLE rag_chunks ("
    "  id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE, kind TEXT NOT NULL,"
    "  t_start_ms INTEGER, t_end_ms INTEGER, seg_first INTEGER, seg_last INTEGER, title TEXT, speakers TEXT, person_ids TEXT,"
    "  text TEXT NOT NULL, text_hash TEXT NOT NULL, job_id INTEGER, created_at TEXT NOT NULL)"),
    "CREATE INDEX idx_rag_chunks_meeting ON rag_chunks(meeting_id, t_start_ms)",
    ("CREATE TABLE rag_vectors ("
    "  id INTEGER PRIMARY KEY AUTOINCREMENT, chunk_id INTEGER NOT NULL REFERENCES rag_chunks(id) ON DELETE CASCADE, model TEXT NOT NULL,"
    "  dim INTEGER NOT NULL, vector BLOB NOT NULL, sig BLOB NOT NULL, created_at TEXT NOT NULL, UNIQUE (chunk_id, model))"),
    "CREATE INDEX idx_rag_vectors_model ON rag_vectors(model, id)",
    ("CREATE TABLE rag_models ("
    "  model TEXT PRIMARY KEY, dim INTEGER NOT NULL, mu BLOB, mu_n INTEGER NOT NULL DEFAULT 0, backfill INTEGER NOT NULL DEFAULT 0,"
    "  updated_at TEXT NOT NULL)"),
    ("CREATE VIRTUAL TABLE rag_fts USING fts5(title, speakers, text, content='rag_chunks', content_rowid='id',"
    "  tokenize='unicode61 remove_diacritics 2')"),
    f"INSERT INTO rag_fts(rag_fts, rank) VALUES ('rank', 'bm25({', '.join(str(w) for w in RAG_FTS_WEIGHTS)})')",  # noqa: S608
    ("CREATE TRIGGER rag_chunks_ai AFTER INSERT ON rag_chunks BEGIN"
    "  INSERT INTO rag_fts(rowid, title, speakers, text) VALUES (new.id, new.title, new.speakers, new.text); END"),
    ("CREATE TRIGGER rag_chunks_ad AFTER DELETE ON rag_chunks BEGIN"
    "  INSERT INTO rag_fts(rag_fts, rowid, title, speakers, text) VALUES ('delete', old.id, old.title, old.speakers, old.text); END"),
    # só o que entra no FTS dispara: o diff troca tempos, segmentos, job e pessoas dos trechos mantidos sem reindexar o texto
    ("CREATE TRIGGER rag_chunks_au AFTER UPDATE OF title, speakers, text ON rag_chunks BEGIN"
    "  INSERT INTO rag_fts(rag_fts, rowid, title, speakers, text) VALUES ('delete', old.id, old.title, old.speakers, old.text);"
    "  INSERT INTO rag_fts(rowid, title, speakers, text) VALUES (new.id, new.title, new.speakers, new.text); END"),
    "CREATE TABLE IF NOT EXISTS chat_threads (id INTEGER PRIMARY KEY, title TEXT, created_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_meeting ON processing_jobs(meeting_id, kind, status)",
)
# `chat_messages` reconstruída: criar a nova, copiar com os ids, apagar a antiga, renomear e recriar os índices
CHAT_V8_TABLE = ("CREATE TABLE chat_messages_v8 ("
                 "  id INTEGER PRIMARY KEY, meeting_id INTEGER REFERENCES meetings(id) ON DELETE CASCADE,"
                 "  thread_id INTEGER REFERENCES chat_threads(id) ON DELETE CASCADE, role TEXT NOT NULL, text TEXT NOT NULL,"
                 "  provider TEXT, model TEXT, citations_json TEXT, cost_usd REAL, rating INTEGER, created_at TEXT NOT NULL)")
CHAT_V8_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_chat_meeting ON chat_messages(meeting_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_thread ON chat_messages(thread_id, id)",
)

# F5.10 (v9): os passos de "Perguntar à base" (consultas, linhas, tempo e a categoria do erro; nunca os dados), por
# `_add_columns` em `core.py`; sem índice na coluna. A volta é `MAIN_DOWNS[9]` em `store/downgrade.py`.
MAIN_V9_COLUMNS: tuple[tuple[str, str, str], ...] = (("chat_messages", "trace_json", "TEXT"),)

# F5.20 (v10): as sugestões ao vivo (uma linha por pedido) e as opções delas, com a avaliação (uma linha por opção, apagadas
# com a sugestão, que vai com a reunião); `meetings.goal` ("Meu objetivo nesta reunião") por `_add_columns`. A volta é
# `MAIN_DOWNS[10]` em `store/downgrade.py`.
MAIN_V10: tuple[str, ...] = (
    ("CREATE TABLE IF NOT EXISTS suggestions ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE, t_ms INTEGER NOT NULL,"
    "  mode TEXT NOT NULL, nudge TEXT, goal TEXT, since_t_ms INTEGER NOT NULL DEFAULT 0, until_caption_id INTEGER NOT NULL DEFAULT 0,"
    "  t_until_ms INTEGER NOT NULL DEFAULT 0, anchored INTEGER NOT NULL DEFAULT 0, raw_chars INTEGER NOT NULL DEFAULT 0,"
    "  input_chars INTEGER NOT NULL DEFAULT 0, thread_summary TEXT, data_json TEXT, text_llm TEXT, provider TEXT, model TEXT,"
    "  prompt_version TEXT, call_id INTEGER, cost_usd REAL, cost_estimated INTEGER NOT NULL DEFAULT 0, first_ms INTEGER,"
    "  total_ms INTEGER, status TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL)"),
    "CREATE INDEX IF NOT EXISTS idx_suggestions_meeting ON suggestions(meeting_id, id)",
    ("CREATE TABLE IF NOT EXISTS suggestion_options ("
    "  id INTEGER PRIMARY KEY, suggestion_id INTEGER NOT NULL REFERENCES suggestions(id) ON DELETE CASCADE, idx INTEGER NOT NULL,"
    "  kind TEXT NOT NULL, text TEXT NOT NULL, facts_json TEXT NOT NULL DEFAULT '[]', evidence TEXT NOT NULL, rating INTEGER,"
    "  reason TEXT, used INTEGER NOT NULL DEFAULT 0, rated_at TEXT, UNIQUE (suggestion_id, idx))"),
    "CREATE INDEX IF NOT EXISTS idx_suggestion_options_rated ON suggestion_options(rated_at)",
)
MAIN_V10_COLUMNS: tuple[tuple[str, str, str], ...] = (("meetings", "goal", "TEXT"),)

# F5.21 (v11): a tela das sugestões ao vivo, uma linha por pedido com a tela (o estado, a fonte, o rótulo do app, as dimensões
# e os bytes do que foi enviado, as janelas pintadas de preto, a miniatura sempre e a cópia de 960 px com `suggest.screen_keep`;
# vai com a sugestão); `suggestions.screen_summary` (o resumo que a LLM devolveu) e `suggestion_options.screen` (a opção que
# usou a tela) por `_add_columns`. A volta é `MAIN_DOWNS[11]` em `store/downgrade.py`.
MAIN_V11: tuple[str, ...] = (
    ("CREATE TABLE IF NOT EXISTS suggestion_screens ("
    "  suggestion_id INTEGER PRIMARY KEY REFERENCES suggestions(id) ON DELETE CASCADE, status TEXT NOT NULL, source TEXT NOT NULL,"
    "  app TEXT NOT NULL, width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0,"
    "  covered INTEGER NOT NULL DEFAULT 0, thumb BLOB, data BLOB)"),
)
MAIN_V11_COLUMNS: tuple[tuple[str, str, str], ...] = (("suggestions", "screen_summary", "TEXT"),
                                                      ("suggestion_options", "screen", "INTEGER NOT NULL DEFAULT 0"))

# F5.27 (v12): `meetings.screen_file`, o arquivo mensal da tela da reunião (nulo: reunião sem tela), por `_add_columns`; a ida
# religa as reuniões aos arquivos da tela que já estão na pasta (`screen_file.relink_meetings`). A volta é `MAIN_DOWNS[12]`.
MAIN_V12_COLUMNS: tuple[tuple[str, str, str], ...] = (("meetings", "screen_file", "TEXT"),)

# F6.10 (v13): `meetings.minutes_template`, modelo de ata escolhido para a reunião (nulo: "padrao"). A volta é `MAIN_DOWNS[13]`.
MAIN_V13_COLUMNS: tuple[tuple[str, str, str], ...] = (("meetings", "minutes_template", "TEXT"),)

# F6.11 (v14): `series` e `meetings.series_id` (ON DELETE SET NULL, CP3) + índice. A volta é `MAIN_DOWNS[14]`.
MAIN_V14: tuple[str, ...] = (
    ("CREATE TABLE IF NOT EXISTS series ("
    "  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, description TEXT, glossary TEXT,"
    "  default_participants TEXT, minutes_template TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"),
)
MAIN_V14_COLUMNS: tuple[tuple[str, str, str], ...] = (("meetings", "series_id", "INTEGER REFERENCES series(id) ON DELETE SET NULL"),)
MAIN_V14_INDEXES: tuple[str, ...] = ("CREATE INDEX IF NOT EXISTS idx_meetings_series ON meetings(series_id)",)

# F6.9 (v15): `screen_chapters`, miniaturas JPEG de capítulos visuais da tela gravada (`ON DELETE CASCADE`). A volta é `MAIN_DOWNS[15]`.
MAIN_V15: tuple[str, ...] = (
    ("CREATE TABLE IF NOT EXISTS screen_chapters ("
     "  id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,"
     "  idx INTEGER NOT NULL, t_ms INTEGER NOT NULL, chunk_idx INTEGER NOT NULL,"
     "  width INTEGER NOT NULL, height INTEGER NOT NULL, diff_score REAL NOT NULL,"
     "  jpeg BLOB NOT NULL, created_at TEXT NOT NULL, UNIQUE (meeting_id, idx))"),
    "CREATE INDEX IF NOT EXISTS idx_screen_chapters_meeting ON screen_chapters(meeting_id, t_ms)",
)

# F6.14 (v16): `people.nickname` (apelido/nome preferido opcional na exibição da reunião), por `_add_columns`. A volta é `MAIN_DOWNS[16]`.
MAIN_V16_COLUMNS: tuple[tuple[str, str, str], ...] = (("people", "nickname", "TEXT"),)

FTS5_MISSING = ("o SQLite deste Python não tem FTS5 ({error}); a busca da F5 precisa dele: use o Python 3.12 do python.org "
                "(Windows) ou um sqlite3 com FTS5 (Linux e macOS)")


def fts5_error() -> str | None:
    """None quando o SQLite deste Python tem FTS5 com `unicode61 remove_diacritics 2`; senão a mensagem do SQLite. Testado
    numa conexão à parte em memória: a migração não começa pela metade."""
    try:
        probe = sqlite3.connect(":memory:", uri=True)          # `uri` como toda conexão do Store (R2-02)
    except sqlite3.Error as e:
        return str(e)
    try:
        probe.execute("CREATE VIRTUAL TABLE probe USING fts5(x, tokenize='unicode61 remove_diacritics 2')")
    except sqlite3.Error as e:
        return str(e)
    finally:
        probe.close()
    return None


AUDIO_PAGE_SIZE = 32768          # blobs de ~1,5 MB: 2x no INSERT e no blobopen (M-19)
# arquivo de áudio novo, antes da primeira tabela: páginas de 32 KB (M-19) e, F5.6 (A-38), `auto_vacuum` incremental (excluir
# uma reunião devolve o espaço em passos curtos, sem o VACUUM inteiro que travaria a gravação do mês); sem migração (A-47)
AUDIO_NEW_FILE: tuple[str, ...] = (f"PRAGMA {{s}}.page_size = {AUDIO_PAGE_SIZE}", "PRAGMA {s}.auto_vacuum = INCREMENTAL")

AUDIO_V1: tuple[str, ...] = (
    ("CREATE TABLE IF NOT EXISTS {s}.audio_chunks ("
    "  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL, channel TEXT NOT NULL, idx INTEGER NOT NULL,"
    "  t_start_ms INTEGER NOT NULL, frames INTEGER NOT NULL, sample_rate INTEGER NOT NULL,"
    "  gap_frames INTEGER NOT NULL DEFAULT 0, flac BLOB NOT NULL, created_at TEXT NOT NULL,"
    "  UNIQUE (meeting_id, channel, idx))"),
    "CREATE INDEX IF NOT EXISTS {s}.idx_chunks_meeting ON audio_chunks(meeting_id, channel, t_start_ms)",
)

# Colunas de data reescritas pela migração v2 (hora local com offset, F1.1 A5)
MAIN_DATE_COLUMNS: dict[str, tuple[str, ...]] = {
    "settings": ("updated_at",), "presets": ("updated_at",), "people": ("created_at", "updated_at"),
    "providers": ("updated_at",), "meetings": ("started_at", "ended_at"), "markers": ("created_at",),
    "events": ("created_at",), "revisions": ("created_at",), "captions": ("created_at",),
    "summaries": ("created_at",), "voice_profiles": ("updated_at",), "voice_embeddings": ("created_at",),
    "schema_migrations": ("applied_at",),
}
AUDIO_DATE_COLUMNS: dict[str, tuple[str, ...]] = {"audio_chunks": ("created_at",), "schema_migrations": ("applied_at",)}

# (versão, statements) para migrações só de esquema; (versão, None) quando a migração é código Python em core.py
type Migration = tuple[int, tuple[str, ...] | None]
MAIN_MIGRATIONS: list[Migration] = [
    (1, MAIN_V1),
    (2, None),        # datas com offset (A5)
    (3, None),        # meetings.audio_file (ALTER TABLE idempotente em Python) preenchido com o arquivo legado (M-19)
    (4, MAIN_V4),     # F2: tabelas da fila e dos clusters; colunas novas em Python (MAIN_V4_COLUMNS)
    (5, None),        # F2 revisão: calib_n e voice_embeddings.cluster_id (MAIN_V5_COLUMNS)
    (6, MAIN_V6),     # F3: llm_calls, chat_messages, llm_prices; colunas, índices, sementes e provedores em Python
    (7, None),        # F4: colunas de `captions` e `presets` e o índice das legendas (MAIN_V7_COLUMNS, MAIN_V7_INDEXES)
    (8, None),        # F5: base consultável (MAIN_V8_RAG, CHAT_V8_*), com a guarda da CP3 e o FTS5 como requisito
    (9, None),        # F5.10: `chat_messages.trace_json` (MAIN_V9_COLUMNS); a volta em `store/downgrade.py`
    (10, MAIN_V10),   # F5.20: `suggestions`, `suggestion_options` e `meetings.goal` (MAIN_V10_COLUMNS); a volta em `downgrade.py`
    (11, MAIN_V11),   # F5.21: `suggestion_screens`, o resumo da tela e a tela por opção (MAIN_V11_COLUMNS); a volta em `downgrade.py`
    (12, None),       # F5.27: `meetings.screen_file` (MAIN_V12_COLUMNS) e a religação aos arquivos da tela; a volta em `downgrade.py`
    (13, None),       # F6.10: `meetings.minutes_template` (MAIN_V13_COLUMNS); a volta em `downgrade.py`
    (14, MAIN_V14),   # F6.11: `series` e `meetings.series_id` (MAIN_V14_COLUMNS, MAIN_V14_INDEXES); a volta em `downgrade.py`
    (15, MAIN_V15),   # F6.9: `screen_chapters` e `idx_screen_chapters_meeting`; a volta em `downgrade.py`
    (16, None),       # F6.14: `people.nickname` (MAIN_V16_COLUMNS); a volta em `downgrade.py`
]
AUDIO_MIGRATIONS: list[Migration] = [
    (1, AUDIO_V1),
    (2, None),        # datas com offset (A5)
]
MAIN_SCHEMA_VERSION = MAIN_MIGRATIONS[-1][0]
AUDIO_SCHEMA_VERSION = AUDIO_MIGRATIONS[-1][0]
SCHEMA_VERSION = MAIN_SCHEMA_VERSION
