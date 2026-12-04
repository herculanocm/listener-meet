"""Catálogo de modelos de ata por tipo de reunião (F6.10, U-224, CP2, CP8, CP9).

Cinco perfis embutidos (`padrao`, `one_on_one`, `tecnica`, `cliente`, `entrevista`) editáveis via `settings`
(`minutes_template.<id>`), preservando 100 % o esquema `minutes.SCHEMA`, `render_minutes` e o snapshot de `padrao`.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import SettingScope

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("llm.minutes_templates")

DEFAULT_TEMPLATE_ID = "padrao"
KEY_PREFIX = "minutes_template."
MAX_GUIDANCE_CHARS = 1500


@dataclass(frozen=True, slots=True)
class MinutesTemplate:
    id: str
    label: str
    description: str
    default_guidance: str


@dataclass(frozen=True, slots=True)
class ResolvedTemplate:
    id: str
    label: str
    guidance: str
    is_custom: bool
    version_suffix: str


TEMPLATES: tuple[MinutesTemplate, ...] = (
    MinutesTemplate(
        "padrao", "Padrão",
        "Ata equilibrada com contexto, decisões, ações, pendências e próximos passos.",
        "",
    ),
    MinutesTemplate(
        "one_on_one", "1:1",
        "Foco em feedback, bloqueios do dia a dia, desenvolvimento e combinados mútuos.",
        "Foco de 1:1: destaque feedbacks trocados, bloqueios e dificuldades relatados, temas de carreira ou "
        "desenvolvimento, combinados mútuos e itens de acompanhamento para o próximo encontro.",
    ),
    MinutesTemplate(
        "tecnica", "Alinhamento técnico",
        "Foco em decisões de arquitetura, trade-offs, riscos, dívidas técnicas e especificações.",
        "Foco técnico: destaque decisões de arquitetura e desenho, trade-offs avaliados, riscos e restrições "
        "técnicas, dívidas técnicas citadas, interfaces ou especificações acordadas e próximos passos de engenharia.",
    ),
    MinutesTemplate(
        "cliente", "Cliente / Comercial",
        "Foco em dores do cliente, requisitos, escopo, prazos, objeções e próximos passos comerciais.",
        "Foco com cliente: destaque dores e objetivos do cliente, requisitos levantados, escopo e prazos acordados, "
        "objeções ou riscos comerciais, dependências externas e próximos passos com responsáveis claros.",
    ),
    MinutesTemplate(
        "entrevista", "Entrevista",
        "Foco em perfil avaliado, exemplos concretos, pontos fortes, pontos de atenção e dúvidas.",
        "Foco de entrevista: destaque o perfil e experiências avaliados, exemplos concretos citados, pontos fortes, "
        "pontos de atenção ou lacunas técnicas/comportamentais, dúvidas trazidas pelo candidato e próximos passos.",
    ),
)

TEMPLATES_BY_ID: dict[str, MinutesTemplate] = {t.id: t for t in TEMPLATES}
VALID_TEMPLATE_IDS: frozenset[str] = frozenset(TEMPLATES_BY_ID)


def normalize_template_id(raw: str | None, *, allow_none: bool = True) -> str | None:
    """Valida e normaliza um id de modelo (`None`/`""` vira `None` quando `allow_none=True`, senão `padrao`)."""
    cleaned = (raw or "").strip().lower()
    if not cleaned:
        return None if allow_none else DEFAULT_TEMPLATE_ID
    if cleaned not in TEMPLATES_BY_ID:
        raise ValueError(f"modelo de ata desconhecido: {cleaned}")
    return None if (allow_none and cleaned == DEFAULT_TEMPLATE_ID) else cleaned


def _guidance_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def _setting_key(template_id: str) -> str:
    return f"{KEY_PREFIX}{template_id}"


def resolve_template(store: Store, template_id: str | None) -> ResolvedTemplate:
    """Resolve o modelo de ata efetivo (embutido ou customizado em `settings`) e o sufixo de versão."""
    tid = normalize_template_id(template_id, allow_none=False) or DEFAULT_TEMPLATE_ID
    spec = TEMPLATES_BY_ID[tid]
    custom = store.get_setting(_setting_key(tid), "").strip()
    is_custom = bool(custom) and custom != spec.default_guidance
    guidance = custom if is_custom else spec.default_guidance
    if tid == DEFAULT_TEMPLATE_ID and not is_custom:
        suffix = ""
    elif is_custom:
        suffix = f"+tpl:{tid}+u{_guidance_hash(guidance)}"
    else:
        suffix = f"+tpl:{tid}"
    return ResolvedTemplate(tid, spec.label, guidance, is_custom, suffix)


def resolve_for_meeting(store: Store, meeting: Mapping[str, Any] | None) -> ResolvedTemplate:
    raw = str(meeting.get("minutes_template") or "") if meeting is not None else ""
    return resolve_template(store, raw or None)


def list_templates(store: Store) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in TEMPLATES:
        resolved = resolve_template(store, t.id)
        out.append({
            "id": t.id,
            "label": t.label,
            "description": t.description,
            "guidance": resolved.guidance,
            "default_guidance": t.default_guidance,
            "is_custom": resolved.is_custom,
        })
    return out


def save_template_guidance(store: Store, template_id: str, guidance: str) -> dict[str, Any]:
    tid = normalize_template_id(template_id, allow_none=False) or DEFAULT_TEMPLATE_ID
    cleaned = guidance.strip()
    if len(cleaned) > MAX_GUIDANCE_CHARS:
        raise ValueError(f"as instruções do modelo passam de {MAX_GUIDANCE_CHARS} caracteres")
    spec = TEMPLATES_BY_ID[tid]
    if not cleaned or cleaned == spec.default_guidance:
        store.core.execute("DELETE FROM settings WHERE key = ?", (_setting_key(tid),))
        log.info("modelo de ata %s restaurado para o padrão", tid)
    else:
        store.set_setting(_setting_key(tid), cleaned, scope=SettingScope.NOW)
        log.info("modelo de ata %s salvo (%d chars, hash=%s)", tid, len(cleaned), _guidance_hash(cleaned))
    return next(item for item in list_templates(store) if item["id"] == tid)


def reset_template_guidance(store: Store, template_id: str) -> dict[str, Any]:
    tid = normalize_template_id(template_id, allow_none=False) or DEFAULT_TEMPLATE_ID
    store.core.execute("DELETE FROM settings WHERE key = ?", (_setting_key(tid),))
    log.info("modelo de ata %s restaurado para o padrão", tid)
    return next(item for item in list_templates(store) if item["id"] == tid)


def template_from_data_json(raw: Any) -> str:
    """Lê o id do modelo salvo em `summaries.data_json`, tolerando JSON ausente ou não-objeto (F6.10)."""
    import json
    if not raw:
        return DEFAULT_TEMPLATE_ID
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return DEFAULT_TEMPLATE_ID
    return str(parsed.get("_template") or DEFAULT_TEMPLATE_ID) if isinstance(parsed, dict) else DEFAULT_TEMPLATE_ID


__all__ = [
    "DEFAULT_TEMPLATE_ID",
    "KEY_PREFIX",
    "MAX_GUIDANCE_CHARS",
    "TEMPLATES",
    "TEMPLATES_BY_ID",
    "VALID_TEMPLATE_IDS",
    "MinutesTemplate",
    "ResolvedTemplate",
    "list_templates",
    "normalize_template_id",
    "reset_template_guidance",
    "resolve_for_meeting",
    "resolve_template",
    "save_template_guidance",
    "template_from_data_json",
]
