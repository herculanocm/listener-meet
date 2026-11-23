"""F6.2 Onda 2 (D-124): integração ponta a ponta de co-participação, memo/exemplos/descartes e 2ª opinião por áudio."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.llm.evidence import AUDIO_CONFIDENCE_FACTOR
from listener.llm.fake import FakeProvider
from listener.llm.types import LlmTask, Request
from listener.model import ActionStatus, ClusterStatus, JobStatus, SummaryKind
from listener.pipeline import llm_steps
from listener.pipeline.llm_steps import LlmJobRunner
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.summaries import SummaryInsert

KEY = "AIzaSy-chave-onda2-ABCDEFGH12345678"


def _seed_cluster_meeting(store: Store, title: str, person_ids: list[int]) -> int:
    mid = store.create_meeting(title, "teams", None, None)
    store.finish_meeting(mid, 60_000)
    jid = store.jobs.enqueue(mid)
    store.jobs.finish(jid, JobStatus.DONE)
    clusters = [
        ClusterInsert(mid, jid, "R", f"SPK_{i}", 5_000, None, None, ClusterStatus.CONFIRMED, pid)
        for i, pid in enumerate(person_ids)
    ]
    cids = store.segments.insert_clusters(clusters)
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "R", i * 5_000, (i + 1) * 5_000, f"fala {i}", "pyannote", "final",
                      f"SPK_{i}", cids[f"SPK_{i}"], pid)
        for i, pid in enumerate(person_ids)
    ])
    return mid


def test_build_context_ranks_by_cooccurrence_and_respects_minutes_learn(store: Store) -> None:
    me_id = store.upsert_me("Eu")
    ana = store.people.create_person("Ana", role="CFO")
    bruno = store.people.create_person("Bruno")
    zeca = store.people.create_person("Zeca")

    # Passado: Ana e Zeca falaram juntos em 2 reuniões; Bruno falou só com "Eu" em 5 reuniões (não pode poluir!)
    _seed_cluster_meeting(store, "P1", [me_id, ana, zeca])
    _seed_cluster_meeting(store, "P2", [ana, zeca])
    for idx in range(5):
        _seed_cluster_meeting(store, f"OnlyMe-{idx}", [me_id, bruno])

    # Reunião atual com Ana confirmada e um falante pendente
    cur = store.create_meeting("Atual", "teams", None, None)
    store.finish_meeting(cur, 60_000)
    jid = store.jobs.enqueue(cur)
    store.jobs.finish(jid, JobStatus.DONE)
    cids = store.segments.insert_clusters([
        ClusterInsert(cur, jid, "R", "SPK_0", 5_000, None, None, ClusterStatus.CONFIRMED, ana),
        ClusterInsert(cur, jid, "R", "SPK_1", 5_000, None, None, ClusterStatus.UNNAMED),
    ])
    store.segments.insert_segments([
        SegmentInsert(cur, jid, "R", 0, 3_000, "oi", "pyannote", "final", "SPK_0", cids["SPK_0"], ana),
        SegmentInsert(cur, jid, "R", 3_500, 6_000, "vamos alinhar", "pyannote", "final", "SPK_1", cids["SPK_1"], None),
    ])

    # Sinais de aprendizado no histórico
    old_mid = _seed_cluster_meeting(store, "Comitê FIDC Q4", [ana])
    store.meetings.set_title_llm(old_mid, "Reunião semanal")
    sid = store.summaries.insert(SummaryInsert(old_mid, SummaryKind.MINUTES, "{}", "# Ata longa", "gemini", "m",
                                               "minutes/2.2", None, None, "pt-BR"))
    aid = store.actions.insert_many([ActionInsert(old_mid, sid, "Mandar ata padrão", None, None, None, 1000, None, None)])[0]
    store.actions.set_status(aid, ActionStatus.DISCARDED)
    store.set_setting("minutes.memo", "Atas diretas em tópicos.")

    ctx_on = llm_steps.build_context(store, cur, jid)
    cand_ids = [p.id for p in ctx_on.candidates]
    assert cand_ids[0] == ana                                        # âncora primeiro
    assert cand_ids.index(zeca) < cand_ids.index(bruno)              # Zeca co-ocorreu com Ana; is_me não expande Bruno
    assert ctx_on.minutes_memo == "Atas diretas em tópicos."
    assert ctx_on.discarded_actions == ("Mandar ata padrão",)
    assert ctx_on.title_examples == (("Reunião semanal", "Comitê FIDC Q4"),)

    store.set_setting("minutes.learn", False)
    ctx_off = llm_steps.build_context(store, cur, jid)
    assert ctx_off.minutes_memo is None and ctx_off.discarded_actions == () and ctx_off.title_examples == ()


def test_minutes_and_title_tasks_send_memo_examples_and_update_memo_when_due(store: Store) -> None:
    store.upsert_me("Eu")
    ana = store.people.create_person("Ana")
    old = _seed_cluster_meeting(store, "Comitê FIDC", [ana])
    store.meetings.set_title_llm(old, "Reunião de segunda")
    sid = store.summaries.insert(SummaryInsert(old, SummaryKind.MINUTES, "{}", "Ata longa antiga", "gemini", "m",
                                               "minutes/2.2", None, None, "pt-BR"))
    store.summaries.set_text_edited(sid, "Ata concisa em tópicos.")
    aid = store.actions.insert_many([ActionInsert(old, sid, "Agendar café semanal", None, None, None, 1000, None, None)])[0]
    store.actions.set_status(aid, ActionStatus.DISCARDED)
    store.set_setting("minutes.memo", "Focar em decisões objetivas.")

    cur = _seed_cluster_meeting(store, "Nova", [ana])
    store.providers.update_provider("gemini", api_key=KEY, fast_model="fake-fast", strong_model="fake-strong")
    job_id = llm_steps.enqueue_llm_job(store, cur, ["minutes", "title"], requested=True)
    assert job_id is not None
    job = store.jobs.claim(pid=2, config_json=llm_steps.llm_config_snapshot(store), kinds=("llm",))
    assert job is not None
    fake = FakeProvider()
    assert LlmJobRunner(store, job, provider=fake, heartbeat_thread=False).run() == JobStatus.DONE

    min_req = fake.calls(LlmTask.MINUTES)[0]
    title_req = fake.calls(LlmTask.TITLE)[0]
    assert "Focar em decisões objetivas." in min_req.messages[1].text
    assert "Agendar café semanal" in min_req.messages[1].text
    assert "Focar em decisões objetivas." in title_req.messages[1].text
    assert "Reunião de segunda -> Comitê FIDC" in title_req.messages[1].text

    # Tinha só 2 edições (< 3): ainda não rodou minutes_memo
    assert fake.calls(LlmTask.MINUTES_MEMO) == []

    # 3ª edição (título editado) -> próximo job MINUTES dispara _maybe_update_minutes_memo
    store.meetings.update_title(cur, "Fechamento Q4")
    job_id2 = llm_steps.enqueue_llm_job(store, cur, ["minutes"], requested=True)
    assert job_id2 is not None
    job2 = store.jobs.claim(pid=2, config_json=llm_steps.llm_config_snapshot(store), kinds=("llm",))
    assert job2 is not None
    assert LlmJobRunner(store, job2, provider=fake, heartbeat_thread=False).run() == JobStatus.DONE
    assert len(fake.calls(LlmTask.MINUTES_MEMO)) == 1
    assert store.get_setting("minutes.memo") == "Atas objetivas e diretas, sem ações genéricas."
    assert store.get_setting("minutes.memo_edits") == "3"


def _seed_audio_meeting(store: Store) -> tuple[int, int, dict[str, int]]:
    store.upsert_me("Eu")
    auto_person = store.people.create_person("Carlos Auto")
    pend_person = store.people.create_person("Marina Pendente")
    mid = store.create_meeting("Segunda Opinião", "teams", None, None)
    store.finish_meeting(mid, 10_000)
    sr = 16_000
    samples = (0.12 * np.sin(np.linspace(0, 2 * np.pi * 220 * 10, sr * 10))).astype(np.float32)
    store.audio.insert_chunk(mid, "R", 0, 0, sr * 10, sr, 0, encode_flac(samples, sr))
    jid = store.jobs.enqueue(mid)
    store.jobs.finish(jid, JobStatus.DONE)
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPK_0", 4_000, None, None, ClusterStatus.AUTO, auto_person),
        ClusterInsert(mid, jid, "R", "SPK_1", 5_000, None, None, ClusterStatus.UNNAMED),
    ])
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "R", 0, 3_500, "bom dia time", "pyannote", "final", "SPK_0", cids["SPK_0"], auto_person),
        SegmentInsert(mid, jid, "R", 4_000, 8_000, "tudo certo por aqui", "pyannote", "final", "SPK_1", cids["SPK_1"], None),
    ])
    return mid, jid, {"auto": auto_person, "pend": pend_person, **cids}


def test_identify_audio_second_opinion_gemini_and_claude_cp2_fallback(store: Store) -> None:
    mid, jid, ids = _seed_audio_meeting(store)
    store.set_setting("llm.audio_second_opinion", True)
    store.providers.update_provider("gemini", api_key=KEY, fast_model="gemini-2.5-flash", strong_model="gemini-3.1-pro-preview")

    def _by_voice(_req: Request) -> dict[str, Any]:
        return {"speakers": [{"cluster": "SPK_1", "person_id": ids["pend"], "new_name": None,
                              "confidence": 0.8, "evidence": []}]}

    job_id = llm_steps.enqueue_llm_job(store, mid, ["identify"], jid)
    assert job_id is not None
    job = store.jobs.claim(pid=2, config_json=llm_steps.llm_config_snapshot(store), kinds=("llm",))
    assert job is not None
    gemini_fake = FakeProvider(scripts={LlmTask.IDENTIFY: _by_voice})
    assert LlmJobRunner(store, job, provider=gemini_fake, heartbeat_thread=False).run() == JobStatus.DONE

    ident_reqs = gemini_fake.calls(LlmTask.IDENTIFY)
    assert len(ident_reqs) == 1
    assert [a.label for a in ident_reqs[0].messages[1].audio] == ["voz SPK_1"]      # CP11: SPK_0 AUTO fora!
    assert ident_reqs[0].messages[1].audio[0].mime == "audio/flac"

    spk1 = store.segments.get_cluster(ids["SPK_1"])
    spk0 = store.segments.get_cluster(ids["SPK_0"])
    assert spk1 is not None and spk1["llm_person_id"] == ids["pend"]
    assert spk1["llm_confidence"] == pytest.approx(round(0.8 * AUDIO_CONFIDENCE_FACTOR, 3))
    assert spk1["status"] == str(ClusterStatus.UNNAMED)                             # CP11: jamais altera status
    assert spk0 is not None and spk0["status"] == str(ClusterStatus.AUTO) and spk0["person_id"] == ids["auto"]

    # Claude (sem AUDIO_IN): fallback silencioso para texto-apenas (CP2) sem erro
    store.providers.update_provider("anthropic", api_key="sk-ant-teste", fast_model="claude-haiku-5-5",
                                    strong_model="claude-opus-5-5")
    store.providers.set_active("anthropic", llm=True)
    job_id2 = llm_steps.enqueue_llm_job(store, mid, ["identify"], jid)
    assert job_id2 is not None
    job2 = store.jobs.claim(pid=2, config_json=llm_steps.llm_config_snapshot(store), kinds=("llm",))
    assert job2 is not None
    claude_fake = FakeProvider()
    assert LlmJobRunner(store, job2, provider=claude_fake, heartbeat_thread=False).run() == JobStatus.DONE
    assert claude_fake.calls(LlmTask.IDENTIFY)[0].messages[1].audio == ()
