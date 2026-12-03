"""F4 L5, resumo parcial ao vivo: prompt e esquema no subconjunto estrito, `run_partial` com o fake (legendas novas por
`last_caption_id`, parcial anterior superado, `t_until_ms`, `t_ms` das legendas citadas, limite de entrada, falha redigida,
orçamento do Q6, cancelamento, reunião apagada durante a chamada), custo entre tentativas no `LlmJobRunner`, alerta da ata
somando o que a reunião já gastou (Q6) e `run_async` sem travar em executor preso."""
from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from listener.llm import partial_task, prompts
from listener.llm.base import TransientError
from listener.llm.fake import FakeProvider
from listener.llm.partial_task import Outcome, run_partial, select_captions
from listener.llm.schema import check_strict
from listener.llm.types import TASK_CLASS, LlmTask, ModelClass
from listener.model import LlmCallStatus, SummaryKind
from listener.store.captions import CaptionInsert
from listener.store.llm_calls import LlmCallInsert

KEY = "AIzaSy-chave-do-parcial-ABCDEFGH12345678"


def _ready(store: Any) -> None:
    store.providers.update_provider("gemini", api_key=KEY, fast_model="fake-fast", strong_model="fake-strong")
    store.providers.set_price("gemini", "fake-fast", 0.30, 2.50, 0.075)
    store.providers.set_price("gemini", "fake-strong", 1.25, 10.0, 0.31)


def _caption(store: Any, mid: int, t0: int, text: str, label: str | None = "Ana — CFO", channel: str = "R") -> int:
    return store.captions.insert(CaptionInsert(mid, channel, t0, t0 + 4000, text, None, label, 0.8, "fake:small", 6000))


def test_partial_prompt_is_strict_fast_and_versioned():
    assert check_strict(prompts.partial.SCHEMA) == [] and TASK_CLASS[LlmTask.PARTIAL] == ModelClass.FAST
    assert prompts.prompt_version(LlmTask.PARTIAL) == "partial/2.0"
    rows: list[Any] = [{"id": i + 1, "t_start_ms": i * 1000, "text": "x" * 500} for i in range(10)]
    used, left = select_captions(rows, max_chars=1200)
    assert len(used) == 2 and left == 8 and select_captions(rows[:1], max_chars=10) == (rows[:1], 0)   # ao menos uma
    # em ordem de tempo, L [0-10 s] (id 3) vem antes de R [2-4 s] (id 1); com espaço para duas, ficam os ids 1 e 2, e a
    # próxima leitura (ids acima de 2) ainda traz a 3
    late = [{"id": 3, "t_start_ms": 0, "text": "x" * 500}, {"id": 1, "t_start_ms": 2000, "text": "x" * 500},
            {"id": 2, "t_start_ms": 4000, "text": "x" * 500}]
    used, left = select_captions(late, max_chars=1200)
    assert [r["id"] for r in used] == [1, 2] and left == 1


