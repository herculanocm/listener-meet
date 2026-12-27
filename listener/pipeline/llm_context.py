"""Constantes, `Context`, enfileiramento, estimativas e utilidades puras da camada de jobs `llm` (extraído de
`llm_steps.py` na F6.19 para manter todos os módulos `<= 400` L; tudo reexportado em `llm_steps.py`)."""
from __future__ import annotations

import difflib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..config.defaults import SPECS
from ..config.language import meeting_language, output_code
from ..llm import feedback_learn, minutes_templates, redact
from ..llm.base import LlmError, ProviderUnavailableError
from ..llm.costs import IMAGE_TOKENS_EST, Price, estimate_cost, estimate_tokens, price_for
from ..llm.jobconfig import LlmJobConfig
from ..llm.prompts.common import Line, Marker, MeetingCtx, Person, render_lines
from ..llm.schema import schema_hash
from ..llm.types import TASK_CLASS, TASK_REASONING, Completion, LlmTask, Message, ModelClass, Request
from ..log import get_logger
from ..model import ClusterStatus, JobKind, JobStatus, JobStep, LlmCallStatus
from ..store import Store, series_changes
from ..store.jobs import JobRow
from ..store.llm_calls import LlmCallInsert
from ..store.segments import ClusterRow, SegmentRow, role_of
from . import cooccurrence, minutes_visual
from .action_reconcile import OpenActionRef, load_open_actions
from .llm_outcome import TaskOutcome
from .voices import numbering, speaker_of

log = get_logger("pipeline.llm")

STEP_TASK: dict[JobStep, LlmTask] = {JobStep.IDENTIFY: LlmTask.IDENTIFY, JobStep.MINUTES: LlmTask.MINUTES,
                                     JobStep.EXECUTIVE: LlmTask.EXECUTIVE, JobStep.PRE_SUMMARY: LlmTask.PRE_SUMMARY,
                                     JobStep.TITLE: LlmTask.TITLE, JobStep.REVISE: LlmTask.REVISE, JobStep.TEST: LlmTask.TEST}
TASK_ORDER: tuple[JobStep, ...] = (JobStep.TEST, JobStep.IDENTIFY, JobStep.MINUTES, JobStep.EXECUTIVE, JobStep.PRE_SUMMARY, JobStep.TITLE,
                                   JobStep.REVISE)
PARALLEL: tuple[JobStep, ...] = (JobStep.EXECUTIVE, JobStep.PRE_SUMMARY, JobStep.TITLE)        # juntas, depois da ata
FIRST_GROUP: tuple[JobStep, ...] = (JobStep.IDENTIFY, JobStep.REVISE, JobStep.TITLE)
OPTIONAL: frozenset[JobStep] = frozenset({JobStep.EXECUTIVE, JobStep.REVISE})           # P5: automáticas só até o alerta de custo
TASKS_AFTER_MEETING: tuple[JobStep, ...] = (JobStep.IDENTIFY, JobStep.TITLE, JobStep.REVISE)   # F5.6 (A-05): o núcleo
TASKS_AFTER_REPROCESS: tuple[JobStep, ...] = (JobStep.IDENTIFY, JobStep.REVISE)         # P7: ata antiga fica, com aviso
REQUEST_ONLY: frozenset[JobStep] = frozenset({JobStep.MINUTES, JobStep.EXECUTIVE, JobStep.PRE_SUMMARY})   # F5.6: só a pedido
STALE_TRANSCRIPT = "a transcrição mudou ou está vazia: gere de novo pela revisão"
NO_PROVIDER = "sem provedor de IA com chave: ata não gerada (Configurações, Chaves de acesso)"
NO_SPEECH = "a reunião não tem falas: nada para a IA"
PENDING = (str(ClusterStatus.AMBIGUOUS), str(ClusterStatus.UNNAMED))
WINDOW_SHARE = 0.6
BLOCK_SHARE = 0.4
IDENTIFY_NEIGHBOURS = 3
REVISE_BLOCK = 60
REVISE_CONTEXT = 5
SIM_MIN, SIM_MIN_SHORT, SHORT_CHARS = 0.6, 0.4, 20
MAX_OUTPUT: dict[LlmTask, int] = {LlmTask.IDENTIFY: 2048, LlmTask.MINUTES: 8192, LlmTask.EXECUTIVE: 1024, LlmTask.PRE_SUMMARY: 512,
                                  LlmTask.TITLE: 128, LlmTask.REVISE: 8192, LlmTask.TEST: 64}
