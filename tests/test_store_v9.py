"""F5.10 L2 (Dados): as migrações com volta do banco principal (`v9` `chat_messages.trace_json`, `v10` `meetings.goal` +
tabelas de sugestões preservadas no esquema, `v11` tabelas/colunas de tela preservadas no esquema, `v12` `screen_file`, `v13`
`minutes_template`, `v14` `series`). Up, down e
up com os ids intactos; o app v8 abre o banco depois da volta; a volta recusa o que não tem volta e o banco de um app mais
novo; uma falha no meio desfaz só a versão em que caiu; a linha de comando `--downgrade`; e `meetings.goal` na criação, na
troca (`set_goal`) e em `revisions`."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from listener.__main__ import main
from listener.model import ChatRole
from listener.store import Store
from listener.store import core as store_core
from listener.store import downgrade as down
from listener.store.schema import MAIN_MIGRATIONS, MAIN_SCHEMA_VERSION

TRACE = {"rodadas": [{"n": 1, "consultas": [{"sql": "SELECT count(*) FROM reunioes", "params": [], "linhas": 1, "ms": 2.0}]}]}


def _raw(folder: Path) -> sqlite3.Connection:
    return sqlite3.connect(folder / "listener.db")


def _columns(folder: Path, table: str = "chat_messages") -> set[str]:
    with _raw(folder) as c:
        return {str(r[1]) for r in c.execute(f"PRAGMA table_info({table})")}


def _tables(folder: Path) -> set[str]:
    with _raw(folder) as c:
        return {str(r[0]) for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _versions(folder: Path) -> tuple[int, int]:
    conn = _raw(folder)
    try:
        return int(conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]), int(
            conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _messages(folder: Path) -> list[tuple[Any, ...]]:
    conn = _raw(folder)
    try:
        rows = conn.execute("SELECT id, meeting_id, thread_id, role, text, citations_json FROM chat_messages ORDER BY id")
        return [tuple(r) for r in rows]
    finally:
        conn.close()


def _seed(folder: Path) -> tuple[list[tuple[Any, ...]], int]:
    with Store(folder) as s:
        mid = s.create_meeting("Orçamento", None, None, None)
        s.chat.add(mid, ChatRole.USER, "qual o prazo?")
        thread = s.chat.create_thread("quantas reuniões?")
        s.chat.add(None, ChatRole.USER, "quantas reuniões?", thread_id=thread)
        answer = s.chat.add(None, ChatRole.ASSISTANT, "Três [R1].", "gemini", "m", [{"alias": "R1", "meeting_id": mid}], 0.001,
                            thread_id=thread, trace=TRACE)
        assert json.loads(s.chat.get(answer)["trace_json"]) == TRACE and s.schema_version() == MAIN_SCHEMA_VERSION
    return _messages(folder), thread


def test_v9_up_down_up_keeps_the_ids_and_the_v8_app_opens_after_the_down(tmp_path, monkeypatch):
    before, thread = _seed(tmp_path)
    cur = MAIN_SCHEMA_VERSION
    assert "trace_json" in _columns(tmp_path) and _versions(tmp_path) == (cur, cur)
    assert down.downgrade(tmp_path, 8) == list(range(cur, 8, -1))
    assert "trace_json" not in _columns(tmp_path) and _versions(tmp_path) == (8, 8) and _messages(tmp_path) == before
    assert down.downgrade(tmp_path, 8) == []                                           # já está lá: nada a fazer
    monkeypatch.setattr(store_core, "MAIN_MIGRATIONS", MAIN_MIGRATIONS[:8])            # o app da v8
    monkeypatch.setattr(store_core, "MAIN_SCHEMA_VERSION", 8)
    with Store(tmp_path) as old:
        assert old.schema_version() == 8 and [m["text"] for m in old.chat.list_for_thread(thread)] == ["quantas reuniões?", "Três [R1]."]
        old._x("INSERT INTO chat_messages(meeting_id, thread_id, role, text, created_at) VALUES (NULL, ?, 'user', 'e agora?', 'x')",
               (thread,))
    with Store.open_worker(tmp_path) as worker:
        assert worker.schema_version() == 8
    monkeypatch.undo()
    assert _versions(tmp_path) == (8, 8)
    with Store(tmp_path) as again:                                                      # o app de agora sobe de novo
        assert again.schema_version() == MAIN_SCHEMA_VERSION and "trace_json" in _columns(tmp_path)
        rows = again.chat.list_for_thread(thread)
        assert [(m["text"], m["trace_json"]) for m in rows] == [("quantas reuniões?", None), ("Três [R1].", None), ("e agora?", None)]
        assert again.chat.get(again.chat.add(None, ChatRole.ASSISTANT, "ok", thread_id=thread, trace=TRACE))["trace_json"] is not None
    assert _messages(tmp_path)[:len(before)] == before and _versions(tmp_path) == (cur, cur)


def test_the_down_refuses_what_has_no_way_back_and_a_newer_database(tmp_path):
    _seed(tmp_path)
    cur = MAIN_SCHEMA_VERSION
    with pytest.raises(ValueError, match="a versão 8 não tem volta: o menor destino possível é 8"):
        down.downgrade(tmp_path, 7)
    assert _versions(tmp_path) == (cur, cur) and "trace_json" in _columns(tmp_path)    # nada mudou
    with pytest.raises(FileNotFoundError):
        down.downgrade(tmp_path / "nada", 8)
    with _raw(tmp_path) as c:
        c.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (99, 'x')")
    with pytest.raises(ValueError, match="versão 99"):
        down.downgrade(tmp_path, 8)


def test_a_failure_in_the_middle_of_the_down_undoes_everything(tmp_path, monkeypatch):
    before, _thread = _seed(tmp_path)

    def boom(conn: sqlite3.Connection) -> None:
        down._down_v9(conn)                                                             # a coluna já saiu...
        raise RuntimeError("falha no meio da volta")                                    # ...e cai antes da linha da versão

    monkeypatch.setitem(down.MAIN_DOWNS, 9, boom)
    with pytest.raises(RuntimeError, match="falha no meio"):
        down.downgrade(tmp_path, 8)
    # a volta da v10 já tinha terminado (cada versão na sua transação); a da v9 caiu no meio e foi desfeita inteira
    assert _versions(tmp_path) == (9, 9) and "trace_json" in _columns(tmp_path) and _messages(tmp_path) == before


def test_the_command_line_down(tmp_path, capsys):
    _seed(tmp_path)
    assert main(["--downgrade", str(tmp_path), "8"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {
        "downgrade": "ok", "desfeitas": list(range(MAIN_SCHEMA_VERSION, 8, -1)),
    }
    assert main(["--downgrade", str(tmp_path), "oito"]) == 1
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["downgrade"] == "erro"
    assert _versions(tmp_path) == (8, 8)


def test_v10_on_a_v9_database_the_way_back_and_up_again(tmp_path, monkeypatch):
    monkeypatch.setattr(store_core, "MAIN_MIGRATIONS", MAIN_MIGRATIONS[:9])
    monkeypatch.setattr(store_core, "MAIN_SCHEMA_VERSION", 9)
    with Store(tmp_path) as old:
        assert old.schema_version() == 9
    assert "suggestions" not in _tables(tmp_path) and "goal" not in _columns(tmp_path, "meetings")
    monkeypatch.undo()
    with Store(tmp_path) as s:
        assert s.schema_version() == MAIN_SCHEMA_VERSION
        mid = s.create_meeting("Orçamento", None, None, None, goal="fechar o corte")
        s._x("INSERT INTO suggestions(meeting_id, t_ms, mode, status, created_at) VALUES (?, 60000, 'fala', 'ok', '2026-11-08')",
             (mid,))
        sid = int(s._q("SELECT id FROM suggestions")[0][0])
        s._x("INSERT INTO suggestion_options(suggestion_id, idx, kind, text, evidence) VALUES (?, 0, 'Perguntar', 'e o prazo?', 'ok')",
             (sid,))
    assert {"suggestions", "suggestion_options"} <= _tables(tmp_path) and "goal" in _columns(tmp_path, "meetings")
    assert down.downgrade(tmp_path, 9) == list(range(MAIN_SCHEMA_VERSION, 9, -1))
    assert not {"suggestions", "suggestion_options"} & _tables(tmp_path) and "goal" not in _columns(tmp_path, "meetings")
    with _raw(tmp_path) as c:
        assert c.execute("SELECT title FROM meetings").fetchall() == [("Orçamento",)]       # a reunião fica, sem o objetivo
    with Store(tmp_path) as again:
        assert again.schema_version() == MAIN_SCHEMA_VERSION and again.get_meeting(mid)["goal"] is None
        assert again._q("SELECT COUNT(*) FROM suggestions")[0][0] == 0


def test_the_goal_at_creation_and_when_it_changes(store):
    mid = store.create_meeting("Orçamento", None, None, None, goal="  fechar o corte  ")
    assert store.get_meeting(mid)["goal"] == "fechar o corte"
    assert store.get_meeting(store.create_meeting("Outra", None, None, None, goal="   "))["goal"] is None
    assert store.meetings.set_goal(mid, "aprovar a exceção") and not store.meetings.set_goal(mid, " aprovar a exceção ")
    assert store.meetings.set_goal(mid, "") and store.get_meeting(mid)["goal"] is None and not store.meetings.set_goal(999, "x")
    revs = store._q("SELECT before, after FROM revisions WHERE entity = 'meeting' AND entity_id = ? AND field = 'goal' ORDER BY id", (mid,))
    assert [tuple(r) for r in revs] == [("fechar o corte", "aprovar a exceção"), ("aprovar a exceção", None)]


def test_v11_on_a_v10_database_the_screens_and_the_way_back(tmp_path, monkeypatch):
    monkeypatch.setattr(store_core, "MAIN_MIGRATIONS", MAIN_MIGRATIONS[:10])
    monkeypatch.setattr(store_core, "MAIN_SCHEMA_VERSION", 10)
    with Store(tmp_path) as old:                                          # a sugestão e a opção da v10, com as colunas dela
        mid = old.create_meeting("Orçamento", None, None, None)
        old._x("INSERT INTO suggestions(meeting_id, t_ms, mode, status, created_at) VALUES (?, 60000, 'fala', 'ok', '2026-11-08')",
               (mid,))
        sid = int(old._q("SELECT id FROM suggestions")[0][0])
        old._x("INSERT INTO suggestion_options(suggestion_id, idx, kind, text, evidence) VALUES (?, 0, 'Perguntar', 'e o prazo?', 'ok')",
               (sid,))
        oid = int(old._q("SELECT id FROM suggestion_options")[0][0])
    monkeypatch.undo()
    with Store(tmp_path) as s:
        assert s.schema_version() == MAIN_SCHEMA_VERSION and s._q("SELECT screen FROM suggestion_options WHERE id = ?", (oid,))[0][0] == 0
        s._x("INSERT INTO suggestion_screens(suggestion_id, status, source, app, width, height, bytes, covered, thumb, data) "
             "VALUES (?, 'enviada', 'janela', 'janela do Teams', 1600, 900, 219000, 1, ?, ?)", (sid, b"thumb", b"copy"))
        s._x("UPDATE suggestions SET screen_summary = 'slide 1' WHERE id = ?", (sid,))
    assert down.downgrade(tmp_path, 10) == list(range(MAIN_SCHEMA_VERSION, 10, -1))
    assert "suggestion_screens" not in _tables(tmp_path) and "screen_summary" not in _columns(tmp_path, "suggestions")
    assert "screen" not in _columns(tmp_path, "suggestion_options")
    with _raw(tmp_path) as c:
        assert c.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0] == 1          # as sugestões ficam
    with Store(tmp_path) as again:
        assert again.schema_version() == MAIN_SCHEMA_VERSION and again._q("SELECT COUNT(*) FROM suggestion_screens")[0][0] == 0


def test_v16_nickname_migration_crud_merge_and_downgrade(tmp_path, monkeypatch):
    """F6.14: migração v15->v16 idempotente, CRUD/upsert_me de `nickname`, herança em `merge_people` e downgrade v16->v15."""
    from listener.pipeline import profile_ops

    monkeypatch.setattr(store_core, "MAIN_MIGRATIONS", MAIN_MIGRATIONS[:15])
    monkeypatch.setattr(store_core, "MAIN_SCHEMA_VERSION", 15)
    with Store(tmp_path) as old:
        assert old.schema_version() == 15
        legacy_id = old.people.create_person("Ana Silva", role="CFO")
    assert "nickname" not in _columns(tmp_path, "people")
    monkeypatch.undo()
    with Store(tmp_path) as s:
        assert s.schema_version() == MAIN_SCHEMA_VERSION >= 16 and "nickname" in _columns(tmp_path, "people")
        assert s.people.get_person(legacy_id)["nickname"] is None
        with s.connection() as conn:
            store_core._add_columns(conn, "main", (("people", "nickname", "TEXT"),))       # idempotente
        me_id = s.upsert_me("Eduardo Costa", role="CTO", nickname="  Dudu  ")
        assert s.get_me()["nickname"] == "Dudu"
        s.upsert_me("Eduardo Costa", role="CEO")                                           # None preserva apelido
        assert s.get_me()["nickname"] == "Dudu" and s.get_me()["id"] == me_id
        s.upsert_me("Eduardo Costa", role="CEO", nickname="   ")                           # vazio limpa para NULL
        assert s.get_me()["nickname"] is None
        p_keep = s.people.create_person("João Souza")
        p_drop = s.people.create_person("João S.", nickname=" Jota ")
        assert s.people.get_person(p_drop)["nickname"] == "Jota"
        s.people.update_person(p_drop, "João S.", role="PM")                               # None preserva
        assert s.people.get_person(p_drop)["nickname"] == "Jota"
        profile_ops.merge_people(s, p_keep, p_drop)                                        # CP3: herda apelido de drop
        assert s.people.get_person(p_keep)["nickname"] == "Jota"
        p_other = s.people.create_person("João Outro", nickname="Outro")
        profile_ops.merge_people(s, p_keep, p_other)                                       # keep já tem: preserva "Jota"
        assert s.people.get_person(p_keep)["nickname"] == "Jota"
        s.people.update_person(p_keep, "João Souza", nickname="")                          # "" limpa para NULL
        assert s.people.get_person(p_keep)["nickname"] is None
    assert down.downgrade(tmp_path, 15) == list(range(MAIN_SCHEMA_VERSION, 15, -1))
    assert "nickname" not in _columns(tmp_path, "people")
    with _raw(tmp_path) as c:
        names = {r[0] for r in c.execute("SELECT name FROM people")}
        assert {"Ana Silva", "Eduardo Costa", "João Souza"} <= names
    with Store(tmp_path) as again:
        assert again.schema_version() == MAIN_SCHEMA_VERSION and "nickname" in _columns(tmp_path, "people")
        assert again.people.get_person(legacy_id)["name"] == "Ana Silva" and again.people.get_person(legacy_id)["nickname"] is None
