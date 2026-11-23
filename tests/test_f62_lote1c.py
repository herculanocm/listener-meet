"""Testes do Lote 6.2C (F6.2): bloco `identity` no `--check` (`decision_source`, G3) e grafo de co-participação."""
from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from listener.__main__ import main, meeting_report
from listener.model import ClusterStatus, DecisionSource, JobKind, JobStatus
from listener.pipeline.cooccurrence import cooccurrence_scores, rank_candidates, recent_participation_counts
from listener.pipeline.report import MISSING_SOURCE, meeting_identity, overall_identity
from listener.pipeline.runner import USER_CLUSTER
from listener.store import Store
from listener.store.segments import ClusterInsert
from tests.test_main_check import _reports


@dataclass(frozen=True)
class _Cand:
    id: int
    name: str


def _insert_cluster(
    store: Store,
    meeting_id: int,
    job_id: int,
    label: str,
    status: ClusterStatus,
    *,
    channel: str = "R",
    person_id: int | None = None,
    similarity: float | None = None,
    decision_source: DecisionSource | str | None = None,
    merged_into: int | None = None,
    llm_person_id: int | None = None,
    llm_name: str | None = None,
) -> int:
    cid = store.segments.insert_clusters(
        [ClusterInsert(meeting_id, job_id, channel, label, 5_000, None, "m", status, person_id, similarity, None)]
    )[label]
    updates: dict[str, object] = {}
    if decision_source is not None:
        updates["decision_source"] = str(decision_source)
    if merged_into is not None:
        updates["merged_into"] = merged_into
    if updates:
        store.segments.update_cluster(cid, **updates)
    if llm_person_id is not None or llm_name is not None:
        store._x(
            "UPDATE clusters SET llm_person_id = ?, llm_name = ? WHERE id = ?",
            (llm_person_id, llm_name, cid),
        )
    return cid


def _done_job(store: Store, meeting_id: int, kind: JobKind = JobKind.MEETING) -> int:
    jid = store.jobs.enqueue(meeting_id, kind)
    store.jobs.claim(pid=1, kinds=(str(kind),))
    store.jobs.finish(jid, JobStatus.DONE)
    return jid


# ---------------------------------------------------------------- 1. Relatório de identidade (`pipeline/report.py`)
def test_meeting_identity_returns_none_when_no_active_clusters(store: Store) -> None:
    mid = store.create_meeting("Reunião vazia", "Teams", None, None)
    assert meeting_identity(store, mid) is None

    # Só L/__user__ e um cluster mesclado: continua None (nenhum cluster vigente real)
    jid = _done_job(store, mid)
    me = store.upsert_me("Eu")
    _insert_cluster(store, mid, jid, USER_CLUSTER, ClusterStatus.AUTO, channel="L", person_id=me)
    _insert_cluster(store, mid, jid, "SPK_0", ClusterStatus.UNNAMED, merged_into=999)
    assert meeting_identity(store, mid) is None