ESTIMATE: dict[JobStep, tuple[float, int, int]] = {JobStep.IDENTIFY: (1.0, 800, 1200), JobStep.MINUTES: (1.0, 600, 4000),
                                                   JobStep.EXECUTIVE: (0.0, 3000, 500), JobStep.PRE_SUMMARY: (0.0, 3000, 200),
                                                   JobStep.TITLE: (0.0, 400, 40), JobStep.REVISE: (1.3, 300, 0),
                                                   JobStep.TEST: (0.0, 50, 10)}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STOPWORDS = {"pt": {"de", "que", "não", "nao", "para", "com", "uma", "isso", "está", "esta", "mas", "ele", "ela", "você", "voce"},
             "en": {"the", "and", "that", "with", "this", "have", "for", "not", "you", "are", "was", "but"},
             "es": {"que", "los", "las", "pero", "una", "está", "esta", "con", "por", "para", "usted", "muy"}}


@dataclass(frozen=True, slots=True)
class Context:
    meeting: dict[str, Any]
    meeting_ctx: MeetingCtx
    segments: tuple[SegmentRow, ...]
    clusters: tuple[ClusterRow, ...]
    people: dict[int, dict[str, Any]]
    lines: tuple[Line, ...]
    identify_lines: tuple[Line, ...]            # F5.5 (A-14): as mesmas, com o rótulo interno na voz pendente
    by_id: dict[int, tuple[str, int]]           # segment_id -> (texto, t_start_ms)
    candidates: tuple[Person, ...]
    marker_notes: dict[int, str]
    raw_lines: tuple[Line, ...] = ()            # F5.28: texto bruto do Whisper só para `_task_revise`
    open_actions: tuple[OpenActionRef, ...] = ()  # F6.1 (U-193): ações abertas anteriores dos participantes
    minutes_memo: str | None = None             # F6.2: memorando de estilo da ata (`minutes.memo`)
    discarded_actions: tuple[str, ...] = ()     # F6.2: anti-padrões de ações descartadas pelo usuário
    title_examples: tuple[tuple[str, str], ...] = ()  # F6.2: exemplos recentes (title_llm, title) editados
    minutes_template: str = "padrao"            # F6.10: modelo de ata escolhido
    template_guidance: str = ""                 # F6.10: orientação do modelo resolvido
    template_version_suffix: str = ""           # F6.10: sufixo `+tpl:<id>` na prompt_version


def job_params(job: JobRow) -> dict[str, Any]:
    try:
        data = json.loads(job.get("params_json") or "{}")
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def tasks_of(job: JobRow) -> list[JobStep]:
    out: list[JobStep] = []
    for t in job_params(job).get("tasks") or []:
        try:
            out.append(JobStep(str(t)))
        except ValueError:
            log.warning("job %s: tarefa desconhecida %r ignorada", job.get("id"), t)
    return out


def validate_llm_job(store: Store, meeting_id: int, job: JobRow, cur_cfg: LlmJobConfig) -> tuple[list[JobStep], bool, int, LlmJobConfig]:
    params = job_params(job)
    tasks = [t for t in TASK_ORDER if t in tasks_of(job)]
    auto = bool(params.get("auto"))
    parent = params.get("parent_job_id")
    if parent is None:
        parent = store.segments.current_job_id(meeting_id)
    if any(t != JobStep.TEST for t in tasks):
        if parent is None:
            raise ProviderUnavailableError("a reunião ainda não foi processada: sem transcrição para a IA")
        if (int(parent) != store.segments.current_job_id(meeting_id)
                or not store.segments.count_segments(meeting_id, int(parent), with_text=True)):
            raise LlmError(STALE_TRANSCRIPT, permanent=True)
    cfg = cur_cfg
    if not cfg.ready:
        cfg = LlmJobConfig.for_job(store, job, tasks)
    if not cfg.ready:
        cfg = LlmJobConfig.from_store(store)
    if not cfg.ready:
        raise ProviderUnavailableError("nenhum provedor de IA ativo com modelo: escolha um nas Configurações (LLM)")
    if not tasks:
        raise ProviderUnavailableError("job llm sem tarefas")
    return tasks, auto, int(parent or 0), cfg


def insert_call_error(store: Store, meeting_id: int, parent_job_id: int, cfg: LlmJobConfig, task: LlmTask,
                      model: str, version: str, digest: str | None, latency: int, err: BaseException,
                      strategy: str, payload_req: list[dict[str, Any]] | None) -> None:
    store.llm_calls.insert(
        LlmCallInsert(meeting_id, parent_job_id, str(task), cfg.provider_id, model, version, digest,
                      0, 0, 0, 0, None, latency, LlmCallStatus.ERROR, redact.GLOBAL.redact(str(err)),
                      strategy, payload_req, None),
        store_payloads=cfg.store_payloads,
    )


