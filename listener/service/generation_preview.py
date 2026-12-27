"""F6.29. Prévia local em memória, sem job, escrita de capítulos ou acesso a um provedor."""
from __future__ import annotations

import base64
from collections.abc import Callable
from io import BytesIO
from typing import TYPE_CHECKING, Any

from ..llm.jobconfig import LlmJobConfig
from ..llm.types import TASK_CLASS, ModelClass
from ..model import JobStep
from ..pipeline import llm_request_state, visual_selection
from ..pipeline.llm_context import STEP_TASK
from ..pipeline.reprocess import active_jobs

if TYPE_CHECKING:
    from ..pipeline.minutes_visual import VisualFrame
    from ..store import Store


def _thumbnail(data: bytes) -> str:
    from PIL import Image

    with Image.open(BytesIO(data)) as image, BytesIO() as buf:
        image.thumbnail((480, 480))
        image.save(buf, "JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def tasks_for(species: str) -> tuple[JobStep, ...]:
    if species == "minutes":
        return (JobStep.MINUTES,)
    if species == "summary":
        return JobStep.EXECUTIVE, JobStep.PRE_SUMMARY
    raise ValueError("Tipo de documento inválido.")


def preview(store: Store, mid: int, query: dict[str, str], is_alive: Callable[[], bool] = lambda: True) -> dict[str, Any]:
    if not store.get_meeting(mid):
        raise KeyError("Reunião não encontrada.")
    tasks = tasks_for(query.get("species", "minutes"))
    cfg = LlmJobConfig.from_store(store)
    processing = bool(active_jobs(store, mid))
    steps = llm_request_state.resolve(store, mid, tasks, new_transcript=processing)
    version = ""
    frames: dict[int, VisualFrame] = {}
    if JobStep.MINUTES in steps and query.get("include_screen") == "1":
        version, frames = visual_selection.candidates(store, mid, cfg, is_alive)
        if not is_alive():
            return {}
    estimates = llm_request_state.estimates(store, mid, tasks, cfg, new_transcript=processing, counts=range(len(frames) + 1))
    if estimates[0].tasks != tuple(map(str, steps)):
        raise ValueError(visual_selection.REVIEW)
    models = {str(s): cfg.model_for(TASK_CLASS[STEP_TASK[s]] == ModelClass.STRONG) for s in steps}
    return {"provider": cfg.provider_id, "models": models, "version": version, "capable": cfg.supports_image(),
            "costs": [item.usd for item in estimates], "by_duration": estimates[0].by_duration,
            "frames": [{"idx": i, "t_ms": frame.t_ms, "jpeg": _thumbnail(frame.image.data)} for i, frame in frames.items()]}


def validate(store: Store, mid: int, body: dict[str, Any]) -> visual_selection.Selection | None:
    if body.get("include_screen") is False or "screen_selection" not in body:
        return None
    if body.get("include_screen") is not True:
        raise ValueError(visual_selection.REVIEW)
    selection = visual_selection.parse(body["screen_selection"])
    visual_selection.approved(store, mid, LlmJobConfig.from_store(store), selection)
    return selection
