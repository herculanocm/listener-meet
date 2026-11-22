"""F5.28 Lote 1A: `text_llm` no contexto (`raw_lines` só no revise), `prompt_cache_key` da OpenAI sobre `rest[0].text`,
validação `check_identify` antes de `_merge_identify`, ata hierárquica com sobreposição de 6 falas, marcadores filtrados
por bloco e `TaskGroup` em mapas (com F5.18 R-01), corte de `count_tokens()`, sessão async/provedor única em `rag/agent.py`
e `LLMAudioTranscriber`, e custos `rag_sql`/`rag_answer` em `rag/report.py`."""
from __future__ import annotations

import asyncio
import gc
import hashlib
import itertools
import json
import threading
from typing import Any

import numpy as np
import pytest

from listener.llm import chat_task
from listener.llm.base import RequestTooLargeError
from listener.llm.fake import FakeProvider
from listener.llm.prompts.common import Line, Marker, MeetingCtx
from listener.llm.registry import RetryingProvider
from listener.llm.types import AudioPart, Completion, LlmTask, Message, ProviderKind, Request, Role, Usage
from listener.model import ClusterStatus, JobKind, JobStatus, JobStep, LlmCallStatus
from listener.pipeline import llm_audio, llm_hierarchical, llm_steps
from listener.pipeline.llm_steps import LlmJobRunner
from listener.pipeline.types import AudioWindow
from listener.rag import agent, report, search, semantic
from listener.store import Store
from listener.store.llm_calls import LlmCallInsert
from listener.store.segments import ClusterInsert, SegmentInsert
from tests.test_llm_steps import _pipeline, _provider_ready, _record, _run_llm
from tests.test_rag_agent import ANA, Script, consult
from tests.test_rag_chat import QUESTION, _two_meetings

pytestmark = pytest.mark.usefixtures("no_summary_gate")


@pytest.fixture
def platform(tmp_path, clock):
    from tests.fake_platform import FakePlatform

    return FakePlatform(tmp_path, clock=clock, r_format=(16000, 1), system_format=(16000, 1))