def insert_call_ok(store: Store, meeting_id: int, parent_job_id: int, cfg: LlmJobConfig, task: LlmTask,
                   model: str, version: str, digest: str | None, comp: Completion, cost: float | None,
                   strategy: str, payload_req: list[dict[str, Any]] | None) -> int:
    payload_resp = ({"text": comp.text, "data": comp.data, "finish": comp.finish, "raw_id": comp.raw_id}
                    if cfg.store_payloads else None)
    u = comp.usage
    return store.llm_calls.insert(
        LlmCallInsert(meeting_id, parent_job_id, str(task), cfg.provider_id, comp.model or model, version, digest,
                      u.input_tokens, u.output_tokens, u.cached_tokens, u.audio_tokens, cost, comp.latency_ms,
                      LlmCallStatus.OK, None, strategy, payload_req, payload_resp),
        store_payloads=cfg.store_payloads,
    )


def run_post_llm_hooks(store: Store, meeting_id: int, job_id: int, outcomes: Mapping[JobStep, TaskOutcome],
                       provider_override: Any) -> None:
    if any(o.ok and not o.skipped and o.step != JobStep.TEST for o in outcomes.values()):
        try:
            from ..rag.index import enqueue_index

            enqueue_index(store, meeting_id, "llm")
        except Exception as e:
            log.warning("job llm %s: não enfileirei o índice da busca: %s", job_id, e)
    if JobStep.MINUTES not in outcomes or not outcomes[JobStep.MINUTES].ok or store.jobs.cancel_requested(job_id):
        return
    try:
        if feedback_learn.minutes_memo_due(store):
            feedback_learn.run_minutes_memo(store, provider=provider_override)
    except Exception as e:
        log.debug("job llm %s: atualização de minutes.memo ignorada (%s)", job_id, type(e).__name__)


def format_partial_failure(names: list[str], failed: list[TaskOutcome]) -> tuple[str, bool]:
    first = failed[0].error or "falha"
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " e " + names[-1]
    msg = redact.GLOBAL.redact(f"{joined} falhou: {first}" if len(names) == 1 else f"{joined} falharam: {first}")
    return msg, all(o.permanent for o in failed)


def prepare_call_request(
    config: LlmJobConfig, ctx: Context | None, task: LlmTask,
    messages: tuple[Message, ...], schema: dict[str, Any] | None, *, cache_prefix: bool,
) -> tuple[Request, str, str, str | None, list[dict[str, Any]] | None]:
    strong = TASK_CLASS[task] == ModelClass.STRONG
    model = config.model_for(strong)
    req = Request(task, model, messages, schema, temperature=0.2, max_output_tokens=MAX_OUTPUT.get(task, 4096),
                  reasoning=TASK_REASONING[task], timeout_s=240.0 if strong else 120.0, cache_prefix=cache_prefix)
    payload_req = ([{"role": str(m.role), "text": m.text, "audio": [a.label for a in m.audio],
                     **({"images": [img.describe() for img in m.images]} if m.images else {})} for m in messages]
                   if config.store_payloads else None)
    tpl_sfx = ctx.template_version_suffix if task == LlmTask.MINUTES and ctx is not None else ""
    version = config.version(task) + tpl_sfx
    digest = schema_hash(schema) if schema else None
    return req, model, version, digest, payload_req


def auto_skip_reason(store: Store, meeting_id: int, parent_job_id: int) -> str | None:
    if not store.get(SPECS["llm.auto_tasks"]):
        return None
    if store.segments.count_segments(meeting_id, parent_job_id, with_text=True) == 0:
        return NO_SPEECH
    if store.providers.active_with_key("llm") is None:
        return NO_PROVIDER
    return None


def auto_tasks_for(store: Store, meeting_id: int, kind: JobKind | str) -> list[JobStep]:
    if str(kind) != JobKind.REPROCESS:
        return list(TASKS_AFTER_MEETING)
    title = set() if (store.get_meeting(meeting_id) or {}).get("title_llm") else {JobStep.TITLE}
    return [t for t in TASK_ORDER if t in TASKS_AFTER_REPROCESS or t in title]


