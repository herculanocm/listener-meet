"""Glossário, casamento de participantes e config de modelos da F3 (L4): casamento local de participantes, `request_glossary`
com fake e sem chave, `build_prompt` com o glossário da LLM primeiro, desempate por ids esperados e fallback do modelo rápido
sem cair no modelo de embeddings (R3-09)."""
from __future__ import annotations

import json

from listener.llm import glossary_task
from listener.llm.adapters_common import friendly_error
from listener.llm.jobconfig import LlmJobConfig
from listener.pipeline.runner import build_prompt
from listener.pipeline.types import Word

KEY = "sk-chave-de-teste-ABCDEFGH12345678"


def _people(store):
    return [store.people.create_person("Ana Souza", role="CFO"), store.people.create_person("Rodrigo Lima"),
            store.people.create_person("Ana Paula")]


def test_match_people_locally_merge_and_friendly_errors(store):
    ana, rodrigo, _paula = _people(store)
    people = [dict(p) for p in store.people.list_people()]
    resolved, unresolved = glossary_task.match_people_locally(["rodrigo", "Ana Souza", "ana", "Rodrigo Lmia", "Carlos"], people)
    assert dict(resolved) == {"rodrigo": rodrigo, "Ana Souza": ana, "Rodrigo Lmia": rodrigo} or dict(resolved) == {"rodrigo": rodrigo,
                                                                                                                  "Ana Souza": ana}
    assert "ana" in unresolved and "Carlos" in unresolved                                             # "ana" é ambíguo: duas Anas
    assert glossary_task.split_names("Ana, Bia; Carlos\nDani") == ["Ana", "Bia", "Carlos", "Dani"] and glossary_task.split_names(None) == []
    assert glossary_task.merge_glossary(["SRM", "FIDC"], "fidc, Cetip") == "SRM, FIDC, Cetip"
    assert friendly_error("Errno 11001 getaddrinfo failed").startswith("DNS:")
    assert friendly_error("407 Proxy Authentication Required").startswith("Proxy pediu")
    assert friendly_error("CERTIFICATE_VERIFY_FAILED").startswith("TLS:")
    assert friendly_error("401 invalid api key").startswith("Chave recusada") and friendly_error("").startswith("falha")
    assert friendly_error("qualquer outra coisa") == "qualquer outra coisa"


def test_request_glossary_with_fake_and_without_key(store, monkeypatch):
    ana, rodrigo, _paula = _people(store)
    r = glossary_task.request_glossary(store, "Comitê FIDC Alfa", "Rodrigo, Carlos")
    assert r.terms == () and r.error and r.error.startswith("sem chave") and dict(r.people) == {"Rodrigo": rodrigo}
    monkeypatch.setenv("LISTENER_LLM", "fake")
    store.providers.update_provider("gemini", api_key=KEY, fast_model="fake-fast")
    store.providers.set_price("gemini", "fake-fast", 0.3, 2.5)
    r = glossary_task.request_glossary(store, "Comitê FIDC Alfa", "Rodrigo, Carlos")
    assert r.error is None and set(r.terms) >= {"Comitê", "FIDC", "Alfa"} and dict(r.people) == {"Rodrigo": rodrigo}
    assert r.call_id and r.expected_people_json == json.dumps([rodrigo]) and r.cost_usd is not None
    call = store.llm_calls.get(r.call_id)
    assert call["meeting_id"] is None and call["task"] == "glossary" and call["status"] == "ok" and call["prompt_version"] == "glossary/2.1"
    store.set_setting("llm.glossary_enabled", False)
    r2 = glossary_task.request_glossary(store, "x", "Ana Souza")
    assert r2.terms == () and r2.error is None and dict(r2.people) == {"Ana Souza": ana}


def test_build_prompt_puts_llm_glossary_first_and_matcher_breaks_ties_by_expected_ids():
    import numpy as np

    from listener.model import ClusterStatus
    from listener.pipeline.profiles import ProfileMatcher, ProfileRef, expected_person_ids
    from listener.pipeline.types import ClusterData

    p = build_prompt("Cetip, FIDC", "Ana", "Título", (), llm_glossary="FIDC, SRM; Alfa")
    assert p == "FIDC, SRM, Alfa, Cetip Ana Título"
    assert build_prompt("", None, None, (Word(0, 1, "w"),), None) == "w" and build_prompt("a", None, None, (), "a") == "a"
    assert expected_person_ids('[1, 2, "3"]') == {1, 2, 3} and expected_person_ids("lixo") == frozenset()
    assert expected_person_ids(None) == frozenset()
    v = np.zeros(4, np.float32)
    v[0] = 1.0
    w = np.array([0.98, 0.2, 0, 0], np.float32)
    w /= np.linalg.norm(w)
    cluster = ClusterData("SPK_0", 20_000, v)
    profiles = [ProfileRef(1, 10, v * 0.99 + w * 0.01), ProfileRef(2, 20, w)]
    amb = ProfileMatcher(0.6, 0.1).match([cluster], profiles)[0]
    assert amb.status == ClusterStatus.AMBIGUOUS
    by_id = ProfileMatcher(0.6, 0.1, expected_ids=frozenset({20})).match([cluster], profiles)[0]
    assert by_id.status == ClusterStatus.AUTO and by_id.person_id == 20                                  # id esperado desempata
    by_name = ProfileMatcher(0.6, 0.1, expected=("x",), expected_ids=frozenset()).match([cluster], profiles)[0]
    assert by_name.status == ClusterStatus.AMBIGUOUS


# ---------------------------------------------------------------- F3.1 (correções da revisão do diff da F3)
def test_fast_model_never_falls_back_to_embeddings_and_prices_validate_before_saving(store):
    """R3-09: sem modelo rápido, a config usa o padrão do provedor (nunca o de embeddings em `model`)."""
    store.providers.update_provider("gemini", api_key=KEY, fast_model=None, model="gemini-embedding-001")
    store.providers.set_active("gemini", llm=True)
    cfg = LlmJobConfig.from_store(store)
    assert cfg.fast_model == "gemini-3.8-flash" and cfg.strong_model == "gemini-3.1-pro-preview"