def test_meeting_identity_counts_all_statuses_sources_legacy_and_rates(store: Store) -> None:
    me = store.upsert_me("Pessoa Secreta Eu")
    ana = store.people.create_person("Ana Secreta")
    bia = store.people.create_person("Bia Secreta")
    mid = store.create_meeting("Título Confidencial", "Teams", None, None)
    jid = _done_job(store, mid)

    # Excluídos: L/L e mesclado
    _insert_cluster(store, mid, jid, USER_CLUSTER, ClusterStatus.AUTO, channel="L", person_id=me)
    keep = _insert_cluster(store, mid, jid, "AUTO_LEG", ClusterStatus.AUTO, person_id=ana, similarity=0.88, decision_source=None)
    _insert_cluster(store, mid, jid, "MERGED", ClusterStatus.CONFIRMED, person_id=ana, merged_into=keep)
    # Vigentes: auto explícito + todas as origens confirmadas + legado sem origem + pendentes + ignorado
    _insert_cluster(store, mid, jid, "AUTO_EXP", ClusterStatus.AUTO, person_id=bia, similarity=0.91, decision_source=DecisionSource.AUTO)
    _insert_cluster(store, mid, jid, "PYA", ClusterStatus.CONFIRMED, person_id=ana, similarity=0.61,
                    decision_source=DecisionSource.USER_PYANNOTE, llm_person_id=bia)
    _insert_cluster(store, mid, jid, "LLM", ClusterStatus.CONFIRMED, person_id=bia,
                    decision_source=DecisionSource.USER_LLM, llm_person_id=bia)
    _insert_cluster(store, mid, jid, "OUTRO", ClusterStatus.CONFIRMED, person_id=ana, similarity=0.58,
                    decision_source=DecisionSource.USER_OTHER, llm_name="Carlos")
    _insert_cluster(store, mid, jid, "USR", ClusterStatus.CONFIRMED, person_id=bia, decision_source=DecisionSource.USER)
    _insert_cluster(store, mid, jid, "LEG_CONF", ClusterStatus.CONFIRMED, person_id=ana, decision_source=None)
    _insert_cluster(store, mid, jid, "AMB", ClusterStatus.AMBIGUOUS, person_id=ana, similarity=0.60)
    _insert_cluster(store, mid, jid, "SEM", ClusterStatus.UNNAMED, llm_person_id=bia)
    _insert_cluster(store, mid, jid, "IGN", ClusterStatus.IGNORED, decision_source=DecisionSource.USER_LLM)

    res = meeting_identity(store, mid)
    assert res is not None
    assert (res["total"], res["decided"], res["pending"]) == (10, 7, 2)
    assert res["by_status"] == {"auto": 2, "confirmado": 5, "ambíguo": 1, "sem_nome": 1, "ignorado": 1}
    assert res["by_decision_source"] == {
        "auto": 2, "usuario": 1, "usuario_pyannote": 1, "usuario_llm": 1, "usuario_outro": 1, MISSING_SOURCE: 1,
    }
    assert res["auto_rate"] == pytest.approx(2 / 10)
    assert res["llm_accept_rate"] == pytest.approx(round(1 / 3, 4))    # PYA (rej), LLM (ac), OUTRO (rej); SEM e IGN fora
    assert res["pyannote_accept_rate"] == pytest.approx(0.5)           # PYA (ac), OUTRO (rej)
    dumped = json.dumps(res, ensure_ascii=False)
    for forbidden in ("Secreta", "Confidencial", "Carlos"):
        assert forbidden not in dumped


def test_meeting_identity_filters_by_current_job_and_omits_sem_origem_when_absent(store: Store) -> None:
    ana = store.people.create_person("Ana")
    mid = store.create_meeting("Reunião reprocessada", "Teams", None, None)
    j1 = _done_job(store, mid, JobKind.MEETING)
    j2 = _done_job(store, mid, JobKind.REPROCESS)
    # Job antigo (ignorado) e job de reprocessamento em andamento (não concluído -> j2 continua vigente)
    j3 = store.jobs.enqueue(mid, JobKind.REPROCESS)
    store.jobs.claim(pid=1, kinds=(str(JobKind.REPROCESS),))

    _insert_cluster(store, mid, j1, "OLD_0", ClusterStatus.UNNAMED)
    _insert_cluster(store, mid, j2, "CUR_0", ClusterStatus.AUTO, person_id=ana, decision_source=None)
    _insert_cluster(store, mid, j3, "NEW_0", ClusterStatus.UNNAMED)

    res = meeting_identity(store, mid)
    assert res is not None
    assert res["total"] == 1
    assert res["by_status"]["auto"] == 1
    assert res["by_decision_source"]["auto"] == 1
    assert MISSING_SOURCE not in res["by_decision_source"]
    assert res["llm_accept_rate"] is None
    assert res["pyannote_accept_rate"] is None