def cancel_stale_llm_jobs(store: Store, meeting_id: int, parent_job_id: int) -> set[JobStep]:
    cancelled: list[int] = []
    manual: set[JobStep] = set()
    for job in store.jobs.for_meeting(meeting_id):
        if str(job.get("kind")) != JobKind.LLM or str(job["status"]) != JobStatus.PENDING:
            continue
        params = job_params(job)
        parent = params.get("parent_job_id")
        if parent is not None and int(parent) != parent_job_id and store.jobs.request_cancel(int(job["id"])) == JobStatus.CANCELLED:
            cancelled.append(int(job["id"]))
            if not params.get("auto"):
                manual |= set(tasks_of(job)) - {JobStep.TEST}
    if cancelled:
        log.info("reunião %s: job(s) llm %s cancelado(s): feitos para uma transcrição anterior", meeting_id, cancelled)
    return manual


def llm_config_snapshot(store: Store) -> str:
    return LlmJobConfig.from_store(store).claim_json()


def series_tokens(store: Store, mid: int, tasks: Sequence[JobStep]) -> int:
    from ..llm.prompts.minutes import series_block

    return estimate_tokens(series_block(series_changes.candidates(store, mid).prompt)) if JobStep.MINUTES in tasks else 0


def estimate_steps(tokens: int, steps: Iterable[JobStep], price_of: Callable[[bool], Price | None],
                   *, minutes_images: int = 0, history: int = 0) -> dict[JobStep, float | None]:
    """Custo estimado de cada tarefa pelos tokens da transcrição (R-5; `price_of(forte)` dá o preço do modelo da classe)."""
    out: dict[JobStep, float | None] = {}
    for step in steps:
        factor, fixed, out_tokens = ESTIMATE[step]
        strong = TASK_CLASS[STEP_TASK[step]] == ModelClass.STRONG
        if step == JobStep.REVISE:
            out_tokens = int(tokens * 0.9)
        extra = max(0, int(minutes_images)) * IMAGE_TOKENS_EST + history if step == JobStep.MINUTES else 0
        out[step] = estimate_cost(int(tokens * factor) + fixed + extra, out_tokens, price_of(strong))
    return out


def neighbourhood(lines: Sequence[Line], labels: set[str], radius: int = IDENTIFY_NEIGHBOURS) -> tuple[Line, ...]:
    keep: set[int] = set()
    for i, ln in enumerate(lines):
        if ln.label in labels or ln.speaker in labels:
            keep.update(range(max(0, i - radius), min(len(lines), i + radius + 1)))
    return tuple(lines[i] for i in sorted(keep))


def _language_of(text: str) -> str | None:
    words = set(re.findall(r"\w+", text.casefold()))
    scores = {lang: len(words & sw) for lang, sw in STOPWORDS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] else None


def accept_revision(old: str, new: str) -> bool:
    new = (new or "").strip()
    if not new or new == old:
        return False
    ratio = difflib.SequenceMatcher(None, old, new).ratio()
    if ratio < (SIM_MIN_SHORT if len(old) < SHORT_CHARS else SIM_MIN):
        return False
    if sum(c.isdigit() for c in old) != sum(c.isdigit() for c in new):
        return False
    lo, ln = _language_of(old), _language_of(new)
    return not (lo and ln and lo != ln)


def match_person(name: str | None, people: dict[int, dict[str, Any]]) -> int | None:
    if not name:
        return None
    key = name.strip().casefold()
    if not key:
        return None
    exact = [pid for pid, p in people.items() if str(p.get("name") or "").casefold() == key]
    if len(exact) == 1:
        return exact[0]
    first = [pid for pid, p in people.items() if str(p.get("name") or "").casefold().split(" ")[0] == key.split(" ")[0]]
    return first[0] if len(first) == 1 else None


def _expected_people(meeting: Mapping[str, Any], people: Mapping[int, Mapping[str, Any]]) -> list[Person]:
    out: list[Person] = []
    try:
        for pid in json.loads(str(meeting.get("expected_people_json") or "[]")):
            if int(pid) in people:
                p = people[int(pid)]
                out.append(Person(int(pid), str(p["name"]), str(p.get("role") or ""), str(p.get("company") or "")))
    except (ValueError, TypeError):
        pass
    return out


def _learning_signals(store: Store) -> tuple[str | None, tuple[str, ...], tuple[tuple[str, str], ...]]:
    if not bool(store.get(SPECS["minutes.learn"])):
        return None, (), ()
    memo = str(store.get(SPECS["minutes.memo"]) or "").strip() or None
    return memo, feedback_learn.recent_discarded_actions(store), feedback_learn.recent_title_examples(store)


