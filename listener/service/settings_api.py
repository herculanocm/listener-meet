"""Rotas de Configurações Totais (CP8), Provedores, Prompts, Presets, Onboarding e Sobre (F6, D-126)."""
from __future__ import annotations

import platform as py_platform
import sys
from typing import Any

from .. import about
from ..config import prompts as prompt_cfg
from ..config.defaults import HF_PROVIDER_ID, SPECS, SettingSpec, validate_setting
from ..config.language import LANGUAGES, label as lang_label
from ..llm import prompts as llm_prompts
from ..llm.aio import run_async
from ..llm.registry import build_provider
from ..llm.types import LlmTask
from ..model import AppState
from ..store.providers import LOCAL_ID
from .runtime import ServiceRuntime

CATEGORY_OF = {
    "app": "appearance",
    "ui": "appearance",
    "detect": "appearance",
    "capture": "capture",
    "hotkeys": "hotkeys",
    "pipeline": "processing",
    "llm": "llm",
    "minutes": "llm",
    "screen_rec": "capture",
    "rag": "search",
    "log": "data",
    "donate": "about",
}

PROMPT_LABELS: dict[str, str] = {
    "identify": "Identificação de falantes por contexto",
    "revise": "Revisão da transcrição",
    "title": "Sugestão de título",
    "pre_summary": "Pré-resumo",
    "minutes": "Ata e ações",
    "minutes_memo": "Memorando da ata",
    "executive": "Resumo executivo",
    "chat": "Chat da reunião",
    "rag_sql": "Consultas à base (SQL)",
    "rag_answer": "Resposta sobre a base",
    "glossary": "Glossário do pré-voo",
    "transcribe": "Transcrição por IA",
}


def _spec_type(spec: SettingSpec[Any]) -> str:
    if isinstance(spec.default, bool):
        return "bool"
    if spec.choices is not None:
        return "choice"
    if isinstance(spec.default, int):
        return "int"
    if isinstance(spec.default, float):
        return "float"
    return "text"


def get_settings_bundle(rt: ServiceRuntime) -> dict[str, Any]:
    from . import copilot_api

    saved = rt.store.all_settings()
    items: list[dict[str, Any]] = []
    for key, spec in SPECS.items():
        if spec.internal:
            continue
        raw = saved.get(key, spec.default_text)
        prefix = key.split(".", 1)[0]
        items.append({
            "key": key,
            "label": spec.label,
            "category": CATEGORY_OF.get(prefix, "data"),
            "type": _spec_type(spec),
            "value": raw,
            "default": spec.default_text,
            "scope": str(spec.scope),
            "low": spec.low,
            "high": spec.high,
            "choices": sorted(str(c) for c in spec.choices) if spec.choices is not None else None,
            "advanced": spec.advanced,
        })
    return {
        "settings": items,
        "languages": [{"code": c, "label": lang_label(c)} for c in LANGUAGES],
        "providers": _list_providers(rt),
        "hf_token": rt.store.settings.provider_key(HF_PROVIDER_ID),
        "prompts": _list_prompts(rt),
        "presets": [dict(p) for p in rt.store.list_presets()],
        "me": dict(rt.store.get_me() or {}),
        "storage": rt.storage_stats(),
        "hotkey_errors": rt.hotkeys.errors,
        "learning": copilot_api.get_learning_state(rt),
    }