def _seed_long_meeting(store: Store, n_segs: int = 24) -> tuple[int, int, list[int]]:
    """Cria uma reunião processada com `n_segs` falas (60 s entre si), 2 clusters pendentes e 3 marcadores."""
    store.upsert_me("Eu")
    mid = store.create_meeting("Reunião longa", "meeting", None, "Ana, Bia")
    store.finish_meeting(mid, n_segs * 60_000)
    jid = store.jobs.enqueue(mid, JobKind.MEETING)
    store.jobs.claim(pid=1, kinds=("meeting",))
    store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPK_0", 60_000, None, None, ClusterStatus.UNNAMED),
        ClusterInsert(mid, jid, "R", "SPK_1", 60_000, None, None, ClusterStatus.UNNAMED),
    ])
    c_ids = {str(c["cluster"]): int(c["id"]) for c in store.segments.list_clusters(mid, jid)}
    rows: list[SegmentInsert] = []
    for i in range(n_segs):
        t0 = i * 60_000
        label = "SPK_0" if i % 2 == 0 else "SPK_1"
        txt = f"fala numero {i} sobre o projeto alfa e metas do trimestre com detalhes " * 3
        rows.append(SegmentInsert(mid, jid, "R", t0, t0 + 10_000, txt.strip(), "whisper", "final",
                                  cluster=label, cluster_id=c_ids[label]))
    store.segments.insert_segments(rows)
    store.jobs.finish(jid, JobStatus.DONE)
    seg_ids = [int(s["id"]) for s in store.segments.list_segments(mid, jid)]
    store.add_marker(mid, 10_000, "marca inicio")
    store.add_marker(mid, (n_segs // 2) * 60_000, "marca meio")
    store.add_marker(mid, (n_segs - 1) * 60_000, "marca fim")
    _provider_ready(store)
    return mid, jid, seg_ids


# ---------------------------------------------------------------- 1. text_llm no contexto e raw_lines só no revise
def test_build_context_uses_text_llm_while_revise_reads_raw_lines(platform, store, monkeypatch):
    store.upsert_me("Eu", role="Gerente")
    mid = _record(platform, store)
    _provider_ready(store)
    parent = _pipeline(store, mid)
    segs = store.segments.list_segments(mid, parent)
    first_id, second_id = int(segs[0]["id"]), int(segs[1]["id"])
    raw_first = str(segs[0]["text"])
    revised_first = "Bom dia, Ana! Orçamento de 2027 revisado."
    store.segments.set_text_llm(mid, parent, [(first_id, revised_first)])
    ctx = llm_steps.build_context(store, mid, parent)
    assert ctx.lines[0].text == revised_first and ctx.lines[1].text == str(segs[1]["text"])
    assert ctx.identify_lines[0].text == revised_first and ctx.by_id[first_id][0] == revised_first
    assert ctx.raw_lines[0].text == raw_first and ctx.raw_lines[1].text == str(segs[1]["text"])
    # ata, resumo, título e chat leem text_llm; revise lê raw_lines e só mexe no que falta
    store.jobs.request_cancel(next(j["id"] for j in store.jobs.for_meeting(mid) if j["kind"] == "llm"))
    assert llm_steps.enqueue_llm_job(store, mid, ["revise", "minutes", "title"], requested=True)
    fake = FakeProvider()
    _, status, _ = _run_llm(store, fake)
    assert status == JobStatus.DONE
    revise_prompt = fake.calls(LlmTask.REVISE)[0].messages[-1].text
    assert raw_first in revise_prompt and revised_first not in revise_prompt and f"#{second_id}" in revise_prompt
    minutes_prompt = fake.calls(LlmTask.MINUTES)[0].messages[-1].text
    assert revised_first in minutes_prompt and raw_first not in minutes_prompt
    monkeypatch.setenv("LISTENER_LLM", "fake")
    ans = chat_task.run_chat(store, mid, "O que foi revisado?")
    assert ans.error is None and ans.call_id is not None
    req_payload, _ = store.llm_calls.payloads(ans.call_id)
    assert revised_first in req_payload[1]["text"] and raw_first not in req_payload[1]["text"]


# ---------------------------------------------------------------- 2. prompt_cache_key na OpenAI
def test_openai_prompt_cache_key_hashes_first_non_system_message():
    from listener.llm.openai import OpenAIProvider
    from tests.test_llm_adapters import OpenAIStub

    p = OpenAIProvider("k", client=OpenAIStub())
    sys_msg = Message(Role.SYSTEM, "Sistema fixo igual em toda reunião.")
    req_a = Request(LlmTask.CHAT, "gpt-4.1-mini", (sys_msg, Message(Role.USER, "Transcrição reunião A")), None, cache_prefix=True)
    req_a2 = Request(LlmTask.CHAT, "gpt-4.1-mini", (sys_msg, Message(Role.USER, "Transcrição reunião A"),
                                                    Message(Role.ASSISTANT, "ok"), Message(Role.USER, "outra")), None, cache_prefix=True)
    req_b = Request(LlmTask.CHAT, "gpt-4.1-mini", (sys_msg, Message(Role.USER, "Transcrição reunião B")), None, cache_prefix=True)
    kw_a, kw_a2, kw_b = p._kwargs(req_a), p._kwargs(req_a2), p._kwargs(req_b)
    expected_a = "listener-" + hashlib.sha256(b"Transcri\xc3\xa7\xc3\xa3o reuni\xc3\xa3o A").hexdigest()[:16]
    assert kw_a["prompt_cache_key"] == expected_a == kw_a2["prompt_cache_key"]
    assert kw_b["prompt_cache_key"] != expected_a
    # fallback para `system` quando `rest` está vazia ou sem texto
    only_sys = Request(LlmTask.CHAT, "gpt-4.1-mini", (sys_msg,), None, cache_prefix=True)
    audio_only = Request(LlmTask.CHAT, "gpt-4.1-mini", (sys_msg, Message(Role.USER, "", (AudioPart(b"1", "audio/wav", "a"),))),
                         None, cache_prefix=True)
    expected_sys = "listener-" + hashlib.sha256(sys_msg.text.encode("utf-8")).hexdigest()[:16]
    assert p._kwargs(only_sys)["prompt_cache_key"] == expected_sys == p._kwargs(audio_only)["prompt_cache_key"]
    no_cache = Request(LlmTask.CHAT, "gpt-4.1-mini", (sys_msg, Message(Role.USER, "x")), None, cache_prefix=False)
    assert "prompt_cache_key" not in p._kwargs(no_cache)


# ---------------------------------------------------------------- 3. check_identify antes de _merge_identify
def test_identify_validates_evidence_before_merging_blocks(store):
    by_id = {1: ("bom dia pessoal vamos começar", 0), 2: ("valeu Bia por puxar o plano", 5000)}
    best: dict[str, dict[str, Any]] = {}
    bad_block = Completion("", {"speakers": [{"cluster": "SPK_0", "person_id": None, "new_name": "Ana", "confidence": 0.95,
                                              "evidence": [{"segment_id": 1, "quote": "alucinação total"}]}]}, Usage(), "m", 1)
    good_block = Completion("", {"speakers": [{"cluster": "SPK_0", "person_id": None, "new_name": "Bia", "confidence": 0.75,
                                               "evidence": [{"segment_id": 2, "quote": "valeu Bia"}]}]}, Usage(), "m", 1)
    LlmJobRunner._merge_identify(best, bad_block, by_id)
    LlmJobRunner._merge_identify(best, good_block, by_id)
    assert best["SPK_0"]["new_name"] == "Bia" and best["SPK_0"]["confidence"] == 0.75
    # ponta a ponta em blocos: citação alucinada com confiança 0.95 perde para citação válida 0.75, e penalidade não dobra
    mid, parent, seg_ids = _seed_long_meeting(store, n_segs=18)
    store.providers.update_provider("gemini", models_json=[{"id": "fake-strong", "input_limit": 500}])
    assert llm_steps.enqueue_llm_job(store, mid, ["identify"])
    seen_calls = {"n": 0}

    def script_identify(req: Request) -> dict[str, Any]:
        seen_calls["n"] += 1
        if seen_calls["n"] == 1:
            return {"speakers": [
                {"cluster": "SPK_0", "person_id": None, "new_name": "Ana", "confidence": 0.95,
                 "evidence": [{"segment_id": seg_ids[0], "quote": "texto inventado"}]},
                {"cluster": "SPK_1", "person_id": None, "new_name": "Carla", "confidence": 0.8,
                 "evidence": [{"segment_id": seg_ids[1], "quote": "também inventado"}]},
            ]}
        return {"speakers": [
            {"cluster": "SPK_0", "person_id": None, "new_name": "Bia", "confidence": 0.75,
             "evidence": [{"segment_id": seg_ids[0], "quote": "fala numero 0"}]},
        ]}

    fake = FakeProvider(scripts={LlmTask.IDENTIFY: script_identify})
    _, status, _ = _run_llm(store, fake)
    assert status == JobStatus.DONE and seen_calls["n"] >= 2
    by_label = {c["cluster"]: c for c in store.segments.list_clusters(mid, parent)}
    assert by_label["SPK_0"]["llm_name"] == "Bia" and by_label["SPK_0"]["llm_confidence"] == pytest.approx(0.75)
    assert by_label["SPK_1"]["llm_name"] == "Carla" and by_label["SPK_1"]["llm_confidence"] == pytest.approx(0.4)


# ---------------------------------------------------------------- 4. Hierárquico: sobreposição, marcadores, TaskGroup e R-01
def test_hierarchical_minutes_overlap_markers_parallel_and_resume(store):
    lines = tuple(Line(i, i * 10_000, "A" if i % 2 else "B", "palavra " * 12, "SPK_0") for i in range(30))
    blocks = llm_hierarchical.split_blocks(lines, 300, overlap=llm_hierarchical.MINUTES_OVERLAP)
    assert len(blocks) >= 3
    for prev, cur in itertools.pairwise(blocks):
        assert prev[-6:] == cur[:6]
    mctx = MeetingCtx("T", "2026-11-22", None, (), (Marker(1, 5_000, "perto inicio"), Marker(2, 120_000, "meio"),
                                                    Marker(3, 500_000, "longe")), "pt-BR")
    filtered = llm_hierarchical.block_meeting_ctx(mctx, (Line(1, 100_000, "A", "oi"), Line(2, 130_000, "B", "fim")),
                                                  end_by_id={1: 105_000, 2: 140_000})
    assert [m.id for m in filtered.markers] == [2]
    # ponta a ponta: blocos em paralelo, marcadores filtrados por bloco, sobreposição de 6 falas e retomada por artefato
    mid, _parent, seg_ids = _seed_long_meeting(store, n_segs=26)
    store.providers.update_provider("gemini", models_json=[{"id": "fake-strong", "input_limit": 15_000}])
    store.set_setting("llm.max_parallel", 3)
    assert llm_steps.enqueue_llm_job(store, mid, ["minutes"], requested=True)
    fake = FakeProvider(delay_s=0.03)
    _, status, _ = _run_llm(store, fake)
    assert status == JobStatus.DONE and fake.peak_parallel >= 2
    map_reqs = [r for r in fake.calls(LlmTask.MINUTES) if "Este é o bloco " in r.messages[-1].text]
    reduce_req = next(r for r in fake.calls(LlmTask.MINUTES) if "Notas do bloco 1" in r.messages[-1].text)
    assert len(map_reqs) >= 2
    assert "marca inicio" in map_reqs[0].messages[-1].text and "marca fim" not in map_reqs[0].messages[-1].text
    assert "marca fim" in map_reqs[-1].messages[-1].text and "marca inicio" not in map_reqs[-1].messages[-1].text
    assert all(m in reduce_req.messages[-1].text for m in ("marca inicio", "marca meio", "marca fim"))
    # sobreposição de 6 falas entre bloco 1 e bloco 2 no texto enviado
    first_ids = [ln.segment_id for ln in llm_steps.prompts.common.parse_lines(map_reqs[0].messages[-1].text)]
    second_ids = [ln.segment_id for ln in llm_steps.prompts.common.parse_lines(map_reqs[1].messages[-1].text)]
    assert first_ids[-6:] == second_ids[:6] and len(seg_ids) == 26
    # retomada por artefato (bloco 1 já salvo não chama a rede de novo)
    jid2 = llm_steps.enqueue_llm_job(store, mid, ["minutes"], requested=True)
    assert jid2 is not None
    saved = json.dumps({"context": "BLOCO-1-SALVO", "decisions": [], "actions": [], "highlights": [], "open_points": [],
                        "next_steps": []}).encode("utf-8")
    store.jobs.put_artifact(jid2, JobStep.MINUTES, 1, saved)
    fake2 = FakeProvider()
    _, status2, _ = _run_llm(store, fake2)
    assert status2 == JobStatus.DONE
    map2 = [r for r in fake2.calls(LlmTask.MINUTES) if "Este é o bloco " in r.messages[-1].text]
    red2 = next(r for r in fake2.calls(LlmTask.MINUTES) if "Notas do bloco 1" in r.messages[-1].text)
    assert len(map2) == len(map_reqs) - 1 and "BLOCO-1-SALVO" in red2.messages[-1].text


def test_identify_parallel_fallback_and_cancel_invariant_r01(store):
    mid, _parent, _seg_ids = _seed_long_meeting(store, n_segs=26)
    store.providers.update_provider("gemini", models_json=[{"id": "fake-strong", "input_limit": 500}])
    store.set_setting("llm.max_parallel", 3)
    assert llm_steps.enqueue_llm_job(store, mid, ["identify"])
    fake = FakeProvider(delay_s=0.03)
    _, status, _ = _run_llm(store, fake)
    assert status == JobStatus.DONE and len(fake.calls(LlmTask.IDENTIFY)) >= 2 and fake.peak_parallel >= 2
    # fallback RequestTooLargeError no bloco único de identify
    store.providers.update_provider("gemini", models_json=[])
    assert llm_steps.enqueue_llm_job(store, mid, ["identify"])
    fb = FakeProvider(delay_s=0.02)
    fb.fail_next(RequestTooLargeError("request too large"), LlmTask.IDENTIFY)
    _, status_fb, _ = _run_llm(store, fb)
    assert status_fb == JobStatus.DONE and len(fb.calls(LlmTask.IDENTIFY)) >= 3 and fb.peak_parallel >= 2

    # F5.18 R-01: cancelamento durante bloco 1 do mapa de `minutes` fecha como CANCELLED sem ExceptionGroup
    class CancelFirstBlockFake(FakeProvider):
        def __init__(self, db: Store, job_id: int):
            super().__init__(delay_s=0.01)
            self.db, self.jid, self.seen = db, job_id, 0

        async def complete(self, req: Request) -> Completion:
            self.seen += 1
            if self.seen == 1:
                self.db.jobs.request_cancel(self.jid)
            return await super().complete(req)

    store.providers.update_provider("gemini", models_json=[{"id": "fake-strong", "input_limit": 15_000}])
    store.set_setting("llm.max_parallel", 1)
    jid_cancel = llm_steps.enqueue_llm_job(store, mid, ["minutes"], requested=True)
    assert jid_cancel is not None
    cf = CancelFirstBlockFake(store, jid_cancel)
    _, status_c, _ = _run_llm(store, cf)
    assert status_c == JobStatus.CANCELLED and cf.seen == 1
    assert str(store.jobs.get(jid_cancel)["status"]) == str(JobStatus.CANCELLED)


# ---------------------------------------------------------------- 5. Corte de count_tokens() desnecessário
def test_plan_costs_skips_count_tokens_until_near_alert(platform, store):
    class CountingFake(FakeProvider):
        def __init__(self) -> None:
            super().__init__()
            self.counted = 0

        async def count_tokens(self, req: Request) -> int | None:
            self.counted += 1
            return await super().count_tokens(req)

    store.upsert_me("Eu")
    mid = _record(platform, store)
    _provider_ready(store)
    store.set_setting("llm.cost_alert_usd", 10.0)
    _pipeline(store, mid)
    fake_far = CountingFake()
    _, status1, _ = _run_llm(store, fake_far)
    assert status1 == JobStatus.DONE and fake_far.counted == 0
    # perto do alerta (spent + total * 2.0 > cost_alert_usd): chama count_tokens()
    store.set_setting("llm.cost_alert_usd", 0.001)
    assert llm_steps.enqueue_llm_job(store, mid, ["identify", "revise"], auto=True)
    fake_near = CountingFake()
    _, status2, _ = _run_llm(store, fake_near)
    assert status2 == JobStatus.DONE and fake_near.counted == 1
    # gasto prévio na reunião (`spent`) também ativa a contagem exata
    store.set_setting("llm.cost_alert_usd", 1.0)
    store.llm_calls.insert(LlmCallInsert(mid, None, "partial", "gemini", "fake-fast", None, None, 10, 10, 0, 0, 1.1, 10, LlmCallStatus.OK))
    assert llm_steps.enqueue_llm_job(store, mid, ["identify"], auto=True)
    fake_spent = CountingFake()
    _, status3, _ = _run_llm(store, fake_spent)
    assert status3 == JobStatus.DONE and fake_spent.counted == 1
    # pedido manual: nunca chama count_tokens(), mesmo com alerta mínimo
    store.set_setting("llm.cost_alert_usd", 0.000001)
    assert llm_steps.enqueue_llm_job(store, mid, ["title"], auto=False)
    fake_manual = CountingFake()
    _, status4, _ = _run_llm(store, fake_manual)
    assert status4 == JobStatus.DONE and fake_manual.counted == 0


# ---------------------------------------------------------------- 6. Reuso de sessão async e LLMProvider
def test_rag_agent_reuses_single_provider_and_event_loop(store, monkeypatch):
    search.clear_caches()
    semantic.CACHE.clear()
    monkeypatch.setenv("LISTENER_LLM", "fake")
    _two_meetings(store)
    built: list[int] = []
    loops: list[int] = []
    closed_during: list[bool] = []
    script = Script([consult(ANA, searches=(("auditoria", []),)), consult(("SELECT count(*) FROM reunioes", (), "n"))], "Feito.")
    fake = FakeProvider(scripts={LlmTask.RAG_SQL: script.sql, LlmTask.RAG_ANSWER: script.answer})
    orig_complete = fake.complete

    async def tracked(req: Request) -> Completion:
        loops.append(id(asyncio.get_running_loop()))
        closed_during.append(fake.closed)
        return await orig_complete(req)

    monkeypatch.setattr(fake, "complete", tracked)
    wrapped = RetryingProvider(fake, sleep=lambda _s: asyncio.sleep(0))

    def build_once(_store: Store, _pid: str | None) -> tuple[Any, dict[str, Any]]:
        built.append(1)
        return wrapped, {}

    monkeypatch.setattr(chat_task, "build_provider", build_once)
    ans = agent.run_agent(store, None, QUESTION, emit=lambda _p: None)
    assert ans.error is None and len(built) == 1 and len(loops) == 4 and len(set(loops)) == 1
    assert closed_during == [False, False, False, False] and fake.closed is True
    # cancelamento cooperativo também fecha o provedor no `finally`
    stop = threading.Event()
    fake2 = FakeProvider(scripts={LlmTask.RAG_SQL: Script([consult(ANA)], on_round=lambda _n: stop.set()).sql})
    monkeypatch.setattr(chat_task, "build_provider", lambda _s, _p: (fake2, {}))
    ans2 = agent.run_agent(store, None, QUESTION, cancelled=stop.is_set)
    assert ans2.cancelled and fake2.closed is True


def test_llm_audio_transcriber_reuses_session_and_closes_without_leak(monkeypatch):
    built: list[int] = []
    loops: list[int] = []
    fake = FakeProvider()
    orig_complete = fake.complete

    async def tracked(req: Request) -> Completion:
        loops.append(id(asyncio.get_running_loop()))
        return await orig_complete(req)

    monkeypatch.setattr(fake, "complete", tracked)

    def factory() -> FakeProvider:
        built.append(1)
        return fake

    samples = (0.1 * np.sin(np.linspace(0, 2 * np.pi * 220 * 2, 16000 * 2))).astype(np.float32)
    t = llm_audio.LLMAudioTranscriber(factory, ProviderKind.GEMINI, "fake-fast", "gemini")
    t.transcribe(AudioWindow(0, "R", 0, 2000, samples), language="pt", initial_prompt="")
    t.transcribe(AudioWindow(1, "R", 2000, 4000, samples), language="pt", initial_prompt="")
    assert len(built) == 1 and len(loops) == 2 and len(set(loops)) == 1 and not fake.closed
    t.release()
    assert fake.closed is True
    t.close()                                                # idempotente
    # soltar referência sem `close()` explícito (como `PipelineDeps.release()`) fecha sem vazar
    fake2 = FakeProvider()
    t2 = llm_audio.LLMAudioTranscriber(lambda: fake2, ProviderKind.GEMINI, "fake-fast", "gemini")
    t2.transcribe(AudioWindow(0, "R", 0, 2000, samples), language="pt", initial_prompt="")
    assert not fake2.closed
    del t2
    gc.collect()
    assert fake2.closed is True


# ---------------------------------------------------------------- 7. Custos do RAG no --check
def test_rag_report_costs_includes_agent_sql_and_answer(store):
    store.llm_calls.insert(LlmCallInsert(None, None, "rag_embed", "gemini", "emb", None, None, 10, 0, 0, 0, 0.001, 5,
                                         LlmCallStatus.OK, None, "batch:1"))
    store.llm_calls.insert(LlmCallInsert(None, None, "rag_embed", "gemini", "emb", None, None, 5, 0, 0, 0, 0.002, 5,
                                         LlmCallStatus.OK, None, "query"))
    store.llm_calls.insert(LlmCallInsert(None, None, "rag_chat", "gemini", "f", None, None, 10, 5, 0, 0, 0.003, 5,
                                         LlmCallStatus.OK, None, "stream"))
    store.llm_calls.insert(LlmCallInsert(None, None, "rag_sql", "gemini", "s", None, None, 50, 20, 0, 0, 0.015, 5,
                                         LlmCallStatus.OK, None, "direct"))
    store.llm_calls.insert(LlmCallInsert(None, None, "rag_sql", "gemini", "s", None, None, 50, 20, 0, 0, None, 5,
                                         LlmCallStatus.OK, None, "direct"))
    store.llm_calls.insert(LlmCallInsert(None, None, "rag_answer", "gemini", "f", None, None, 40, 30, 0, 0, 0.005, 5,
                                         LlmCallStatus.OK, None, "stream"))
    c = report.costs(store)
    assert c["index"] == {"calls": 1, "usd": 0.001, "without_price": 0}
    assert c["query"] == {"calls": 1, "usd": 0.002, "without_price": 0}
    assert c["chat"] == {"calls": 1, "usd": 0.003, "without_price": 0}
    assert c["agent"] == {"calls": 3, "usd": 0.02, "without_price": 1}
    assert c["total_usd"] == pytest.approx(0.026)
    assert report.overall_rag(store)["costs"] == c