def test_overall_identity_aggregates_across_meetings_and_handles_empty_db(store: Store) -> None:
    empty = overall_identity(store)
    assert empty["meetings_with_clusters"] == 0
    assert empty["total"] == 0
    assert empty["auto_rate"] is None
    assert empty["llm_accept_rate"] is None
    assert empty["pyannote_accept_rate"] is None

    ana = store.people.create_person("Ana")
    bia = store.people.create_person("Bia")
    m1 = store.create_meeting("M1", "Teams", None, None)
    m2 = store.create_meeting("M2", "Teams", None, None)
    m3 = store.create_meeting("M3 vazia", "Teams", None, None)
    assert m3 > 0
    j1_old = _done_job(store, m1, JobKind.MEETING)
    j1 = _done_job(store, m1, JobKind.REPROCESS)
    j2 = _done_job(store, m2, JobKind.MEETING)

    _insert_cluster(store, m1, j1_old, "STALE", ClusterStatus.UNNAMED)
    _insert_cluster(store, m1, j1, "A0", ClusterStatus.AUTO, person_id=ana, decision_source=None)
    _insert_cluster(store, m1, j1, "A1", ClusterStatus.CONFIRMED, person_id=bia, decision_source=DecisionSource.USER_LLM, llm_person_id=bia)
    _insert_cluster(
        store, m2, j2, "B0", ClusterStatus.CONFIRMED, person_id=ana, similarity=0.65, decision_source=DecisionSource.USER_PYANNOTE
    )
    _insert_cluster(store, m2, j2, "B1", ClusterStatus.UNNAMED)

    agg = overall_identity(store)
    assert agg["meetings_with_clusters"] == 2
    assert agg["total"] == 4
    assert agg["decided"] == 3
    assert agg["pending"] == 1
    assert agg["by_status"] == {"auto": 1, "confirmado": 2, "ambíguo": 0, "sem_nome": 1, "ignorado": 0}
    assert agg["by_decision_source"] == {"auto": 1, "usuario": 0, "usuario_pyannote": 1, "usuario_llm": 1, "usuario_outro": 0}
    assert agg["auto_rate"] == pytest.approx(0.25)
    assert agg["llm_accept_rate"] == pytest.approx(1.0)
    assert agg["pyannote_accept_rate"] == pytest.approx(1.0)


# ---------------------------------------------------------------- 2. Integração `--check` CLI
def test_check_cli_outputs_identity_readonly_and_handles_errors(tmp_path, capsys, monkeypatch) -> None:
    db = tmp_path / "db"
    with Store(db) as store:
        me = store.upsert_me("Usuário Dono")
        ana = store.people.create_person("Ana Privada")
        m_with = store.create_meeting("Reunião Privada A", "Teams", None, None)
        m_without = store.create_meeting("Reunião Privada B", "Teams", None, None)
        jid = _done_job(store, m_with)
        _insert_cluster(store, m_with, jid, USER_CLUSTER, ClusterStatus.AUTO, channel="L", person_id=me)
        _insert_cluster(store, m_with, jid, "SPK_0", ClusterStatus.AUTO, person_id=ana, decision_source=None)
        _insert_cluster(
            store, m_with, jid, "SPK_1", ClusterStatus.CONFIRMED, person_id=ana, decision_source=DecisionSource.USER_LLM, llm_person_id=ana
        )

    before = {p.name: p.stat().st_size for p in db.iterdir() if p.suffix == ".db"}
    assert main(["--check", str(db)]) == 0
    raw = capsys.readouterr().out
    out = _reports(raw)

    by_meeting = {r["meeting"]: r for r in out if "meeting" in r}
    assert "identity" not in by_meeting[m_without]
    ident = by_meeting[m_with]["identity"]
    assert ident["total"] == 2
    assert ident["by_decision_source"]["auto"] == 1
    assert ident["by_decision_source"]["usuario_llm"] == 1
    assert ident["llm_accept_rate"] == pytest.approx(1.0)

    summary = out[-1]
    assert "rag" in summary and "identity" in summary
    assert summary["identity"]["meetings_with_clusters"] == 1
    assert summary["identity"]["total"] == 2
    assert "Ana Privada" not in raw and "Usuário Dono" not in raw and "Reunião Privada" not in raw

    after = {p.name: p.stat().st_size for p in db.iterdir() if p.suffix == ".db"}
    assert before == after and all(p.stat().st_size == 0 for p in db.glob("*.db-wal"))

    # Falha isolada em meeting_identity nunca derruba o meeting_report
    import listener.pipeline.report as report_mod

    monkeypatch.setattr(report_mod, "meeting_identity", lambda _s, _m: (_ for _ in ()).throw(RuntimeError("falha simulada")))
    with Store.open_readonly(db) as ro:
        rep = meeting_report(ro, m_with)
    assert rep["identity"] == {"error": "RuntimeError: falha simulada"}