def update_settings(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    values = body.get("settings")
    if not isinstance(values, dict):
        raise TypeError("formato inválido: informe o objeto 'settings'")
    errors: dict[str, str] = {}
    for key, raw in values.items():
        err = validate_setting(str(key), str(raw))
        if err:
            errors[str(key)] = err
    if errors:
        raise ValueError("; ".join(errors.values()))
    for key, raw in values.items():
        rt.store.set_setting(str(key), str(raw))
    if any(str(k).startswith("screen_rec.") for k in values):
        rt.screen.settings_changed()
    if any(str(k).startswith("hotkeys.") for k in values):
        rt.hotkeys.reload()
    if any(str(k).startswith("detect.") for k in values):
        rt.calls.reload()
    if "pipeline.pause_on_record" in values:
        _apply_pause_on_record(rt)
    if "hf_token" in body:
        tok = str(body["hf_token"] or "").strip()
        rt.store.upsert_provider(HF_PROVIDER_ID, "huggingface", api_key=tok or None)
    rt.bus.publish("settings.changed", {"keys": sorted(values.keys())})
    return get_settings_bundle(rt)


def reset_settings(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    keys = body.get("keys")
    targets = [str(k) for k in keys if str(k) in SPECS] if isinstance(keys, list) and keys else [
        k for k, s in SPECS.items() if not s.internal
    ]
    for k in targets:
        rt.store.set_setting(k, SPECS[k].default_text)
    if any(k.startswith("screen_rec.") for k in targets):
        rt.screen.settings_changed()
    if any(k.startswith("hotkeys.") for k in targets):
        rt.hotkeys.reload()
    if any(k.startswith("detect.") for k in targets):
        rt.calls.reload()
    if "pipeline.pause_on_record" in targets:
        _apply_pause_on_record(rt)
    rt.bus.publish("settings.changed", {"keys": targets})
    return get_settings_bundle(rt)


def _apply_pause_on_record(rt: ServiceRuntime) -> None:
    """Aplica `pipeline.pause_on_record` na hora durante gravação: solta workers ao desligar ou renova a lease ao ligar."""
    if rt.state == AppState.IDLE:
        return
    if rt.store.get(SPECS["pipeline.pause_on_record"]):
        rt._write_lease()
    else:
        rt.launch_worker(light=False, force=True)
        rt.launch_worker(light=True, force=True)


# ---------------------------------------------------------------- provedores (CP2 / CP10)
def _list_providers(rt: ServiceRuntime) -> list[dict[str, Any]]:
    rows = rt.store.providers.list_llm()
    local = rt.store.providers.get(LOCAL_ID)
    out = [{
        "id": str(r["id"]),
        "kind": str(r["kind"]),
        "api_key": str(r.get("api_key") or ""),
        "fast_model": str(r.get("fast_model") or ""),
        "strong_model": str(r.get("strong_model") or ""),
        "model": str(r.get("model") or ""),
        "base_url": str(r.get("base_url") or ""),
        "is_active_llm": bool(r.get("is_active_llm")),
        "is_active_embed": bool(r.get("is_active_embed")),
        "tested_at": r.get("tested_at"),
        "latency_ms": r.get("latency_ms"),
    } for r in rows]
    out.append({
        "id": LOCAL_ID,
        "kind": LOCAL_ID,
        "api_key": "",
        "fast_model": "",
        "strong_model": "",
        "model": "e5-small (local)",
        "base_url": "",
        "is_active_llm": False,
        "is_active_embed": bool(local.get("is_active_embed")) if local else False,
        "tested_at": None,
        "latency_ms": None,
    })
    return out


def update_provider(rt: ServiceRuntime, provider_id: str, body: dict[str, Any]) -> dict[str, Any]:
    if provider_id == LOCAL_ID:
        rt.store.providers.ensure_local()
        if body.get("active_embed"):
            rt.store.providers.set_role("embed", LOCAL_ID)
        return {"providers": _list_providers(rt)}
    fields: dict[str, Any] = {}
    for col in ("api_key", "fast_model", "strong_model", "model", "base_url"):
        if col in body:
            val = str(body[col] or "").strip()
            fields[col] = val or None
    if fields:
        rt.store.providers.update_provider(provider_id, **fields)
    if body.get("active_llm"):
        rt.store.providers.set_role("llm", provider_id)
    if body.get("active_embed"):
        rt.store.providers.set_role("embed", provider_id)
    return {"providers": _list_providers(rt)}


def test_provider_connection(rt: ServiceRuntime, provider_id: str) -> dict[str, Any]:
    row = rt.store.providers.get(provider_id)
    if row is None or not (row.get("api_key") or "").strip():
        return {"ok": False, "message": "Informe a chave de acesso antes de testar."}
    prov, meta = build_provider(rt.store, provider_id)
    model = str(meta.get("fast_model") or row.get("fast_model") or row.get("model") or "")
    res = run_async(prov.test_connection(model))
    if res.ok:
        rt.store.providers.update_provider(provider_id, latency_ms=res.latency_ms)
    return {"ok": res.ok, "latency_ms": res.latency_ms, "message": res.error or ("Conectado" if res.ok else "Falhou")}


# ---------------------------------------------------------------- prompts (U-092)
def _list_prompts(rt: ServiceRuntime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for task in llm_prompts.EDITABLE:
        name = str(task)
        default = llm_prompts.default_instructions(task)
        custom = rt.store.get_setting(prompt_cfg.key(name))
        out.append({
            "task": name,
            "label": PROMPT_LABELS.get(name, name),
            "version": llm_prompts.prompt_version(task, custom or None),
            "default_text": default,
            "text": custom if custom.strip() else default,
            "customized": bool(custom.strip()),
            "default_changed": prompt_cfg.default_changed(rt.store, name, default),
        })
    return out


def save_prompt(rt: ServiceRuntime, task_name: str, body: dict[str, Any]) -> dict[str, Any]:
    task = LlmTask(task_name)
    text = str(body.get("text") or "")
    err = prompt_cfg.problem(text)
    if err:
        raise ValueError(err)
    default = llm_prompts.default_instructions(task)
    prompt_cfg.save(rt.store, task_name, text, default)
    return {"prompts": _list_prompts(rt)}


def reset_prompt(rt: ServiceRuntime, task_name: str) -> dict[str, Any]:
    prompt_cfg.restore(rt.store, (task_name,))
    return {"prompts": _list_prompts(rt)}


# ---------------------------------------------------------------- presets & onboarding & sobre
def upsert_preset(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("informe o nome do preset")
    pid = rt.store.upsert_preset(
        name=name,
        mic_device_id=body.get("mic_device_id"),
        mic_device_name=body.get("mic_device_name"),
        source_kind=str(body.get("source_kind") or "system"),
        source_exe=body.get("source_exe"),
        sample_rate=int(body.get("sample_rate") or 16000),
        is_in_room=bool(body.get("is_in_room", False)),
    )
    return {"id": pid, "presets": [dict(p) for p in rt.store.list_presets()]}


def delete_preset(rt: ServiceRuntime, preset_id: int) -> dict[str, Any]:
    ok = rt.store.delete_preset(preset_id)
    return {"deleted": ok, "presets": [dict(p) for p in rt.store.list_presets()]}


def complete_onboarding(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("informe o seu nome")
    rt.store.upsert_me(
        name,
        email=str(body.get("email") or "").strip(),
        role=str(body.get("role") or "").strip(),
        company=str(body.get("company") or "").strip(),
    )
    rt.store.seed_default_presets()
    provider = str(body.get("provider") or "").strip()
    api_key = str(body.get("api_key") or "").strip()
    if provider in ("gemini", "openai", "anthropic") and api_key:
        rt.store.providers.update_provider(provider, api_key=api_key)
        rt.store.providers.set_role("llm", provider)
        if provider == "anthropic":
            rt.store.providers.ensure_local()
            rt.store.providers.set_role("embed", LOCAL_ID)
    hf_token = str(body.get("hf_token") or "").strip()
    if hf_token:
        rt.store.upsert_provider(HF_PROVIDER_ID, "huggingface", api_key=hf_token)
    if body.get("theme") in ("system", "light", "dark"):
        rt.store.set_setting("ui.theme", str(body["theme"]))
    return {"first_run": False, "me": dict(rt.store.get_me() or {})}


def get_about() -> dict[str, Any]:
    return {
        "name": about.APP_NAME,
        "version": about.VERSION,
        "version_label": about.version_label(),
        "tagline": about.TAGLINE,
        "author": about.AUTHOR,
        "repository": about.REPOSITORY,
        "license": about.LICENSE,
        "donation_email": about.DONATION_EMAIL,
        "pix_amount": about.PIX_AMOUNT,
        "paypal_amount": about.PAYPAL_AMOUNT,
        "paypal_url": about.PAYPAL_URL,
        "python": sys.version.split()[0],
        "system": f"{py_platform.system()} {py_platform.release()}",
        "credits": [{"name": n, "license": lic} for n, lic in about.credits()],
    }
