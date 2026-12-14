"""Rotas de provedores de IA, busca de modelos na API e teste de conexão (CP2, CP8, CP10)."""
from __future__ import annotations

import re
from typing import Any

from ..llm import models_table
from ..llm.adapters_common import friendly_error
from ..llm.aio import run_async
from ..llm.registry import build_provider
from ..llm.types import ConnectionTest, ModelInfo, ProviderKind
from ..log import get_logger
from ..store.core import _now
from ..store.providers import LLM_KINDS, LOCAL_ID
from .runtime import ServiceRuntime

log = get_logger("service.providers")

_GEMINI4_ORDER = {"gemini-4-hydrogen": 0, "gemini-4-neon": 1, "gemini-4-carbon": 2, "gemini-4-argon": 3}
_GEMINI_VER_RE = re.compile(r"^gemini-(\d+)(?:\.(\d+))?")
_SYNC_FIELDS = ("api_key", "fast_model", "strong_model", "model", "base_url")


def _model_dict(m: ModelInfo) -> dict[str, Any]:
    return {
        "id": m.id,
        "display_name": m.display_name,
        "input_limit": m.input_limit,
        "output_limit": m.output_limit,
        "capabilities": sorted(str(c) for c in m.capabilities),
    }


def _normalize_cached(kind: str, raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        mid = models_table.clean_id(str(item.get("id") or ""))
        if not mid or mid in seen:
            continue
        caps = [str(c) for c in item["capabilities"]] if isinstance(item.get("capabilities"), list) else []
        if caps and "text" not in caps:
            continue
        if not caps and models_table.is_embedding_model(kind, mid):
            continue
        seen.add(mid)
        info = models_table.model_info(
            kind,
            mid,
            display_name=str(item.get("display_name") or "").strip() or None,
            input_limit=int(item["input_limit"]) if isinstance(item.get("input_limit"), int) else None,
            output_limit=int(item["output_limit"]) if isinstance(item.get("output_limit"), int) else None,
        )
        out.append({
            "id": mid,
            "display_name": info.display_name,
            "input_limit": info.input_limit,
            "output_limit": info.output_limit,
            "capabilities": caps or sorted(str(c) for c in info.capabilities),
        })
    return _sort_models(kind, out)


def _gemini_sort_key(mid: str) -> tuple[int, int, int, str]:
    low = mid.lower()
    if low.startswith("gemini-4"):
        for prefix, idx in _GEMINI4_ORDER.items():
            if low.startswith(prefix):
                return (0, idx, 0, low)
        return (0, 99, 0, low)
    if match := _GEMINI_VER_RE.match(low):
        major, minor = int(match.group(1)), int(match.group(2) or 0)
        return (1, -major, -minor, low)
    if low.startswith("gemini-"):
        return (2, 0, 0, low)
    return (3, 0, 0, low)


def _sort_models(kind: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if kind == str(ProviderKind.GEMINI):
        return sorted(items, key=lambda d: _gemini_sort_key(str(d.get("id") or "")))
    return sorted(items, key=lambda d: str(d.get("id") or "").lower())


def list_providers(rt: ServiceRuntime) -> list[dict[str, Any]]:
    rows = rt.store.providers.list_llm()
    local = rt.store.providers.get(LOCAL_ID)
    out: list[dict[str, Any]] = []
    for r in rows:
        pid, kind = str(r["id"]), str(r["kind"])
        defaults = models_table.DEFAULT_MODELS.get(ProviderKind(kind), ("", "")) if kind in LLM_KINDS else ("", "")
        cached = _normalize_cached(kind, rt.store.providers.models(pid))
        suggested = [_model_dict(m) for m in models_table.catalog_models(kind)] if kind in LLM_KINDS else []
        out.append({
            "id": pid,
            "kind": kind,
            "api_key": str(r.get("api_key") or ""),
            "fast_model": str(r.get("fast_model") or ""),
            "strong_model": str(r.get("strong_model") or ""),
            "default_fast_model": defaults[0],
            "default_strong_model": defaults[1],
            "model": str(r.get("model") or ""),
            "base_url": str(r.get("base_url") or ""),
            "is_active_llm": bool(r.get("is_active_llm")),
            "is_active_embed": bool(r.get("is_active_embed")),
            "tested_at": r.get("tested_at"),
            "latency_ms": r.get("latency_ms"),
            "models": cached,
            "suggested_models": suggested,
            "models_source": "api" if cached else "fallback",
        })
    out.append({
        "id": LOCAL_ID,
        "kind": LOCAL_ID,
        "api_key": "",
        "fast_model": "",
        "strong_model": "",
        "default_fast_model": "",
        "default_strong_model": "",
        "model": "e5-small (local)",
        "base_url": "",
        "is_active_llm": False,
        "is_active_embed": bool(local.get("is_active_embed")) if local else False,
        "tested_at": None,
        "latency_ms": None,
        "models": [],
        "suggested_models": [],
        "models_source": "fallback",
    })
    return out


def _sync_fields(rt: ServiceRuntime, provider_id: str, body: dict[str, Any]) -> None:
    row = rt.store.providers.get(provider_id) or {}
    fields: dict[str, Any] = {}
    for col in _SYNC_FIELDS:
        if col in body:
            val = str(body[col] or "").strip() or None
            current = str(row.get(col) or "").strip() or None
            if val != current:
                fields[col] = val
    if fields:
        rt.store.providers.update_provider(provider_id, **fields)


def update_provider(rt: ServiceRuntime, provider_id: str, body: dict[str, Any]) -> dict[str, Any]:
    from . import queue_ops

    if provider_id == LOCAL_ID:
        rt.store.providers.ensure_local()
        if body.get("active_embed"):
            rt.store.providers.set_role("embed", LOCAL_ID)
            rt.queue_watcher.request_sweep()
        return {"providers": list_providers(rt)}
    fields: dict[str, Any] = {}
    for col in _SYNC_FIELDS:
        if col in body:
            val = str(body[col] or "").strip()
            fields[col] = val or None
    if fields:
        rt.store.providers.update_provider(provider_id, **fields)
    if body.get("active_llm"):
        rt.store.providers.set_role("llm", provider_id)
    if body.get("active_embed"):
        rt.store.providers.set_role("embed", provider_id)
        rt.queue_watcher.request_sweep()
    if rt.store.providers.active_with_key("llm") is not None:
        queue_ops.on_llm_provider_ready(rt)
    return {"providers": list_providers(rt)}


def refresh_provider_models(rt: ServiceRuntime, provider_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    if provider_id not in LLM_KINDS:
        raise KeyError(f"provedor desconhecido: {provider_id}")
    _sync_fields(rt, provider_id, body or {})
    row = rt.store.providers.get(provider_id)
    if row is None or not (row.get("api_key") or "").strip():
        return {
            "ok": False,
            "message": "Informe a chave de acesso antes de buscar os modelos.",
            "models": [],
            "providers": list_providers(rt),
        }
    try:
        prov, _meta = build_provider(rt.store, provider_id, retrying=False)

        async def _fetch() -> tuple[ModelInfo, ...]:
            try:
                return await prov.list_models()
            finally:
                await prov.aclose()

        infos = run_async(_fetch())
    except Exception as e:
        log.warning("serviço: falha ao listar modelos de %s (%s)", provider_id, type(e).__name__)
        return {
            "ok": False,
            "message": friendly_error(str(e)),
            "models": _normalize_cached(str(row["kind"]), rt.store.providers.models(provider_id)),
            "providers": list_providers(rt),
        }
    cached_raw = [_model_dict(m) for m in infos]
    rt.store.providers.update_provider(provider_id, models_json=cached_raw)
    text_models = _normalize_cached(str(row["kind"]), cached_raw)
    n = len(text_models)
    msg = f"{n} modelo disponível na API" if n == 1 else f"{n} modelos disponíveis na API"
    return {
        "ok": True,
        "count": n,
        "total_count": len(cached_raw),
        "message": msg,
        "models": text_models,
        "providers": list_providers(rt),
    }


def test_provider_connection(rt: ServiceRuntime, provider_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    if provider_id not in LLM_KINDS:
        raise KeyError(f"provedor desconhecido: {provider_id}")
    _sync_fields(rt, provider_id, body or {})
    row = rt.store.providers.get(provider_id)
    if row is None or not (row.get("api_key") or "").strip():
        return {"ok": False, "message": "Informe a chave de acesso antes de testar."}
    defaults = models_table.DEFAULT_MODELS.get(ProviderKind(str(row["kind"])), ("", ""))

    try:
        prov, meta = build_provider(rt.store, provider_id, retrying=False)
        model = str(meta.get("fast_model") or row.get("fast_model") or defaults[0])

        async def _test() -> ConnectionTest:
            try:
                return await prov.test_connection(model)
            finally:
                await prov.aclose()

        res = run_async(_test())
    except Exception as e:
        log.warning("serviço: falha ao testar conexão de %s (%s)", provider_id, type(e).__name__)
        return {"ok": False, "message": friendly_error(str(e))}
    if res.ok:
        rt.store.providers.update_provider(provider_id, tested_at=_now(), latency_ms=int(res.latency_ms))
    return {
        "ok": res.ok,
        "latency_ms": res.latency_ms,
        "model": res.model,
        "message": friendly_error(res.error) if not res.ok else f"Conectado ({res.model} · {res.latency_ms} ms)",
    }
