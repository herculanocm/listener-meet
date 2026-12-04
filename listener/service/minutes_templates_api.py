"""Rotas HTTP de modelos de ata por tipo de reunião (F6.10, U-224, CP8)."""
from __future__ import annotations

from typing import Any

from ..llm import minutes_templates
from .runtime import ServiceRuntime


def list_minutes_templates(rt: ServiceRuntime) -> dict[str, Any]:
    return {"templates": minutes_templates.list_templates(rt.store)}


def save_minutes_template(rt: ServiceRuntime, template_id: str, body: dict[str, Any]) -> dict[str, Any]:
    text = str(body.get("guidance") or "")
    item = minutes_templates.save_template_guidance(rt.store, template_id, text)
    rt.bus.publish("settings.changed", {"minutes_template": item["id"]})
    return {"template": item, "templates": minutes_templates.list_templates(rt.store)}


def reset_minutes_template(rt: ServiceRuntime, template_id: str) -> dict[str, Any]:
    item = minutes_templates.reset_template_guidance(rt.store, template_id)
    rt.bus.publish("settings.changed", {"minutes_template": item["id"], "reset": True})
    return {"template": item, "templates": minutes_templates.list_templates(rt.store)}


__all__ = ["list_minutes_templates", "reset_minutes_template", "save_minutes_template"]