# ---------------------------------------------------------------- 3. Grafo de co-participação (`pipeline/cooccurrence.py`)
def test_cooccurrence_scores_excludes_is_me_merges_pending_and_current_meeting(store: Store) -> None:
    me = store.upsert_me("Eu")
    ana = store.people.create_person("Ana")
    bia = store.people.create_person("Bia")
    carlos = store.people.create_person("Carlos")
    diego = store.people.create_person("Diego")
    eva = store.people.create_person("Eva")

    m1 = store.create_meeting("M1", "Teams", None, None)
    m2 = store.create_meeting("M2", "Teams", None, None)
    m3 = store.create_meeting("M3 só Eu e Diego", "Teams", None, None)
    m_cur = store.create_meeting("M4 atual", "Teams", None, None)

    # M1: Eu, Ana, Bia (2 clusters da Bia -> deve contar 1), Carlos (confirmado), Eva (sem_nome -> ignorada)
    _insert_cluster(store, m1, 1, USER_CLUSTER, ClusterStatus.AUTO, channel="L", person_id=me)
    _insert_cluster(store, m1, 1, "S1", ClusterStatus.AUTO, person_id=ana)
    b1 = _insert_cluster(store, m1, 1, "S2", ClusterStatus.AUTO, person_id=bia)
    _insert_cluster(store, m1, 1, "S3", ClusterStatus.CONFIRMED, person_id=bia)
    _insert_cluster(store, m1, 1, "S4", ClusterStatus.CONFIRMED, person_id=carlos)
    _insert_cluster(store, m1, 1, "S5", ClusterStatus.UNNAMED, person_id=eva)
    _insert_cluster(store, m1, 1, "S6", ClusterStatus.CONFIRMED, person_id=diego, merged_into=b1)

    # M2: Eu, Ana, Bia
    _insert_cluster(store, m2, 2, USER_CLUSTER, ClusterStatus.AUTO, channel="L", person_id=me)
    _insert_cluster(store, m2, 2, "S1", ClusterStatus.CONFIRMED, person_id=ana)
    _insert_cluster(store, m2, 2, "S2", ClusterStatus.AUTO, person_id=bia)

    # M3: Eu e Diego (Ana NÃO participou -> Diego não deve receber co-ocorrência via `me`!)
    _insert_cluster(store, m3, 3, USER_CLUSTER, ClusterStatus.AUTO, channel="L", person_id=me)
    _insert_cluster(store, m3, 3, "S1", ClusterStatus.AUTO, person_id=diego)

    # M4 (atual): Ana e Eva decididas — deve ser ignorada quando `exclude_meeting_id=m_cur`
    _insert_cluster(store, m_cur, 4, "S1", ClusterStatus.AUTO, person_id=ana)
    _insert_cluster(store, m_cur, 4, "S2", ClusterStatus.CONFIRMED, person_id=eva)

    # Somente `is_me` como âncora -> vazio (não conecta o banco inteiro)
    assert cooccurrence_scores(store, [me], exclude_meeting_id=m_cur) == {}
    assert cooccurrence_scores(store, [], exclude_meeting_id=m_cur) == {}

    # Com [me, ana] e excluindo m_cur: só reuniões de Ana (M1, M2) -> Bia=2, Carlos=1; Diego=0, Eva=0, Ana/Me fora
    scores = cooccurrence_scores(store, [me, ana], exclude_meeting_id=m_cur)
    assert scores == {bia: 2, carlos: 1}

    # Sem excluir m_cur: Eva também co-ocorre com Ana em M4
    scores_all = cooccurrence_scores(store, [me, ana])
    assert scores_all == {bia: 2, carlos: 1, eva: 1}

    # Frequência de participação distinta (desempate)
    recent = recent_participation_counts(store, exclude_meeting_id=m_cur)
    assert recent == {me: 3, ana: 2, bia: 2, carlos: 1, diego: 1}