def build_context(store: Store, meeting_id: int, parent_job_id: int) -> Context:
    """O contexto que toda tarefa da LLM lê; o idioma das saídas é o da reunião (F5.3 A-02, pergunta 7)."""
    meeting: dict[str, Any] = dict(store.get_meeting(meeting_id) or {})
    segments = tuple(store.segments.list_segments(meeting_id, parent_job_id))
    clusters = tuple(store.segments.list_clusters(meeting_id, parent_job_id))
    by_cluster = {int(c["id"]): c for c in clusters}
    people = {int(p["id"]): dict(p) for p in store.people.list_people()}
    me, names = store.get_me(), numbering(clusters, parent_job_id, segments)
    lines, raw_lines, identify = [], [], []
    by_id: dict[int, tuple[str, int]] = {}
    speakers: dict[int, Person] = {}
    for s in segments:
        raw_text, text = str(s.get("text") or ""), str(s.get("text_llm") or s.get("text") or "")
        cid = s.get("cluster_id")
        crow = by_cluster.get(int(cid)) if cid is not None else None
        label = str(crow["cluster"]) if crow is not None else None
        who, speaker = speaker_of(s, by_cluster, people, names)
        if who is None and crow is None and s.get("channel") == "L" and me is not None:
            who = dict(me)
        if who is not None:
            role = role_of(s, who)
            speaker = str(who["name"]) + (f" ({role})" if role else "")
            speakers.setdefault(int(who["id"]), Person(int(who["id"]), str(who["name"]), role, str(who.get("company") or "")))
        line = Line(int(s["id"]), int(s["t_start_ms"]), speaker, text, label)
        lines.append(line)
        raw_lines.append(Line(line.segment_id, line.t_start_ms, speaker, raw_text, label))
        pending = who is None and crow is not None and str(crow["status"]) in PENDING
        identify.append(Line(line.segment_id, line.t_start_ms, str(label), text, label) if pending else line)
        by_id[int(s["id"])] = (text, int(s["t_start_ms"]))
    expected = _expected_people(meeting, people)
    markers = tuple(Marker(int(m["id"]), int(m["t_ms"]), str(m.get("note") or "")) for m in store.list_markers(meeting_id))
    title, participants = meeting.get("title") or meeting.get("title_llm"), meeting.get("expected_participants")
    ctx = MeetingCtx(str(title) if title else None, str(meeting.get("started_at") or "")[:10],
                     str(participants) if participants else None, tuple(expected), markers,
                     output_code(meeting_language(store, meeting)), str(meeting.get("glossary") or ""), tuple(speakers.values()))
    all_cands = [Person(pid, str(p["name"]), str(p.get("role") or ""), str(p.get("company") or "")) for pid, p in people.items()]
    anchor_ids = set(speakers) | {p.id for p in expected}
    series_id = int(meeting["series_id"]) if meeting.get("series_id") is not None else None
    ranked, _ = cooccurrence.rank_candidates(store, all_cands, anchor_ids, get_id=lambda p: p.id, get_name=lambda p: p.name,
                                             exclude_meeting_id=meeting_id, series_id=series_id)
    minutes_memo, discarded, title_ex = _learning_signals(store)
    tpl = minutes_templates.resolve_for_meeting(store, meeting)
    return Context(meeting, ctx, segments, clusters, people, tuple(lines), tuple(identify), by_id, tuple(ranked),
                   {m.id: m.note for m in markers}, tuple(raw_lines),
                   load_open_actions(store, meeting_id, anchor_ids, series_id=series_id), minutes_memo, discarded, title_ex,
                   tpl.id, tpl.guidance, tpl.version_suffix)


def estimate_meeting_usd(store: Store, meeting_id: int, steps: Sequence[JobStep] = TASKS_AFTER_MEETING) -> float | None:
    cfg = LlmJobConfig.from_store(store)
    parent = store.segments.current_job_id(meeting_id)
    if not cfg.ready or parent is None:
        return None
    tokens = estimate_tokens(render_lines(build_context(store, meeting_id, parent).lines))
    prices = store.providers.list_prices(cfg.provider_kind or None)
    img_n = minutes_visual.estimate_visual_count(store, meeting_id, cfg) if JobStep.MINUTES in steps else 0
    per_task = estimate_steps(tokens, steps, lambda strong: price_for(prices, cfg.provider_kind, cfg.model_for(strong)),
                              minutes_images=img_n, history=series_tokens(store, meeting_id, steps))
    if any(est is None for est in per_task.values()):
        return None
    return round(sum(est or 0.0 for est in per_task.values()), 4)
