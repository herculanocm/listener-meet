"""Testes do Lote 6B da F6 (`D-120`, `U-007`): consultas agregadas, `clear_person`, `merge_people`, `split_profile`,
`suggest_split_groups`, `delete_person(keep_names=...)`, `JobKind.EMBED_RANGE`, `unknown_voices` e `ProfilesPage`."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.model import Attribution, ClusterStatus, EmbeddingSource, JobKind, JobStatus, MeetingStatus, SegmentSource
from listener.pipeline import profile_ops, unknown_voices
from listener.pipeline.profiles import load_profile_refs
from listener.pipeline.runner import JobRunner
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.captions import CaptionInsert
from listener.store.profiles import MAX_REFS, REF_COS, normalize
from listener.store.segments import ClusterInsert, SegmentInsert
from tests.fake_pipeline import FakeDeps

MODEL = "fake-tone-256"


def _vec(axis: int, dim: int = 16, jitter: float = 0.0) -> np.ndarray:
    v = np.zeros(dim, np.float32)
    v[axis % dim] = 1.0
    if jitter:
        v[(axis + 1) % dim] = jitter
    return normalize(v)


def _tone_pcm(freq_hz: float, seconds: float = 2.0, sr: int = 16_000) -> np.ndarray:
    t = np.arange(int(seconds * sr), dtype=np.float32) / sr
    return (0.25 * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32)


def _done_meeting(store: Store, title: str = "Reunião", platform: str = "teams") -> tuple[int, int]:
    mid = store.create_meeting(title, platform, None, None)
    store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid, JobKind.MEETING)
    store.jobs.claim(pid=1, kinds=(JobKind.MEETING,))
    store.jobs.finish(jid, JobStatus.DONE)
    return mid, jid


def _add_voice(store: Store, mid: int, jid: int, label: str, vec: np.ndarray, *, status: ClusterStatus = ClusterStatus.UNNAMED,
               person_id: int | None = None, speech_ms: int = 12_000, channel: str = "R", model: str = MODEL) -> int:
    cid = store.segments.insert_clusters([
        ClusterInsert(mid, jid, channel, label, speech_ms, vec, model, status, person_id=person_id),
    ])[label]
    store.segments.insert_segments([
        SegmentInsert(mid, jid, channel, 1000, 6000, f"fala {label}", Attribution.PYANNOTE, SegmentSource.FINAL,
                      cluster=label, cluster_id=cid, person_id=person_id),
    ])
    return cid


# ---------------------------------------------------------------- store e profile_ops
def test_people_summary_samples_and_clear_person(store: Store):
    me = store.upsert_me("Eu", role="PM", company="Acme")
    ana = store.people.create_person("Ana", role="CFO", company="Beta")
    bia = store.people.create_person("Bia")
    mid, jid = _done_meeting(store, "Diretoria")
    cid = _add_voice(store, mid, jid, "SPK_0", _vec(0), status=ClusterStatus.CONFIRMED, person_id=ana)
    seg_id = store.segments.first_segment_id(mid, jid, cid)
    pid = store.profiles.confirm(ana, MODEL, _vec(0), mid, segment_id=seg_id, platform="teams", cluster_id=cid)
    store.profiles.add_embedding(pid, _vec(1), EmbeddingSource.AUTO, meeting_id=mid)
    store.profiles.add_embedding(pid, _vec(2), EmbeddingSource.INVALID, meeting_id=mid)
    summary = {int(r["id"]): r for r in store.people.list_people_summary()}
    assert summary[me]["is_me"] == 1 and summary[me]["sample_count"] == 0 and not summary[me]["has_profile"]
    assert summary[ana]["meeting_count"] == 1 and summary[ana]["sample_count"] == 1 and summary[ana]["has_profile"]
    assert summary[bia]["meeting_count"] == 0 and summary[bia]["sample_count"] == 0 and not summary[bia]["has_profile"]
    samples = store.profiles.list_samples(ana)
    assert len(samples) == 1 and samples[0]["cluster_id"] == cid and samples[0]["segment_id"] == seg_id
    assert samples[0]["model"] == MODEL and samples[0]["source"] == EmbeddingSource.CONFIRM
    # clear_person apaga vetores e perfis, mantendo a pessoa e o nome nas reuniões antigas
    assert store.profiles.clear_person(ana) == 3
    assert store.people.get_person(ana) is not None and store.profiles.list_samples(ana) == []
    assert store.segments.get_cluster(cid)["person_id"] == ana
    assert store.segments.list_segments(mid, jid)[0]["person_id"] == ana


def test_merge_people_transfers_everything_atomically_and_invalidates_cache(store: Store, caplog):
    me = store.upsert_me("Eu")
    keep = store.people.create_person("Ana Silva", role="CFO")
    drop = store.people.create_person("Ana S.", role="Analista")
    mid, jid = _done_meeting(store, "Trimestral")
    cid_drop = _add_voice(store, mid, jid, "SPK_0", _vec(0), status=ClusterStatus.CONFIRMED, person_id=drop)
    cid_llm = _add_voice(store, mid, jid, "SPK_1", _vec(3), status=ClusterStatus.UNNAMED)
    store.segments.set_llm_suggestion(cid_llm, drop, "Ana S.", 0.8, "[]")
    store.captions.insert(CaptionInsert(mid, "R", 0, 1000, "oi", drop, "Ana S.", 0.9))
    store.actions.insert_many([ActionInsert(mid, 0, "enviar", "Ana S.", drop, None, None, None, None)])
    store._x("UPDATE meetings SET expected_people_json = ? WHERE id = ?", (json.dumps([keep, drop, drop]), mid))
    store.profiles.confirm(keep, MODEL, _vec(0, jitter=0.05), mid)
    store.profiles.confirm(drop, MODEL, _vec(0, jitter=0.1), mid, cluster_id=cid_drop)
    assert {r.person_id for r in load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)} == {keep, drop}
    with pytest.raises(ValueError, match="diferentes"):
        profile_ops.merge_people(store, keep, keep)
    with pytest.raises(ValueError, match="removido"):
        profile_ops.merge_people(store, keep, me)
    with caplog.at_level("INFO", logger="listener.pipeline.profile_ops"):
        affected = profile_ops.merge_people(store, keep, drop)
    assert affected == [mid] and store.people.get_person(drop) is None
    assert "Ana" not in caplog.text
    assert store.profiles.profile_for(keep, MODEL)["n_samples"] == 2
    assert store.segments.get_cluster(cid_drop)["person_id"] == keep
    assert store.segments.get_cluster(cid_llm)["llm_person_id"] == keep
    assert store.segments.list_segments(mid, jid)[0]["person_id"] == keep
    assert store.captions.list_for_meeting(mid)[0]["person_id"] == keep
    assert store.actions.list_for_meeting(mid, include_superseded=True)[0]["owner_person_id"] == keep
    assert json.loads(store.get_meeting(mid)["expected_people_json"]) == [keep]
    assert store.people.create_person("Nova") == drop + 1                                     # max_id preservado
    assert {r.person_id for r in load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)} == {keep}
    assert store._q("SELECT COUNT(*) FROM revisions WHERE entity = 'person' AND field = 'merge'")[0][0] == 1


def test_split_profile_suggests_subgroups_moves_clusters_and_refreshes(store: Store):
    ana = store.people.create_person("Ana")
    mid1, jid1 = _done_meeting(store, "R1")
    mid2, jid2 = _done_meeting(store, "R2")
    c1 = _add_voice(store, mid1, jid1, "SPK_0", _vec(0), status=ClusterStatus.CONFIRMED, person_id=ana)
    c2 = _add_voice(store, mid2, jid2, "SPK_0", _vec(7), status=ClusterStatus.CONFIRMED, person_id=ana)
    store.profiles.confirm(ana, MODEL, _vec(0), mid1, cluster_id=c1)
    store.profiles.confirm(ana, MODEL, _vec(0, jitter=0.04), mid1, cluster_id=c1)
    store.profiles.confirm(ana, MODEL, _vec(7), mid2, cluster_id=c2)
    store.profiles.confirm(ana, MODEL, _vec(7, jitter=0.04), mid2, cluster_id=c2)
    groups = profile_ops.suggest_split_groups(store, ana, ref_cos=0.80)
    assert len(groups) == 2 and sorted(len(g) for g in groups) == [2, 2]
    move_ids = [s["id"] for s in store.profiles.list_samples(ana) if s["cluster_id"] == c2]
    dest_id, affected = profile_ops.split_profile(store, ana, move_ids, "Carlos", role="CTO", company="Zeta")
    assert affected == [mid2] and store.people.get_person(dest_id)["name"] == "Carlos"
    assert store.profiles.profile_for(ana, MODEL)["n_samples"] == 2
    assert store.profiles.profile_for(dest_id, MODEL)["n_samples"] == 2
    assert store.segments.get_cluster(c1)["person_id"] == ana and store.segments.get_cluster(c2)["person_id"] == dest_id
    assert store.segments.list_segments(mid2, jid2)[0]["person_id"] == dest_id
    assert {r.person_id for r in load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)} == {ana, dest_id}


def test_delete_person_keep_names_vs_forget_all(store: Store):
    ana = store.people.create_person("Ana")
    bia = store.people.create_person("Bia")
    mid, jid = _done_meeting(store, "Comitê")
    ca = _add_voice(store, mid, jid, "SPK_0", _vec(0), status=ClusterStatus.CONFIRMED, person_id=ana)
    cb = _add_voice(store, mid, jid, "SPK_1", _vec(5), status=ClusterStatus.CONFIRMED, person_id=bia)
    store.profiles.confirm(ana, MODEL, _vec(0), mid, cluster_id=ca)
    store.profiles.confirm(bia, MODEL, _vec(5), mid, cluster_id=cb)
    assert len(load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)) == 2
    assert profile_ops.delete_person(store, ana, keep_names=True) == []
    assert store.people.get_person(ana) is not None and store.profiles.profile_for(ana, MODEL) is None
    assert store.segments.get_cluster(ca)["person_id"] == ana
    assert {r.person_id for r in load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)} == {bia}
    assert profile_ops.delete_person(store, bia, keep_names=False) == [mid]
    assert store.people.get_person(bia) is None and store.segments.get_cluster(cb)["person_id"] is None
    assert load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS) == []


# ---------------------------------------------------------------- EMBED_RANGE
def test_embed_range_job_enrolls_profile_and_rejects_bad_ranges(store: Store):
    ana = store.people.create_person("Ana")
    mid = store.create_meeting("Trecho", "teams", None, None)
    pcm = _tone_pcm(220.0, seconds=3.0, sr=16_000)
    store.insert_chunk(mid, "R", 0, 0, len(pcm), 16_000, 0, encode_flac(pcm, 16_000))
    store.finish_meeting(mid, 3000, MeetingStatus.RECORDED)
    jid = store.jobs.enqueue(mid, JobKind.EMBED_RANGE, {"person_id": ana, "channel": "R", "t0_ms": 500, "t1_ms": 2500})
    job = store.jobs.claim(pid=10, kinds=(JobKind.EMBED_RANGE,))
    assert job is not None and job["id"] == jid
    deps = FakeDeps()
    status = JobRunner(store, deps, job, heartbeat_thread=False).run()
    assert status == JobStatus.DONE and deps.tone_embedder.calls == 1
    assert store.jobs.get(jid)["status"] == JobStatus.DONE
    assert store.get_meeting(mid)["status"] == MeetingStatus.RECORDED                        # não altera status da reunião
    prof = store.profiles.profile_for(ana, deps.tone_embedder.model)
    assert prof is not None and prof["n_samples"] == 1
    assert store.profiles.list_samples(ana)[0]["source"] == EmbeddingSource.ENROLL
    assert {r.person_id for r in load_profile_refs(store, deps.tone_embedder.model, ref_cos=REF_COS, max_refs=MAX_REFS)} == {ana}
    # intervalo curto (< 500 ms) falha como permanente sem gastar tentativa
    bad_jid = store.jobs.enqueue(mid, JobKind.EMBED_RANGE, {"person_id": ana, "channel": "R", "t0_ms": 1000, "t1_ms": 1200})
    bad_job = store.jobs.claim(pid=10, kinds=(JobKind.EMBED_RANGE,))
    assert JobRunner(store, FakeDeps(), bad_job, heartbeat_thread=False).run() == JobStatus.ERROR
    assert store.jobs.get(bad_jid)["attempts"] == 0


# ---------------------------------------------------------------- unknown_voices (U-007)
def test_unknown_voices_groups_similar_clusters_and_assigns_batch(store: Store):
    m1, j1 = _done_meeting(store, "Alinhamento 1")
    m2, j2 = _done_meeting(store, "Alinhamento 2")
    # voz A aparece em m1 e m2 (vetores próximos); voz B só em m1 (vetor distante)
    ca1 = _add_voice(store, m1, j1, "SPK_0", _vec(0), status=ClusterStatus.UNNAMED, speech_ms=15_000)
    ca2 = _add_voice(store, m2, j2, "SPK_0", _vec(0, jitter=0.05), status=ClusterStatus.AMBIGUOUS, speech_ms=10_000)
    cb1 = _add_voice(store, m1, j1, "SPK_1", _vec(9), status=ClusterStatus.UNNAMED, speech_ms=5_000)
    # excluídos: ignorado, canal L/ME e cluster de job antigo
    _add_voice(store, m1, j1, "SPK_2", _vec(4), status=ClusterStatus.IGNORED, speech_ms=20_000)
    _add_voice(store, m1, j1, "ME", _vec(6), status=ClusterStatus.UNNAMED, speech_ms=20_000, channel="L")
    _add_voice(store, m1, j1 - 1, "SPK_OLD", _vec(8), status=ClusterStatus.UNNAMED, speech_ms=20_000)
    groups = unknown_voices.list_unknown_groups(store, ref_cos=0.80)
    assert len(groups) == 2
    assert groups[0].meeting_ids == (m1, m2) and set(groups[0].cluster_ids) == {ca1, ca2}
    assert groups[0].representative_cluster_id == ca1 and groups[0].total_speech_ms == 25_000
    assert groups[1].cluster_ids == (cb1,)
    diego = store.people.create_person("Diego", role="Tech Lead")
    affected = unknown_voices.assign_unknown_group(store, list(groups[0].cluster_ids), diego)
    assert affected == [m1, m2]
    assert store.segments.get_cluster(ca1)["person_id"] == diego and store.segments.get_cluster(ca2)["person_id"] == diego
    assert store.profiles.profile_for(diego, MODEL)["n_samples"] == 2
    remaining = unknown_voices.list_unknown_groups(store, ref_cos=0.80)
    assert len(remaining) == 1 and remaining[0].cluster_ids == (cb1,)


# ---------------------------------------------------------------- UI: ProfilesPage
def test_profiles_page_me_card_search_and_dialogs(qtbot, store: Store):
    from listener.ui.person import PersonData
    from listener.ui.profiles_actions import DeletePersonDialog, EnrollRangeDialog, SplitProfileDialog
    from listener.ui.profiles_page import ProfilesPage

    me = store.upsert_me("Joana", role="Diretora", company="Acme")
    ana = store.people.create_person("Ana", role="CFO", company="Beta")
    bia = store.people.create_person("Bia", role="Designer", company="Gamma")
    mid, jid = _done_meeting(store, "Planejamento")
    ca = _add_voice(store, mid, jid, "SPK_0", _vec(0), status=ClusterStatus.CONFIRMED, person_id=ana)
    store.profiles.confirm(ana, MODEL, _vec(0), mid, cluster_id=ca)
    store.profiles.confirm(ana, MODEL, _vec(5), mid)
    page = ProfilesPage(store, player=None)
    qtbot.addWidget(page)
    assert page.me_name.text() == "Joana" and "Diretora" in page.me_meta.text()
    assert page.selected_person_id() == me and not page.btn_delete.isEnabled()
    page.save_me(PersonData("Joana Alves", "VP", "Acme", "joana@acme.com"))
    assert page.me_name.text() == "Joana Alves" and "VP" in page.me_meta.text()
    page.search_edit.setText("designer")
    assert page.people_tree.topLevelItemCount() == 1 and page.selected_person_id() == bia
    assert page.detail_badge.text() == "Sem perfil de voz" and page.btn_delete.isEnabled()
    del_dlg = DeletePersonDialog("Bia", page)
    qtbot.addWidget(del_dlg)
    assert del_dlg.keep_names() is True
    del_dlg.radio_all.setChecked(True)
    assert del_dlg.keep_names() is False
    samples_ana = store.profiles.list_samples(ana)
    suggested = profile_ops.suggest_split_groups(store, ana, ref_cos=0.80)
    split_dlg = SplitProfileDialog("Ana", samples_ana, suggested, [], {mid: "Planejamento"}, page)
    qtbot.addWidget(split_dlg)
    split_dlg.group_combo.setCurrentIndex(1)
    assert len(split_dlg.selected_sample_ids()) == 1
    enroll_dlg = EnrollRangeDialog(store, ana, "Ana", None, page)
    qtbot.addWidget(enroll_dlg)
    assert enroll_dlg.params()["meeting_id"] == mid and enroll_dlg.params()["t1_ms"] == 5000
    page.shutdown()


def test_profiles_page_merge_split_delete_playback_and_unknown_tab(qtbot, store: Store):
    from listener.ui.profiles_page import ProfilesPage

    class FakePlayer:
        def __init__(self) -> None:
            self.played: list[tuple[int, int, int | None, str | None]] = []

        def play_from(self, mid: int, t0: int, *, end_ms: int | None = None, channel: str | None = None, title: str = "") -> bool:
            self.played.append((mid, t0, end_ms, channel))
            return True

    store.upsert_me("Joana")
    ana = store.people.create_person("Ana", role="CFO")
    bia = store.people.create_person("Bia")
    mid, jid = _done_meeting(store, "Diretoria")
    ca = _add_voice(store, mid, jid, "SPK_0", _vec(0), status=ClusterStatus.CONFIRMED, person_id=ana)
    cu = _add_voice(store, mid, jid, "SPK_1", _vec(8), status=ClusterStatus.UNNAMED, speech_ms=9_000)
    store.profiles.confirm(ana, MODEL, _vec(0), mid, cluster_id=ca)
    store.profiles.confirm(ana, MODEL, _vec(5), mid)
    edited: list[list[int]] = []
    player = FakePlayer()
    page = ProfilesPage(store, player=player, on_edited=edited.append)  # type: ignore[arg-type]
    qtbot.addWidget(page)
    assert page.tabs.tabText(1) == "Vozes desconhecidas (1)"
    page.refresh(keep_person_id=ana)
    assert page.play_selected_sample() and player.played[-1][0] == mid
    assert page.unknown_view.play_selected() and player.played[-1][0] == mid
    samples_ana = store.profiles.list_samples(ana)
    new_id = page.split_selected(ana, [samples_ana[0]["id"]], "Carla")
    assert new_id is not None and store.people.get_person(new_id)["name"] == "Carla"
    assert page.merge_selected(ana, new_id) and store.people.get_person(new_id) is None
    assert page.delete_selected(ana, keep_names=True) and store.people.get_person(ana) is not None
    assert store.profiles.list_samples(ana) == []
    assert page.delete_selected(bia, keep_names=False) and store.people.get_person(bia) is None
    assert page.unknown_view.assign_selected(ana)
    assert store.segments.get_cluster(cu)["person_id"] == ana and page.tabs.tabText(1) == "Vozes desconhecidas (0)"
    assert edited
    page.shutdown()