def test_run_partial_accumulates_supersedes_and_records_the_call(store, monkeypatch):
    monkeypatch.setenv("LISTENER_LLM", "fake")
    store.upsert_me("Eu", role="Gerente")
    mid = store.create_meeting("Orçamento", None, None, "Ana")
    assert run_partial(store, mid).outcome == Outcome.NOTHING                                       # sem legenda: nada
    c1 = _caption(store, mid, 1000, "vamos cortar oito por cento")
    _caption(store, mid, 6000, "eu mando a planilha amanhã", None, "L")
    assert run_partial(store, mid).outcome == Outcome.NO_PROVIDER                                   # sem chave: sem chamada
    assert store.llm_calls.list_for_meeting(mid) == []
    _ready(store)
    r = run_partial(store, mid)
    assert r.outcome == Outcome.DONE and r.captions == 2 and r.t_until_ms == 10000 and r.cost_usd is not None
    row = store.summaries.get(r.summary_id)
    data = json.loads(row["data_json"])
    assert row["kind"] == "partial" and row["t_until_ms"] == 10000 and row["call_id"] == r.call_id and row["status"] == "atual"
    assert data["decisions"] == [{"text": "Decidido: vamos cortar oito por cento", "caption_id": c1, "t_ms": 1000}]
    assert data["actions"][0]["owner"] == "Eu" and data["actions"][0]["t_ms"] == 6000 and data["last_caption_id"] == r.last_caption_id
    assert "## Possíveis decisões" in row["text_llm"] and "[00:01]" in row["text_llm"]
    call = store.llm_calls.get(r.call_id)
    assert call["task"] == "partial" and call["meeting_id"] == mid and call["status"] == "ok" and call["prompt_version"] == "partial/2.0"
    req, _resp = store.llm_calls.payloads(r.call_id)
    assert f"#{c1} [00:01] Ana — CFO: vamos cortar" in req[-1]["text"] and "Eu: eu mando" in req[-1]["text"]
    assert run_partial(store, mid).outcome == Outcome.NOTHING                                       # nada novo: sem chamada
    c3 = _caption(store, mid, 12000, "fechado então")
    r2 = run_partial(store, mid)
    data2 = json.loads(store.summaries.get(r2.summary_id)["data_json"])
    assert r2.outcome == Outcome.DONE and r2.captions == 1 and store.summaries.get(r.summary_id)["status"] == "superada"
    assert [d["caption_id"] for d in data2["decisions"]] == [c1, c3] and data2["decisions"][0]["t_ms"] == 1000   # o anterior fica
    req2, _ = store.llm_calls.payloads(r2.call_id)
    assert "Decidido: vamos cortar" in req2[-1]["text"] and "vamos cortar oito por cento\n" not in req2[-1]["text"]
    # limite de entrada: o que sobra fica para a próxima chamada, sem buraco
    for i in range(3):
        _caption(store, mid, 20000 + i * 5000, f"fala {i} " + "palavra " * 40)
    monkeypatch.setattr(partial_task, "MAX_INPUT_CHARS", 800)
    r3 = run_partial(store, mid)
    assert r3.captions == 2 and r3.left == 1 and run_partial(store, mid).captions == 1
    # revisão do L4 a L6: legendas fora da ordem de tempo (L fecha depois de R) não se perdem no corte, e o "até" não recua
    late = [_caption(store, mid, t, f"tarde {t} " + "palavra " * 40) for t in (40000, 50000, 45000)]
    until = store.summaries.current(mid, SummaryKind.PARTIAL)["t_until_ms"]
    first, second = run_partial(store, mid), run_partial(store, mid)
    assert (first.captions, first.left, second.captions) == (2, 1, 1)
    sent = "".join(store.llm_calls.payloads(r.call_id)[0][-1]["text"] for r in (first, second))
    assert all(f"#{cid} " in sent for cid in late)
    _caption(store, mid, 1000, "atrasada")                                                         # id novo, tempo antigo
    assert run_partial(store, mid).t_until_ms == store.summaries.get(second.summary_id)["t_until_ms"] >= until


def test_run_partial_failure_budget_cancel_and_deleted_meeting(store, monkeypatch):
    _ready(store)
    mid = store.create_meeting("Q6", None, None, None)
    _caption(store, mid, 0, "primeira")
    fake = FakeProvider()
    fake.fail_next(TransientError(f"rede caiu com a chave {KEY}"), LlmTask.PARTIAL)
    r = run_partial(store, mid, provider=fake)
    assert r.outcome == Outcome.ERROR and KEY not in (r.error or "") and store.summaries.current(mid, SummaryKind.PARTIAL) is None
    assert store.llm_calls.get(r.call_id)["status"] == LlmCallStatus.ERROR
    # Q6: com o gasto da reunião na metade do alerta, nem chama
    store.set_setting("llm.cost_alert_usd", 1.0)
    store.llm_calls.insert(LlmCallInsert(mid, None, "glossary", "gemini", "fake-fast", None, None, 1, 1, 0, 0, 0.5, 1, LlmCallStatus.OK))
    n = len(fake.requests)
    b = run_partial(store, mid, provider=fake)
    assert b.outcome == Outcome.BUDGET and len(fake.requests) == n and b.spent_usd == 0.5 and b.limit_usd == 0.5
    assert "metade do alerta de US$ 1,00" in (b.error or "")
    store.set_setting("llm.cost_alert_usd", 100.0)
    slow = FakeProvider(delay_s=5.0)
    c = run_partial(store, mid, provider=slow, cancelled=lambda: True)
    assert c.outcome == Outcome.CANCELLED and store.llm_calls.get(c.call_id)["error"] == "cancelado"
    # Cancelar durante a chamada: a reunião some; a chamada fica sem reunião e nada mais é gravado
    gone = FakeProvider()

    def answer_after_delete(req: Any) -> dict[str, Any]:
        store.delete_meeting(mid)
        return {"summary": "x", "decisions": [], "actions": []}

    gone.script(LlmTask.PARTIAL, answer_after_delete)
    g = run_partial(store, mid, provider=gone)
    assert g.outcome == Outcome.GONE and store.llm_calls.get(g.call_id)["meeting_id"] is None
    assert store._q("SELECT COUNT(*) FROM summaries WHERE kind = 'partial'")[0][0] == 0


