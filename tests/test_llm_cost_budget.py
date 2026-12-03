"""Custo acumulado do `LlmJobRunner` entre tentativas, alerta de custo da reunião (Q6) somando chamadas já gastas em
`llm_calls` (ex.: chat/glossário) e `aio.run_async` sem travar em executor preso."""
from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest

from listener.llm.aio import run_async
from listener.llm.fake import FakeProvider
from listener.model import JobKind, LlmCallStatus
from listener.pipeline.llm_steps import LlmJobRunner
from listener.store.llm_calls import LlmCallInsert
from tests.test_llm_steps import _pipeline, _provider_ready, _record, _run_llm


def test_llm_runner_keeps_the_cost_of_previous_attempts(platform, store):
    """Um runner novo sobre o mesmo job (a nova tentativa) restaura custo e chamadas; antes o `__init__` os zerava depois
    do `super()`, e o alerta contava duas vezes o gasto da tentativa anterior."""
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
    """Q6: a conta do alerta soma o que a reunião já gastou em `llm_calls` (chat, glossário, jobs anteriores); as opcionais
    do job automático saem com "já gastos"."""
    store.upsert_me("Eu")
    mid = _record(platform, store)
    _provider_ready(store)
    store.set_setting("llm.cost_alert_usd", 1.0)
    _pipeline(store, mid)
    runner, _status, _ = _run_llm(store)
    assert json.loads(store.jobs.get(runner.job_id)["timings_json"])["llm"]["skipped"] == {}       # estimativa barata: tudo roda
    store.llm_calls.insert(LlmCallInsert(mid, None, "chat", "gemini", "fake-fast", None, None, 1, 1, 0, 0, 0.999, 1, LlmCallStatus.OK))
    assert store.jobs.enqueue(mid, JobKind.LLM, {"tasks": ["executive"], "parent_job_id": store.segments.current_job_id(mid),
                                                 "auto": True})              # A-48: job automático com tarefa opcional
    runner2, _status, _ = _run_llm(store)
    skipped = json.loads(store.jobs.get(runner2.job_id)["timings_json"])["llm"]["skipped"]
    assert set(skipped) == {"executive"} and "já gastos US$ 1,00" in skipped["executive"]


def test_run_async_does_not_wait_for_a_stuck_executor_thread():
    """Uma resolução de nome travada no executor padrão não segura o fim da chamada cancelada (o `asyncio.run` esperaria
    a thread por até 300 s)."""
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