def _seed_ranking_graph(store: Store) -> tuple[dict[str, int], list[_Cand]]:
    ids = {
        "me": store.upsert_me("Zeca Eu"),
        "ana": store.people.create_person("Ana"),
        "bia": store.people.create_person("Bia"),
        "carlos": store.people.create_person("Carlos"),
        "diego": store.people.create_person("Diego"),
        "eva": store.people.create_person("Eva"),
        "flavio": store.people.create_person("Flavio"),
    }
    history = (
        ("me", "ana", "carlos"), ("me", "ana", "carlos"), ("me", "ana", "bia"),
        ("me", "diego"), ("me", "diego"), ("me", "diego"), ("me", "flavio"),
    )
    for i, members in enumerate(history, start=1):
        mid = store.create_meeting(f"M{i}", "Teams", None, None)
        for idx, name in enumerate(members):
            _insert_cluster(store, mid, i, f"S{idx}", ClusterStatus.AUTO, person_id=ids[name])
    people = [
        _Cand(ids["flavio"], "Flavio"), _Cand(ids["eva"], "Eva"), _Cand(ids["diego"], "Diego"),
        _Cand(ids["carlos"], "Carlos"), _Cand(ids["bia"], "Bia"), _Cand(ids["ana"], "Ana"), _Cand(ids["me"], "Zeca Eu"),
    ]
    return ids, people


def test_rank_candidates_orders_anchors_cooccurrence_recent_and_name(store: Store) -> None:
    ids, people = _seed_ranking_graph(store)
    ranked, co = rank_candidates(store, people, [ids["me"], ids["ana"]], get_id=lambda p: p.id, get_name=lambda p: p.name)
    assert co == {ids["carlos"]: 2, ids["bia"]: 1}
    assert [p.id for p in ranked] == [ids["me"], ids["ana"], ids["carlos"], ids["bia"], ids["diego"], ids["flavio"], ids["eva"]]

    # Desempate alfabético case-insensitive quando co=0 e recent=0
    gabi, albert = store.people.create_person("gabi"), store.people.create_person("Albert")
    tied = [_Cand(gabi, "gabi"), _Cand(ids["eva"], "Eva"), _Cand(albert, "Albert")]
    ranked_tied, co_tied = rank_candidates(store, tied, [ids["me"]], get_id=lambda p: p.id, get_name=lambda p: p.name)
    assert co_tied == {}
    assert [p.name for p in ranked_tied] == ["Albert", "Eva", "gabi"]


def test_rank_candidates_respects_cap_and_never_cuts_anchors(store: Store) -> None:
    ids, people = _seed_ranking_graph(store)
    capped, _ = rank_candidates(store, people, [ids["me"], ids["ana"]], get_id=lambda p: p.id, get_name=lambda p: p.name, cap=4)
    assert [p.id for p in capped] == [ids["me"], ids["ana"], ids["carlos"], ids["bia"]]

    all_anchors = [ids["me"], ids["ana"], ids["bia"], ids["carlos"]]
    preserved, _ = rank_candidates(store, people, all_anchors, get_id=lambda p: p.id, get_name=lambda p: p.name, cap=2)
    assert len(preserved) == 4 and {p.id for p in preserved} == set(all_anchors)
    assert rank_candidates(store, [], [ids["ana"]], get_id=lambda p: p.id, get_name=lambda p: p.name) == ([], {})
