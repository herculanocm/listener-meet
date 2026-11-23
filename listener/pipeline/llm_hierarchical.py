"""F5.28: fatiamento com sobreposição, filtro de marcadores por bloco e execução paralela em `TaskGroup` dos mapas de
`_task_identify` e `_minutes_hierarchical` (sob `runner._sem`, preservando a invariante F5.18 R-01: cada tarefa checa
`cancel_requested` antes da rede e retorna sem `JobCancelledError`; `acheckpoint()` fica fora do `TaskGroup`)."""
from __future__ import annotations

import asyncio
import dataclasses
import json
from collections.abc import Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ..llm import prompts
from ..llm.base import RequestTooLargeError
from ..llm.costs import estimate_tokens
from ..llm.prompts.common import Line, MeetingCtx, Person, render_lines
from ..llm.types import AudioPart, Completion, LlmTask
from ..model import JobStep

if TYPE_CHECKING:
    from .llm_steps import Context, LlmJobRunner

MINUTES_OVERLAP = 6              # sobreposição de 6 falas entre blocos consecutivos da ata hierárquica (F5.28)
MARKER_MARGIN_MS = 30_000        # janela de ±30 s ao redor do bloco para os marcadores do usuário (F5.28)


def split_blocks(lines: Sequence[Line], max_tokens: int, overlap: int = 0) -> list[tuple[Line, ...]]:
    """Blocos de até `max_tokens` (caracteres ÷ 3,5) cortados em troca de falante quando possível (F3A-38); com
    `overlap > 0`, cada bloco após o 1º inclui até `overlap` falas finais do bloco anterior (F5.28)."""
    ranges: list[tuple[int, int]] = []
    start, cur_tokens = 0, 0
    for i, ln in enumerate(lines):
        t = estimate_tokens(ln.render()) + 1
        has_cur = i > start
        change = has_cur and lines[i - 1].speaker != ln.speaker
        if has_cur and cur_tokens + t > max_tokens and (change or cur_tokens + t > max_tokens * 1.15):
            ranges.append((start, i))
            start, cur_tokens = i, 0
        cur_tokens += t
    if lines:
        ranges.append((start, len(lines)))
    if not ranges:
        return [()]
    if overlap <= 0 or len(ranges) <= 1:
        return [tuple(lines[a:b]) for a, b in ranges]
    return [tuple(lines[a if idx == 0 else max(0, a - overlap):b]) for idx, (a, b) in enumerate(ranges)]


def block_meeting_ctx(meeting_ctx: MeetingCtx, block: Sequence[Line], margin_ms: int = MARKER_MARGIN_MS,
                      end_by_id: Mapping[int, int] | None = None) -> MeetingCtx:
    """Filtra `meeting_ctx.markers` para `[t0_ms - margin_ms, t1_ms + margin_ms]` do bloco (F5.28)."""
    if not meeting_ctx.markers:
        return meeting_ctx
    if not block:
        return dataclasses.replace(meeting_ctx, markers=())
    t0 = min(ln.t_start_ms for ln in block) - margin_ms
    t1 = max((end_by_id.get(ln.segment_id, ln.t_start_ms) if end_by_id is not None else ln.t_start_ms) for ln in block) + margin_ms
    kept = tuple(m for m in meeting_ctx.markers if t0 <= m.t_ms <= t1)
    return dataclasses.replace(meeting_ctx, markers=kept)


def block_screens(screens: Sequence[tuple[int, str]], block: Sequence[Line], margin_ms: int = MARKER_MARGIN_MS,
                  end_by_id: Mapping[int, int] | None = None) -> tuple[tuple[int, str], ...]:
    """Filtra resumos de tela para `[t0_ms - margin_ms, t1_ms + margin_ms]` do bloco (F6.1)."""
    if not screens or not block:
        return ()
    t0 = min(ln.t_start_ms for ln in block) - margin_ms
    t1 = max((end_by_id.get(ln.segment_id, ln.t_start_ms) if end_by_id is not None else ln.t_start_ms) for ln in block) + margin_ms
    return tuple((t_ms, summary) for t_ms, summary in screens if t0 <= t_ms <= t1)


def _present_labels(block: Sequence[Line], labels: Sequence[str]) -> list[str]:
    return [lb for lb in labels if any(ln.label == lb or ln.speaker == lb for ln in block)]


def _block_audio(audio_parts: Sequence[AudioPart], present: Sequence[str]) -> tuple[AudioPart, ...]:
    if not audio_parts or not present:
        return ()
    wanted = {f"voz {lb}" for lb in present} | set(present)
    return tuple(a for a in audio_parts if a.label in wanted)


async def _identify_parallel(runner: LlmJobRunner, ctx: Context, active: Sequence[tuple[tuple[Line, ...], list[str]]],
                             strategy: str, audio_parts: Sequence[AudioPart] = ()) -> dict[int, Completion]:
    """Blocos de `identify` em paralelo num `TaskGroup` sob `runner._sem`; cancelamento cooperativo sem `ExceptionGroup`."""
    comps: dict[int, Completion] = {}
    errors: list[Exception] = []

    async def one(idx: int, block: tuple[Line, ...], present: list[str]) -> None:
        if runner.store.jobs.cancel_requested(runner.job_id):
            return
        ictx = prompts.identify.IdentifyCtx(ctx.meeting_ctx, block, present, ctx.candidates, audio=_block_audio(audio_parts, present))
        msgs = runner.config.build(LlmTask.IDENTIFY, ictx)
        try:
            called = await runner._call_if_active(LlmTask.IDENTIFY, msgs, prompts.identify.SCHEMA, strategy=strategy)
        except Exception as e:
            errors.append(e)
            return
        if called is not None:
            comps[idx] = called[0]

    async with asyncio.TaskGroup() as tg:
        for idx, (block, present) in enumerate(active):
            tg.create_task(one(idx, block, present))
    if errors and not runner.store.jobs.cancel_requested(runner.job_id):
        raise errors[0]
    return comps


