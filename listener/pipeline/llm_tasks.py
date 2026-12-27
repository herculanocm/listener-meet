"""Implementação das tarefas de `LlmJobRunner` (`_LlmTasksMixin`, extraído de `llm_steps.py` na F6.19 para manter todos os
módulos `<= 400` L). `_task_identify` fixa seu snapshot de `Context` para validar citações mesmo em paralelo com `REVISE`."""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, cast

from ..llm import minutes_templates, prompts
from ..llm.base import LlmError, LLMProvider, RequestTooLargeError
from ..llm.costs import IMAGE_TOKENS_EST, Price, estimate_tokens, fmt_usd, price_for
from ..llm.evidence import check_identify, first_time_ms, valid_segment_ids
from ..llm.models_table import model_info
from ..llm.prompts.common import Line, render_lines
from ..llm.render import render_minutes
from ..llm.types import Capability, Completion, LlmTask, Message, Request
from ..log import get_logger
from ..model import EventType, JobStep, LlmCallStatus, SummaryKind
from ..store import minutes_review, series_changes
from ..store.actions import ActionInsert
from ..store.llm_calls import LlmCallInsert
from ..store.segments import ClusterRow
from ..store.summaries import SummaryInsert
from . import minutes_visual, summary_gate
from .action_reconcile import validate_resolved_actions
from .identify_audio import build_pending_audio_parts
from .llm_context import (BLOCK_SHARE, DATE_RE, MAX_OUTPUT, OPTIONAL, PENDING, REVISE_BLOCK, REVISE_CONTEXT, WINDOW_SHARE,
                          Context, accept_revision, estimate_steps, job_params, match_person, neighbourhood, series_tokens)
from .llm_hierarchical import run_identify_blocks, run_minutes_hierarchical, split_blocks
from .runner import USER_CLUSTER

if TYPE_CHECKING:
    from ..llm.jobconfig import LlmJobConfig
    from ..store import Store
    from ..store.jobs import JobRow
    from .llm_steps import LlmJobRunner

log = get_logger("pipeline.llm")


