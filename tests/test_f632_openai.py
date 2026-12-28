"""F6.32. Contrato da OpenAI sem rede e preços Standard por chamada."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from listener.llm import costs, models_table
from listener.llm.base import ProviderUnavailableError
from listener.llm.openai import OpenAIProvider
from listener.llm.types import Capability, Reasoning, Usage
from tests.test_llm_adapters import _req

MODELS = {
    "gpt-6.3-astra": (8, 40, 0.40),
    "gpt-6.2-sol": (2, 10, 0.10),
    "gpt-6.1-terra": (1, 5, 0.05),
    "gpt-6-luna": (0.10, 0.50, 0.01),
}


def test_openai_sdk_paginates_and_orders_future_models_without_duplicates():
    openai = pytest.importorskip("openai")
    httpx2 = pytest.importorskip("httpx2")
    calls = []

    def handle(request: Any):
        calls.append((request.method, request.url.path, request.url.params.get("after")))
        first = len(calls) == 1
        ids = (["gpt-6.3-astra-2026-12-01", "gpt-realtime", "gpt-image-2", "gpt-audio", "gpt-6-cyber", "gpt-6.3-astra"]
               if first else ["text-embedding-3-small", "gpt-6.10-new", "gpt-6.3-astra", "gpt-4o-transcribe", "o3", "gpt-4.1-mini"])
        data = [{"id": mid, "object": "model", "created": 1, "owned_by": "openai"} for mid in ids]
        return httpx2.Response(200, json={"object": "list", "data": data, "has_more": first, "last_id": ids[-1]})

    async def run():
        async with openai.AsyncOpenAI(api_key="teste", max_retries=0,
                                     http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle))) as client:
            return await OpenAIProvider("teste", client=client).list_models()

    models = asyncio.run(run())
    assert calls == [("GET", "/v1/models", None), ("GET", "/v1/models", "gpt-6.3-astra")]
    assert [m.id for m in models] == ["gpt-6.10-new", "gpt-6.3-astra", "gpt-6.3-astra-2026-12-01", "gpt-4.1-mini", "o3",
                                      "text-embedding-3-small"]


@pytest.mark.parametrize("cursor", [None, "", "same"])
def test_missing_or_repeated_cursor_never_returns_partial_page(cursor):
    class Page:
        last_id = cursor
        has_more = True

        async def __aiter__(self):
            yield SimpleNamespace(id="gpt-6-luna")

    async def fetch(**kwargs):
        return Page()

    provider = OpenAIProvider("teste", client=SimpleNamespace(models=SimpleNamespace(list=fetch)))
    with pytest.raises(ProviderUnavailableError, match="incompleta"):
        asyncio.run(provider.list_models())


@pytest.mark.parametrize("mid", MODELS)
def test_featured_models_support_vision_and_strict_json_without_sampling(mid):
    assert [m.id for m in models_table.catalog_models("openai")][:4] == list(MODELS)
    info = models_table.model_info("openai", mid)
    assert info.input_limit == 1_050_000 and info.output_limit == 128_000
    assert Capability.IMAGE_IN in info.capabilities and Capability.AUDIO_IN not in info.capabilities
    kw = OpenAIProvider("teste", params={"top_p": 0.2})._kwargs(_req(model=mid, reasoning=Reasoning.LOW))
    assert kw["reasoning"] == {"effort": "low"} and kw["text"]["format"]["strict"] is True
    assert "temperature" not in kw and "top_p" not in kw and kw["store"] is False


@pytest.mark.parametrize("mid", MODELS)
def test_standard_prices_count_cache_and_apply_long_rates_to_individual_requests(mid):
    pin, pout, cached = MODELS[mid]
    price = costs.price_for(list(costs.PRICE_SEEDS), "openai", mid + "-2026-12-01")
    details = SimpleNamespace(cached_tokens=1000, cache_write_tokens=1000)
    short = OpenAIProvider._usage(SimpleNamespace(input_tokens=272_000, output_tokens=1000, input_tokens_details=details))
    long = Usage(272_001, 1000, 1000, cache_write_tokens=1000)
    regular = ((270_000 + 1250) * pin + 1000 * cached + 1000 * pout) / 1e6
    extended = (((270_001 + 1250) * pin + 1000 * cached) * 2 + 1500 * pout) / 1e6
    assert costs.cost_usd(short, price) == round(regular, 6)
    assert costs.cost_usd(long, price) == round(extended, 6)
    assert costs.cost_usd(short + long, price) == round(regular + extended, 6)
    edited = costs.price_for([costs.Price("openai", mid, 1, 2)], "openai", mid)
    assert costs.cost_usd(Usage(300_000, 1000), edited) == 0.603


@pytest.mark.parametrize("mid", ["text-embedding-ada-002", "text-embedding-4-large"])
def test_other_embeddings_are_never_treated_as_text(mid):
    assert models_table.is_embedding_model("openai", mid)
    assert models_table.model_info("openai", mid).capabilities == models_table.EMBED_ONLY
    assert costs.price_for(list(costs.PRICE_SEEDS), "openai", mid) is None


@pytest.mark.parametrize("mid", ["gpt-7-new", "gpt-6-luna-plus", "gpt-5.99-mini", "gpt-4.10", "gpt-4o-audio-new",
                                 "gpt-4o-audio-preview-plus"])
def test_future_gpt_does_not_inherit_unrelated_price_or_media_capabilities(mid):
    assert costs.price_for(list(costs.PRICE_SEEDS), "openai", mid) is None
    assert models_table.model_info("openai", mid).capabilities == models_table.TEXT_JSON
    assert "temperature" not in OpenAIProvider("teste")._kwargs(_req(model=mid))
    edited = costs.Price("openai", mid, 1, 2)
    assert costs.price_for([edited], "openai", mid) == edited