def test_llm_runner_keeps_the_cost_of_previous_attempts(platform, store):
    """Revisão do L4 a L6: um runner novo sobre o mesmo job (a nova tentativa) restaura custo e chamadas; antes o
    `__init__` os zerava depois do `super()`, e o alerta contava duas vezes o gasto da tentativa anterior."""
    from tests.test_llm_steps import _pipeline, _provider_ready, _record, _run_llm
    from listener.pipeline.llm_steps import LlmJobRunner

    store.upsert_me("Eu")
    mid = _record(platform, store)
    _provider_ready(store)
    _pipeline(store, mid)
    runner, _status, _ = _run_llm(store)
    llm = json.loads(store.jobs.get(runner.job_id)["timings_json"])["llm"]
    assert llm["calls"] > 0 and llm["cost_usd"] > 0
    again = LlmJobRunner(store, store.jobs.get(runner.job_id), provider=FakeProvider(), heartbeat_thread=False)
    assert again.calls == llm["calls"] and again.cost_usd == pytest.approx(llm["cost_usd"])


def test_minutes_alert_counts_what_the_meeting_already_spent(platform, store):
    """Q6: a mesma conta da ata soma o parcial ao vivo; as opcionais do job automático saem com "já gastos"."""
    from tests.test_llm_steps import _pipeline, _provider_ready, _record, _run_llm
    from listener.model import JobKind

    store.upsert_me("Eu")
    mid = _record(platform, store)
    _provider_ready(store)
    store.set_setting("llm.cost_alert_usd", 1.0)
    _pipeline(store, mid)
    runner, _status, _ = _run_llm(store)
    assert json.loads(store.jobs.get(runner.job_id)["timings_json"])["llm"]["skipped"] == {}       # estimativa barata: tudo roda
    store.llm_calls.insert(LlmCallInsert(mid, None, "partial", "gemini", "fake-fast", None, None, 1, 1, 0, 0, 0.999, 1, LlmCallStatus.OK))
    assert store.jobs.enqueue(mid, JobKind.LLM, {"tasks": ["executive"], "parent_job_id": store.segments.current_job_id(mid),
                                                 "auto": True})              # A-48: um job automático de antes da F5.6
    runner2, _status, _ = _run_llm(store)
    skipped = json.loads(store.jobs.get(runner2.job_id)["timings_json"])["llm"]["skipped"]
    assert set(skipped) == {"executive"} and "já gastos US$ 1,00" in skipped["executive"]


def test_run_async_does_not_wait_for_a_stuck_executor_thread():
    """Revisão do L4 a L6: uma resolução de nome travada no executor padrão não segura o fim da chamada cancelada (o
    `asyncio.run` esperaria a thread por até 300 s, e o app sairia com a QThread ainda rodando)."""
    import asyncio
    import time

    from listener.llm.aio import run_async

    release = threading.Event()

    async def go() -> str:
        fut = asyncio.get_running_loop().run_in_executor(None, release.wait, 5.0)    # o `getaddrinfo` travado
        try:
            await asyncio.wait_for(asyncio.shield(fut), 0.05)
        except TimeoutError:
            fut.cancel()
            return "cancelado"
        return "respondeu"

    t0 = time.monotonic()
    try:
        assert run_async(go()) == "cancelado" and time.monotonic() - t0 < 1.0
    finally:
        release.set()