async def run_identify_blocks(runner: LlmJobRunner, ctx: Context, blocks: Sequence[tuple[Line, ...]],
                              labels: Sequence[str], *, audio_parts: Sequence[AudioPart] = (),
                              audio_labels: Collection[str] = ()) -> dict[str, dict[str, Any]]:
    """Mapa paralelo de `identify` (com fallback em `RequestTooLargeError` no bloco único) validando evidência antes do merge."""
    active = [(block, present) for block in blocks if (present := _present_labels(block, labels))]
    if not active or runner.store.jobs.cancel_requested(runner.job_id):
        return {}
    best: dict[str, dict[str, Any]] = {}
    if len(active) == 1:
        block, present = active[0]
        ictx = prompts.identify.IdentifyCtx(ctx.meeting_ctx, block, present, ctx.candidates, audio=_block_audio(audio_parts, present))
        msgs = runner.config.build(LlmTask.IDENTIFY, ictx)
        try:
            called = await runner._call_if_active(LlmTask.IDENTIFY, msgs, prompts.identify.SCHEMA, strategy="direct")
        except RequestTooLargeError:
            half = max(1, int(estimate_tokens(render_lines(block)) / 2))
            subs = [(sub, p) for sub in split_blocks(block, half) if (p := _present_labels(sub, present))]
            comps = await _identify_parallel(runner, ctx, subs, f"map_reduce:{max(2, len(subs))}", audio_parts)
        else:
            if called is not None:
                runner._merge_identify(best, called[0], ctx.by_id, audio_labels=audio_labels)
            return best
    else:
        comps = await _identify_parallel(runner, ctx, active, f"map_reduce:{len(active)}", audio_parts)
    if runner.store.jobs.cancel_requested(runner.job_id):
        return {}
    for idx in sorted(comps):
        runner._merge_identify(best, comps[idx], ctx.by_id, audio_labels=audio_labels)
    return best


async def _minutes_map(runner: LlmJobRunner, ctx: Context, blocks: Sequence[tuple[Line, ...]], pending: Sequence[int],
                       people: tuple[Person, ...], end_by_id: Mapping[int, int], strategy: str,
                       notes: list[str | None]) -> list[Exception]:
    """Roda em paralelo os blocos faltantes da ata hierárquica, gravando o artefato `i + 1` ao fim de cada bloco."""
    errors: list[Exception] = []

    async def one(i: int) -> None:
        if runner.store.jobs.cancel_requested(runner.job_id):
            return
        mctx = block_meeting_ctx(ctx.meeting_ctx, blocks[i], end_by_id=end_by_id)
        screens = block_screens(ctx.screens, blocks[i], end_by_id=end_by_id)
        pctx = prompts.minutes.MinutesCtx(mctx, blocks[i], people, (i, len(blocks)), screens=screens,
                                          open_actions=ctx.open_actions, memo=ctx.minutes_memo,
                                          discarded_actions=ctx.discarded_actions)
        msgs = runner.config.build(LlmTask.MINUTES, pctx)
        try:
            called = await runner._call_if_active(LlmTask.MINUTES, msgs, prompts.minutes.schema_for(pctx), strategy=strategy)
        except Exception as e:
            errors.append(e)
            return
        if called is None:
            return
        text = json.dumps(called[0].data, ensure_ascii=False)
        runner.store.jobs.put_artifact(runner.job_id, JobStep.MINUTES, i + 1, text.encode("utf-8"))
        notes[i] = text

    async with asyncio.TaskGroup() as tg:
        for i in pending:
            tg.create_task(one(i))
    return errors


async def run_minutes_hierarchical(runner: LlmJobRunner, ctx: Context, window: int, block_share: float,
                                   max_output: int) -> tuple[Completion, int, str]:
    """Mapa paralelo com sobreposição de 6 falas, marcadores filtrados por bloco, retomada por artefato `i + 1` e redução."""
    people = tuple(ctx.candidates)
    blocks = split_blocks(ctx.lines, max(500, int(block_share * window) - max_output), overlap=MINUTES_OVERLAP)
    strategy = f"map_reduce:{len(blocks)}"
    end_by_id = {int(s["id"]): int(s["t_end_ms"]) for s in ctx.segments}
    notes: list[str | None] = [None] * len(blocks)
    pending: list[int] = []
    for i in range(len(blocks)):
        saved = runner.store.jobs.get_artifact(runner.job_id, JobStep.MINUTES, i + 1)
        if saved is not None:
            notes[i] = saved.decode("utf-8")
        else:
            pending.append(i)
    if pending:
        await runner.acheckpoint()                                   # F5.18 R-01: fora do TaskGroup
        errors = await _minutes_map(runner, ctx, blocks, pending, people, end_by_id, strategy, notes)
        await runner.acheckpoint()                                   # F5.18 R-01: cancelamento fecha como cancelado
        if errors:
            raise errors[0]
    else:
        await runner.acheckpoint()
    rctx = prompts.minutes.ReduceCtx(ctx.meeting_ctx, [n or "{}" for n in notes], people,
                                     open_actions=ctx.open_actions, memo=ctx.minutes_memo,
                                     discarded_actions=ctx.discarded_actions)
    msgs = runner.config.build(LlmTask.MINUTES, rctx, reduce=True)
    comp, call_id = await runner._call(LlmTask.MINUTES, msgs, prompts.minutes.schema_for(rctx), strategy=strategy)
    return comp, call_id, strategy