class _LlmTasksMixin:
    """Mixin interno de `LlmJobRunner` com as 7 tarefas (`test`, `identify`, `minutes`, `executive`, `pre_summary`, `title`, `revise`)."""

    if TYPE_CHECKING:
        store: Store
        job: JobRow
        job_id: int
        meeting_id: int
        parent_job_id: int
        config: LlmJobConfig
        calls: int
        cost_usd: float
        auto: bool
        tasks: list[JobStep]
        estimated_usd: float | None
        ctx: Context | None
        _skipped: dict[str, str]
        _done_steps: set[JobStep]
        _prices: list[Any]
        _transcript_token_count: int
        _speakers: str
        _provider: LLMProvider | None

        def _ctx(self) -> Context: ...
        async def _call(self, task: LlmTask, messages: tuple[Message, ...], schema: dict | None, *, strategy: str = "direct",
                        cache_prefix: bool = False) -> tuple[Completion, int]: ...
        async def _call_if_active(self, task: LlmTask, messages: tuple[Message, ...], schema: dict | None, *, strategy: str = "direct",
                                  cache_prefix: bool = False) -> tuple[Completion, int] | None: ...

    def _price(self, model: str) -> Price | None:
        return price_for(self._prices, self.config.provider_kind, model)

    def _window(self, strong: bool) -> int:
        model = self.config.model_for(strong)
        for m in self.store.providers.models(self.config.provider_id):
            if str(m.get("id")) == model and m.get("input_limit"):
                return int(m["input_limit"])
        return model_info(self.config.provider_kind, model).input_limit

    async def _count_tokens_remote(self, text: str) -> int | None:
        provider = self._provider
        if provider is None or not text:
            return None
        req = Request(LlmTask.MINUTES, self.config.fast_model, (Message(prompts.common.Role.USER, text),))
        try:
            n = await provider.count_tokens(req)
        except Exception:
            return None
        return int(n) if n else None

    async def _plan_costs(self) -> None:
        text = render_lines(self.ctx.lines) if self.ctx is not None else ""
        tokens = estimate_tokens(text) if text else 0
        price_of = lambda strong: self._price(self.config.model_for(strong))  # noqa: E731
        raw_inc = job_params(self.job).get("include_screen")
        inc_ov = raw_inc if isinstance(raw_inc, bool) else None
        img_n = (minutes_visual.estimate_visual_count(self.store, self.meeting_id, self.config, include_override=inc_ov)
                 if JobStep.MINUTES in self.tasks else 0)
        history = series_tokens(self.store, self.meeting_id, self.tasks)
        per_task = estimate_steps(tokens, self.tasks, price_of, minutes_images=img_n, history=history)
        total = sum(est or 0.0 for est in per_task.values())
        spent = max(0.0, (self.store.llm_calls.cost_for_meeting(self.meeting_id)[0] or 0.0) - self.cost_usd)
        if self.auto and text and spent + total * 2.0 > self.config.cost_alert_usd:
            remote = await self._count_tokens_remote(text)
            if remote:
                tokens = remote
                per_task = estimate_steps(tokens, self.tasks, price_of, minutes_images=img_n, history=history)
                total = sum(est or 0.0 for est in per_task.values())
        self._transcript_token_count = tokens
        self.estimated_usd = round(total, 4)
        meeting_total = spent + total
        if self.auto and meeting_total > self.config.cost_alert_usd:
            before = f", já gastos {fmt_usd(spent)}" if spent > 0 else ""
            for step in self.tasks:
                if step in OPTIONAL and step not in self._done_steps:
                    self._skipped[str(step)] = (f"estimado {fmt_usd(per_task.get(step))} (reunião {fmt_usd(meeting_total)}{before}), "
                                                f"acima do alerta de {fmt_usd(self.config.cost_alert_usd)}")
            if self._skipped:
                log.info("job llm %s: tarefas opcionais puladas pelo alerta de custo: %s", self.job_id, self._skipped)

    async def _task_test(self) -> None:
        if self._provider is None:
            raise LlmError("runner sem provedor")
        t0 = time.perf_counter()
        result = await self._provider.test_connection(self.config.fast_model)
        self.calls += 1
        self.store.llm_calls.insert(LlmCallInsert(self.meeting_id, self.parent_job_id or None, str(LlmTask.TEST), self.config.provider_id,
                                                  result.model, prompts.prompt_version(LlmTask.TEST), None, 0, 0, 0, 0, None,
                                                  result.latency_ms or int((time.perf_counter() - t0) * 1000),
                                                  LlmCallStatus.OK if result.ok else LlmCallStatus.ERROR, result.error, "canary"),
                                    store_payloads=False)
        if not result.ok:
            raise LlmError(result.error or "teste de conexão falhou")

    def _pending_clusters(self) -> list[ClusterRow]:
        """Relidos do banco agora: o que o usuário confirmou durante o Whisper não entra (CP11, P1)."""
        return [c for c in self.store.segments.list_clusters(self.meeting_id, self.parent_job_id)
                if str(c["status"]) in PENDING and c.get("merged_into") is None
                and not (c["channel"] == "L" and c["cluster"] == USER_CLUSTER)]

    async def _task_identify(self) -> None:
        ctx = self._ctx()
        pending = self._pending_clusters()
        if not pending:
            log.info("job llm %s: nenhuma voz pendente para a identidade por contexto", self.job_id)
            return
        labels = [str(c["cluster"]) for c in pending]
        window = self._window(strong=True)
        lines: tuple[Line, ...] = ctx.identify_lines
        if estimate_tokens(render_lines(lines)) > WINDOW_SHARE * window:
            lines = neighbourhood(lines, set(labels))
        blocks = [lines]
        if estimate_tokens(render_lines(lines)) > WINDOW_SHARE * window:
            blocks = split_blocks(lines, int(BLOCK_SHARE * window))
        audio_parts, audio_labels = build_pending_audio_parts(self.store, self.meeting_id, pending, ctx.segments, self.config)
        best = await run_identify_blocks(cast("LlmJobRunner", self), ctx, blocks, labels,
                                         audio_parts=audio_parts, audio_labels=audio_labels)
        if not self.store.jobs.cancel_requested(self.job_id):
            self._apply_identify(best, ctx=ctx, audio_labels=audio_labels)

    @staticmethod
    def _merge_identify(best: dict[str, dict[str, Any]], comp: Completion,
                        by_id: Mapping[int, tuple[str, int]] | None = None, *,
                        audio_labels: Collection[str] = ()) -> None:
        """Escolhe por cluster a maior confiança; com `by_id`, valida `check_identify` antes da escolha (F5.28)."""
        for sp in (comp.data or {}).get("speakers") or []:
            label = str(sp.get("cluster") or "")
            if not label:
                continue
            item = dict(sp)
            if by_id is not None:
                evidence, conf = check_identify(item.get("evidence") or [], float(item.get("confidence") or 0.0), by_id,
                                                cluster=label, audio_labels=audio_labels)
                item["confidence"] = conf
                item["_checked_evidence"] = evidence
            rank = (float(item.get("confidence") or 0.0), bool(item.get("_checked_evidence")))
            prev = best.get(label)
            prev_rank = (float(prev.get("confidence") or 0.0), bool(prev.get("_checked_evidence"))) if prev is not None else None
            if prev_rank is None or rank > prev_rank:
                best[label] = item

    def _apply_identify(self, best: dict[str, dict[str, Any]], *, ctx: Context | None = None,
                        audio_labels: Collection[str] = ()) -> None:
        snap = ctx if ctx is not None else self._ctx()
        by_label = {str(c["cluster"]): c for c in self._pending_clusters()}
        suggested = 0
        for label, sp in best.items():
            c = by_label.get(label)
            if c is None:
                continue
            if "_checked_evidence" in sp:
                evidence, conf = sp["_checked_evidence"], float(sp.get("confidence") or 0.0)
            else:
                evidence, conf = check_identify(sp.get("evidence") or [], float(sp.get("confidence") or 0.0), snap.by_id,
                                                cluster=label, audio_labels=audio_labels)
            pid = sp.get("person_id")
            pid = int(pid) if isinstance(pid, int) and int(pid) in snap.people else None
            name = str(sp.get("new_name") or "").strip() or None
            if pid is None and name:
                pid = match_person(name, snap.people)
            if pid is not None:
                name = str(snap.people[pid]["name"])
            if pid is None and not name:
                continue
            try:
                evidence_json = json.dumps([asdict(e) for e in evidence], ensure_ascii=False)
                self.store.segments.set_llm_suggestion(int(c["id"]), pid, name, conf, evidence_json)
                suggested += 1
            except ValueError as e:
                log.info("job llm %s: %s", self.job_id, e)
        self.store.add_event(self.meeting_id, None, EventType.JOB_STEP,
                             {"job_id": self.job_id, "step": "identify_done", "pending": len(by_label), "suggested": suggested})

    def _select_minutes_visual(self) -> tuple[minutes_visual.VisualFrame, ...]:
        raw_inc = job_params(self.job).get("include_screen")
        override = raw_inc if isinstance(raw_inc, bool) else None
        enabled, max_images = minutes_visual.should_include_screen(self.store, self.config, include_override=override)
        if not enabled or (self._provider is not None and Capability.IMAGE_IN not in self._provider.capabilities):
            return ()
        return minutes_visual.select_visual_frames(self.store, self.meeting_id, max_images)

    def _select_minutes_visual_thread(self) -> tuple[minutes_visual.VisualFrame, ...]:
        try:
            return self._select_minutes_visual()
        finally:
            self.store.close_thread()

    async def _task_minutes(self) -> None:
        source = minutes_review.version(self.store.summaries.current(self.meeting_id, SummaryKind.MINUTES))
        ctx = self._ctx()
        people = tuple(ctx.candidates)
        window = self._window(strong=True)
        budget = int(WINDOW_SHARE * window) - MAX_OUTPUT[LlmTask.MINUTES]
        sent = series_changes.candidates(self.store, self.meeting_id)
        budget -= estimate_tokens(prompts.minutes.series_block(sent.prompt))
        visual_frames = await asyncio.to_thread(self._select_minutes_visual_thread)
        direct = (estimate_tokens(render_lines(ctx.lines)) + len(visual_frames) * IMAGE_TOKENS_EST) <= budget
        strategy = "direct"
        if direct:
            try:
                mctx = prompts.minutes.MinutesCtx(
                    ctx.meeting_ctx, ctx.lines, people, open_actions=ctx.open_actions, series_context=sent.prompt,
                    memo=ctx.minutes_memo, discarded_actions=ctx.discarded_actions,
                    template_guidance=ctx.template_guidance, images=tuple(f.image for f in visual_frames),
                )
                msgs = self.config.build(LlmTask.MINUTES, mctx)
                comp, call_id = await self._call(LlmTask.MINUTES, msgs, prompts.minutes.schema_for(mctx))
            except RequestTooLargeError:
                direct = False
        if not direct:
            comp, call_id, strategy = await self._minutes_hierarchical(window, visual_frames, sent.prompt)
        with self.store.transaction():
            minutes_review.check_version(self.store, self.meeting_id, source)
            self._store_minutes(dict(comp.data or {}), call_id, strategy, sent)

    async def _minutes_hierarchical(self, window: int, visual_frames: Sequence[minutes_visual.VisualFrame],
                                    series_context: str) -> tuple[Completion, int, str]:
        return await run_minutes_hierarchical(cast("LlmJobRunner", self), self._ctx(), window, BLOCK_SHARE,
                                              MAX_OUTPUT[LlmTask.MINUTES], visual_frames=visual_frames, series_context=series_context)

    def _store_minutes(self, data: dict[str, Any], call_id: int, strategy: str, sent: series_changes.Candidates) -> None:
        proposals = data.pop("series_changes", [])
        ctx = self._ctx()
        for key in ("decisions", "actions", "highlights", "open_points", "next_steps"):
            for item in data.get(key) or []:
                item["segment_ids"] = valid_segment_ids(item.get("segment_ids") or [], ctx.by_id)
        if ctx.open_actions or "resolved_actions" in data:
            resolved = validate_resolved_actions(data.get("resolved_actions"), ctx.open_actions, set(ctx.by_id))
            if resolved:
                data["resolved_actions"] = resolved
            else:
                data.pop("resolved_actions", None)
        people_names = {pid: str(p["name"]) for pid, p in ctx.people.items()}
        md = render_minutes(data, ctx.by_id, ctx.meeting_ctx.output_language, people_names, ctx.marker_notes)
        if ctx.minutes_template != minutes_templates.DEFAULT_TEMPLATE_ID:
            data["_template"] = ctx.minutes_template
        row = SummaryInsert(self.meeting_id, SummaryKind.MINUTES, json.dumps(data, ensure_ascii=False), md, self.config.provider_id,
                            self.config.model_for(True), self.config.version(LlmTask.MINUTES) + ctx.template_version_suffix,
                            self.parent_job_id, call_id, ctx.meeting_ctx.output_language)
        summary_id = self.store.summaries.insert(row)
        ids = self._insert_actions(data, summary_id, ctx)
        series_changes.record(self.store, self.meeting_id, sent, proposals, ids)
        self.store.add_event(self.meeting_id, None, EventType.JOB_STEP,
                             {"job_id": self.job_id, "step": "minutes_done", "strategy": strategy,
                              "decisions": len(data.get("decisions") or []), "actions": len(ids), "summary_id": summary_id,
                              "speakers": self._speakers, "speakers_v": summary_gate.SPEAKERS_V})

    def _insert_actions(self, data: dict[str, Any], summary_id: int, ctx: Context) -> dict[int, int]:
        indices = []
        rows: list[ActionInsert] = []
        for index, a in enumerate(data.get("actions") or []):
            ids = a.get("segment_ids") or []
            pid = a.get("owner_person_id")
            owner = int(pid) if isinstance(pid, int) and int(pid) in ctx.people else match_person(a.get("owner_text"), ctx.people)
            due = str(a.get("due_date")) if a.get("due_date") and DATE_RE.match(str(a.get("due_date"))) else None
            text = str(a.get("text") or "").strip()
            if not text:
                continue
            if a.get("due_text") and not due:
                text = f"{text} (prazo: {a['due_text']})"
            indices.append(index)
            rows.append(ActionInsert(self.meeting_id, summary_id, text, a.get("owner_text") or None, owner, due,
                                     first_time_ms(ids, ctx.by_id), ids[0] if ids else None, self.parent_job_id))
        return dict(zip(indices, self.store.actions.insert_many(rows), strict=True)) if rows else {}

    async def _task_summary(self, kind: SummaryKind, task: LlmTask, module: Any) -> None:
        ctx = self._ctx()
        minutes = self.store.summaries.current(self.meeting_id, SummaryKind.MINUTES)
        if not minutes or not (content := minutes_review.summary_input(self.store, minutes)):
            raise LlmError("ata ausente: gere a ata primeiro")
        source = minutes_review.version(minutes)
        msgs = self.config.build(task, prompts.executive.SummaryCtx(ctx.meeting_ctx, content))
        comp, call_id = await self._call(task, msgs, module.SCHEMA)
        text = str((comp.data or {}).get("text") or "").strip()
        if not text:
            raise LlmError(f"{task}: resposta vazia")
        row = SummaryInsert(self.meeting_id, kind, json.dumps(comp.data, ensure_ascii=False), text,
                            self.config.provider_id, comp.model, self.config.version(task), self.parent_job_id,
                            call_id, ctx.meeting_ctx.output_language)
        with self.store.transaction():
            minutes_review.check_version(self.store, self.meeting_id, source)
            sid = self.store.summaries.insert(row)
            self.store.meetings.add_revision("summary", sid, "minutes_source", None, source, "llm")

    async def _task_executive(self) -> None:
        await self._task_summary(SummaryKind.EXECUTIVE, LlmTask.EXECUTIVE, prompts.executive)

    async def _task_pre_summary(self) -> None:
        await self._task_summary(SummaryKind.PRE_SUMMARY, LlmTask.PRE_SUMMARY, prompts.pre_summary)

    async def _task_title(self) -> None:
        ctx = self._ctx()
        pre = self.store.summaries.current(self.meeting_id, SummaryKind.PRE_SUMMARY)
        summary = str(pre.get("text_llm") or "") if pre else ""
        if not summary:
            minutes = self.store.summaries.current(self.meeting_id, SummaryKind.MINUTES)
            try:
                summary = str(json.loads(minutes.get("data_json") or "{}").get("context") or "") if minutes else ""
            except ValueError:
                summary = ""
        opening = not summary
        summary = summary or render_lines(prompts.title.opening(ctx.lines))
        msgs = self.config.build(LlmTask.TITLE, prompts.title.TitleCtx(
            ctx.meeting_ctx, summary, opening, memo=ctx.minutes_memo, examples=ctx.title_examples,
        ))
        comp, _ = await self._call(LlmTask.TITLE, msgs, prompts.title.SCHEMA)
        title = str((comp.data or {}).get("title") or "").strip().strip('"').rstrip(".")
        if not title:
            raise LlmError("título vazio")
        self.store.meetings.set_title_llm(self.meeting_id, title[:80])

    async def _task_revise(self) -> None:
        ctx = self._ctx()
        todo = [ln for ln in ctx.raw_lines if ln.text.strip()]
        done_ids = {int(s["id"]) for s in ctx.segments if s.get("text_llm")}
        targets = [ln for ln in todo if ln.segment_id not in done_ids]
        if not targets:
            return
        index = {ln.segment_id: i for i, ln in enumerate(todo)}
        blocks = [targets[i:i + REVISE_BLOCK] for i in range(0, len(targets), REVISE_BLOCK)]
        results: dict[int, list[tuple[int, str]]] = {}

        async def one(bi: int, block: list[Line]) -> None:
            if self.store.jobs.cancel_requested(self.job_id):
                results[bi] = []
                return
            first, last = index[block[0].segment_id], index[block[-1].segment_id]
            before = todo[max(0, first - REVISE_CONTEXT):first]
            after = todo[last + 1:last + 1 + REVISE_CONTEXT]
            try:
                msgs = self.config.build(LlmTask.REVISE, prompts.revise.ReviseCtx(ctx.meeting_ctx, before, block, after))
                called = await self._call_if_active(LlmTask.REVISE, msgs, prompts.revise.SCHEMA)
            except LlmError as e:
                results[bi] = []
                errors.append(e)
                return
            if called is None:
                results[bi] = []
                return
            comp, _ = called
            allowed = {ln.segment_id: ln.text for ln in block}
            accepted = [(sid, str(r["text"]).strip()) for r in (comp.data or {}).get("revisions") or []
                        if isinstance((sid := r.get("segment_id")), int) and sid in allowed
                        and accept_revision(allowed[sid], str(r.get("text") or ""))]
            if accepted:
                self.store.segments.set_text_llm(self.meeting_id, self.parent_job_id, accepted)
            results[bi] = accepted

        errors: list[LlmError] = []
        async with asyncio.TaskGroup() as tg:
            for bi, block in enumerate(blocks):
                tg.create_task(one(bi, block))
        if errors:
            raise errors[0]
        self.store.add_event(self.meeting_id, None, EventType.JOB_STEP,
                             {"job_id": self.job_id, "step": "revise_done", "blocks": len(blocks),
                              "revised": sum(len(v) for v in results.values())})
