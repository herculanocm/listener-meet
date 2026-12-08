"""Testes do adaptador Gemini para a geração 4 (Hydrogen, Neon, Carbon) e paginação completa de `list_models()`."""
from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import pytest

from listener.llm import adapters_common as common
from listener.llm.gemini import GeminiProvider
from listener.llm.types import LlmTask, Message, Reasoning, Request, Role
from tests.test_llm_adapters import PAYLOAD, SCHEMA, GeminiStub

sdk_tests = pytest.mark.skipif(not os.environ.get("LISTENER_SDK_TESTS"), reason="LISTENER_SDK_TESTS=1 liga os testes com os SDKs reais")


def _req(model: str, reasoning: Reasoning = Reasoning.NONE) -> Request:
    return Request(LlmTask.TITLE, model, (Message(Role.SYSTEM, "You are precise."), Message(Role.USER, "Responda em JSON.")),
                   SCHEMA, reasoning=reasoning)


def test_gemini_4_uses_thinking_level_headroom_and_page_size():
    stub = GeminiStub()
    p = GeminiProvider("k", client=stub, params={"top_p": 0.9, "seed": 7})
    asyncio.run(p.complete(_req("gemini-4-hydrogen", Reasoning.NONE)))
    cfg_fast = stub.calls[-1][1]["config"]
    assert cfg_fast["thinking_config"] == {"thinking_level": "LOW"}
    assert "temperature" not in cfg_fast and "top_p" not in cfg_fast and cfg_fast["seed"] == 7
    assert cfg_fast["max_output_tokens"] == 8192 + 2048

    asyncio.run(p.complete(_req("gemini-4-neon", Reasoning.LOW)))
    cfg_strong = stub.calls[-1][1]["config"]
    assert cfg_strong["thinking_config"] == {"thinking_level": "MEDIUM"} and cfg_strong["max_output_tokens"] == 8192 + 8192

    p_custom = GeminiProvider("k", client=stub, params={"effort_strong": "xhigh", "effort_fast": "minimal"})
    asyncio.run(p_custom.complete(_req("gemini-4-neon", Reasoning.LOW)))
    assert stub.calls[-1][1]["config"]["thinking_config"] == {"thinking_level": "XHIGH"}
    asyncio.run(p_custom.complete(_req("gemini-4-hydrogen", Reasoning.NONE)))
    assert stub.calls[-1][1]["config"]["thinking_config"] == {"thinking_level": "LOW"}

    canary_res = asyncio.run(p.test_connection("gemini-4-neon"))
    assert canary_res.ok is True
    assert stub.calls[-1][1]["config"]["max_output_tokens"] == common.TEST_MAX_TOKENS + 2048
    assert stub.calls[-1][1]["config"]["thinking_config"] == {"thinking_level": "LOW"}

    models = asyncio.run(p.list_models())
    list_cfg = next(c["config"] for k, c in stub.calls if k == "list")
    assert list_cfg["page_size"] == 1000 and [m.id for m in models] == ["gemini-2.5-flash", "gemini-embedding-001"]


@sdk_tests
def test_real_gemini_4_wire_payload_and_multipage_list_models():
    genai = pytest.importorskip("google.genai")
    httpx = pytest.importorskip("httpx")
    from google.genai import types

    seen: dict[str, Any] = {"urls": []}

    def handler(request):
        url = str(request.url)
        seen["urls"].append(url)
        if "/models" in url and request.method == "GET":
            if "pageToken=p2" in url:
                return httpx.Response(200, json={"models": [
                    {"name": "models/gemini-4-neon", "displayName": "Gemini 4 Neon", "inputTokenLimit": 1048576,
                     "outputTokenLimit": 65536, "supportedGenerationMethods": ["generateContent", "countTokens"]},
                    {"name": "models/gemini-4-hydrogen", "displayName": "Gemini 4 Hydrogen", "inputTokenLimit": 1048576,
                     "outputTokenLimit": 65536, "supportedGenerationMethods": ["streamGenerateContent"]},
                    {"name": "models/gemini-4-neon", "displayName": "Duplicado", "supportedGenerationMethods": ["generateContent"]},
                ]})
            return httpx.Response(200, json={"models": [
                {"name": "models/gemini-3.8-flash", "displayName": "Gemini 3.8 Flash", "inputTokenLimit": 1048576,
                 "outputTokenLimit": 65536, "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/imagen-4", "displayName": "Imagen", "supportedGenerationMethods": ["predict"]},
            ], "nextPageToken": "p2"})
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": json.dumps(PAYLOAD)}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "thoughtsTokenCount": 12},
            "modelVersion": "gemini-4-neon", "responseId": "g4-1"})

    async def main():
        client = genai.Client(api_key="AIza-teste", http_options=types.HttpOptions(
            httpx_async_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), retry_options={"attempts": 1}))
        p = GeminiProvider("AIza-teste", client=client)
        listed = await p.list_models()
        comp = await p.complete(_req("gemini-4-neon", Reasoning.LOW))
        await client.aio.aclose()
        return listed, comp

    listed, comp = asyncio.run(main())
    assert [m.id for m in listed] == ["gemini-3.8-flash", "gemini-4-neon", "gemini-4-hydrogen"]
    assert any("pageSize=1000" in u for u in seen["urls"]) and any("pageToken=p2" in u for u in seen["urls"])
    gen = seen["body"]["generationConfig"]
    tc = gen["thinkingConfig"]
    assert tc.get("thinkingLevel", tc.get("thinking_level")) == "MEDIUM"
    assert "thinkingBudget" not in tc and "thinking_budget" not in tc and "temperature" not in gen
    assert comp.usage.output_tokens == 16 and comp.model == "gemini-4-neon"
