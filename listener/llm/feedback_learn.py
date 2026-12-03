"""F6.2 (D-124, U-195): motor de aprendizado de estilo e glossário a partir de edições humanas em atas, ações descartadas
e títulos alterados. Sem migração de esquema (lê `summaries`, `meetings`, `action_items` e `revisions` na v12). Nenhum
termo entra no glossário sem ação explícita do usuário (CP3). Log só com contagens e custo, nunca com texto ou nomes."""
from __future__ import annotations

import asyncio
import difflib
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from ..config.defaults import SPECS
from ..config.language import default_language
from ..log import get_logger
from ..model import ActionStatus, LlmCallStatus, SummaryKind
from ..store.llm_calls import LlmCallInsert
from . import prompts, redact
from .aio import run_async
from .base import OFF_SCHEMA, LlmError, LLMProvider, classify_exception
from .costs import cost_usd, fmt_usd, price_for
from .jobconfig import LlmJobConfig
from .prompts.minutes_memo import MAX_MEMO, MinutesMemoCtx
from .registry import RetryingProvider, build_provider
from .schema import SchemaError, parse_json_text, schema_hash, validate
from .types import TASK_REASONING, Completion, LlmTask, Request, Usage

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("llm.feedback")

TIMEOUT_S = 30.0
POLL_S = 0.2
NO_PROVIDER = "sem provedor de IA com chave (Configurações, Chaves de acesso)"
CANCELLED = "cancelado"


class Outcome(StrEnum):
    DONE = "done"
    NO_PROVIDER = "no_provider"
    BUDGET = "budget"
    ERROR = "error"
    CANCELLED = "cancelled"
    GONE = "gone"


MINUTES_MEMO_MIN_EDITS = 3
MINUTES_MEMO_MAX_ITEMS = 12
MINUTES_MEMO_OUTPUT_TOKENS = 400
MAX_DIFF_SNIPPET = 300

_TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ][0-9A-Za-zÀ-ÖØ-öø-ÿ._/-]*")
_STOPWORDS = frozenset({
    "a", "as", "o", "os", "um", "uma", "uns", "umas", "de", "do", "da", "dos", "das", "em", "no", "na", "nos", "nas",
    "por", "pelo", "pela", "pelos", "pelas", "para", "com", "sem", "sob", "sobre", "entre", "até", "após", "antes",
    "depois", "durante", "contra", "desde", "que", "quem", "qual", "quais", "como", "quando", "onde", "porque", "pois",
    "mas", "porém", "contudo", "todavia", "então", "assim", "também", "ainda", "já", "não", "nao", "sim", "mais", "menos",
    "muito", "pouco", "todo", "toda", "todos", "todas", "outro", "outra", "outros", "outras", "mesmo", "mesma", "cada",
    "este", "esta", "estes", "estas", "esse", "essa", "esses", "essas", "aquele", "aquela", "isso", "isto", "aquilo",
    "seu", "sua", "seus", "suas", "nosso", "nossa", "nossos", "nossas", "meu", "minha", "ele", "ela", "eles", "elas",
    "você", "vocês", "nós", "ser", "estar", "ter", "haver", "fazer", "foi", "eram", "será", "está", "estão", "tem", "têm",
    "reunião", "reuniao", "ata", "ação", "acao", "ações", "acoes", "decisão", "decisao", "decisões", "decisoes",
    "contexto", "destaques", "pendências", "pendencias", "próximos", "proximos", "passos", "item", "itens", "ponto",
    "pontos", "hoje", "ontem", "amanhã", "amanha", "semana", "mês", "mes", "ano", "segunda", "terça", "terca", "quarta",
    "quinta", "sexta", "sábado", "sabado", "domingo", "the", "and", "for", "with", "from", "that", "this", "meeting",
    "action", "actions", "summary", "notes", "next", "steps",
})


@dataclass(frozen=True, slots=True)
class TermSuggestion:
    term: str
    replaced: str
    count: int


@dataclass(frozen=True, slots=True)
class MinutesMemoResult:
    outcome: Outcome
    memo: str | None = None
    edits_used: int = 0
    call_id: int | None = None
    cost_usd: float | None = None
    error: str | None = None


def _split_glossary(raw: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;\n]+", raw or "") if part.strip()]


def _tokens(text: str) -> list[str]:
    out: list[str] = []
    for raw in _TOKEN_RE.findall(text):
        tok = raw.strip("._/-")
        if tok:
            out.append(tok)
    return out


def _is_acronym_or_camel(token: str) -> bool:
    letters = [ch for ch in token if ch.isalpha()]
    if len(letters) >= 2 and all(ch.isupper() for ch in letters):
        return True
    return len(token) >= 2 and any(ch.isupper() for ch in token[1:]) and any(ch.islower() for ch in token)


def _has_tech_shape(token: str) -> bool:
    has_letter = any(ch.isalpha() for ch in token)
    return has_letter and (any(ch.isdigit() for ch in token) or any(sep in token for sep in ("-", "/", ".")))


def _is_term_candidate(old: str, new: str, existing: set[str]) -> bool:
    low = new.casefold()
    if len(new) < 2 or not any(ch.isalpha() for ch in new) or low in _STOPWORDS or low in existing:
        return False
    if low == old.casefold():
        return new != old and _is_acronym_or_camel(new)
    return _is_acronym_or_camel(new) or _has_tech_shape(new) or new[0].isupper()


def _diff_pairs(before: str, after: str) -> list[tuple[str, str]]:
    a, b = _tokens(before), _tokens(after)
    pairs: list[tuple[str, str]] = []
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "replace":
            continue
        la, lb = i2 - i1, j2 - j1
        if la == lb and la <= 4:
            pairs.extend(zip(a[i1:i2], b[j1:j2], strict=True))
        elif lb == 1 and 1 <= la <= 3:
            pairs.append((" ".join(a[i1:i2]), b[j1]))
    return pairs


def extract_corrected_terms(store: Store, *, limit: int = 15) -> list[TermSuggestion]:
    """Compara atas editadas e títulos alterados para sugerir termos/siglas fora de `pipeline.glossary` (CP3)."""
    if limit <= 0:
        return []
    existing = {t.casefold() for t in _split_glossary(str(store.get(SPECS["pipeline.glossary"])))}
    sources = [
        (str(r["text_llm"]), str(r["text_edited"]))
        for r in store.core.q(
            "SELECT text_llm, text_edited FROM summaries "
            "WHERE kind = ? AND text_llm IS NOT NULL AND text_edited IS NOT NULL AND text_edited != text_llm "
            "ORDER BY id DESC LIMIT 100",
            (str(SummaryKind.MINUTES),),
        )
    ]
    sources.extend(
        (str(r["title_llm"]), str(r["title"]))
        for r in store.core.q(
            "SELECT title_llm, title FROM meetings "
            "WHERE title_llm IS NOT NULL AND title IS NOT NULL AND title != title_llm "
            "ORDER BY id DESC LIMIT 100",
        )
    )
    totals: Counter[str] = Counter()
    forms: dict[str, Counter[str]] = defaultdict(Counter)
    replaced_by: dict[str, Counter[str]] = defaultdict(Counter)
    for before, after in sources:
        for old, new in _diff_pairs(before, after):
            if not _is_term_candidate(old, new, existing):
                continue
            key = new.casefold()
            totals[key] += 1
            forms[key][new] += 1
            replaced_by[key][old] += 1
    out: list[TermSuggestion] = []
    for key, count in totals.items():
        term = forms[key].most_common(1)[0][0]
        replaced = replaced_by[key].most_common(1)[0][0]
        out.append(TermSuggestion(term, replaced, count))
    out.sort(key=lambda item: (-item.count, -int(_is_acronym_or_camel(item.term)), item.term.casefold()))
    return out[:limit]


def promote_glossary_term(store: Store, term: str) -> bool:
    """Adiciona `term` a `pipeline.glossary` de forma idempotente (só por ação explícita do usuário, CP3)."""
    clean = term.strip().strip(",;")
    if not clean:
        return False
    existing = _split_glossary(str(store.get(SPECS["pipeline.glossary"])))
    if clean.casefold() in {t.casefold() for t in existing}:
        return False
    existing.append(clean)
    store.set_setting("pipeline.glossary", ", ".join(existing))
    log.info("glossário atualizado pelo usuário (%d termo(s))", len(existing))
    return True


def recent_title_examples(store: Store, *, limit: int = 5) -> tuple[tuple[str, str], ...]:
    """Pares recentes `(title_llm, title)` editados pelo usuário onde o título difere da sugestão da LLM."""
    if limit <= 0:
        return ()
    rows = store.core.q(
        "SELECT title_llm, title FROM meetings "
        "WHERE title IS NOT NULL AND TRIM(title) != '' "
        "AND title_llm IS NOT NULL AND TRIM(title_llm) != '' "
        "AND TRIM(title) != TRIM(title_llm) "
        "ORDER BY id DESC LIMIT ?",
        (int(limit),),
    )
    return tuple((str(r["title_llm"]).strip(), str(r["title"]).strip()) for r in rows)


def recent_discarded_actions(store: Store, *, limit: int = 8) -> tuple[str, ...]:
    """Textos distintos recentes de `action_items` descartadas, para uso como anti-padrões na geração da ata."""
    if limit <= 0:
        return ()
    rows = store.core.q(
        "SELECT text FROM action_items WHERE status = ? AND text IS NOT NULL AND TRIM(text) != '' "
        "ORDER BY id DESC LIMIT ?",
        (str(ActionStatus.DISCARDED), int(limit) * 4),
    )
    seen: set[str] = set()
    out: list[str] = []
    for r in rows:
        text = str(r["text"]).strip()
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return tuple(out)


def count_edits_since(store: Store, since: str) -> int:
    """Conta edições de ata, descartes de ação e edições de título em `revisions` após `since` (ou todas se vazio)."""
    sql = (
        "SELECT COUNT(*) AS n FROM revisions WHERE ("
        "(entity = 'summary' AND field = 'text_edited') "
        "OR (entity = 'action_item' AND field = 'status' AND after = ?) "
        "OR (entity = 'meeting' AND field = 'title'))"
    )
    cutoff = (since or "").strip()
    params: tuple[Any, ...] = (str(ActionStatus.DISCARDED), cutoff) if cutoff else (str(ActionStatus.DISCARDED),)
    if cutoff:
        sql += " AND created_at > ?"
    rows = store.core.q(sql, params)
    return int(rows[0]["n"]) if rows else 0


def minutes_memo_due(store: Store) -> bool:
    """True quando `minutes.learn` está ligado e há pelo menos `MINUTES_MEMO_MIN_EDITS` edições desde `minutes.memo_at`."""
    if not bool(store.get(SPECS["minutes.learn"])):
        return False
    return count_edits_since(store, str(store.get(SPECS["minutes.memo_at"]))) >= MINUTES_MEMO_MIN_EDITS


def _compact_diff(before: str, after: str) -> tuple[str, str]:
    a_lines = [ln.strip() for ln in before.splitlines() if ln.strip()]
    b_lines = [ln.strip() for ln in after.splitlines() if ln.strip()]
    old_parts: list[str] = []
    new_parts: list[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a_lines, b_lines, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if i1 < i2:
            old_parts.append(" / ".join(a_lines[i1:i2]))
        if j1 < j2:
            new_parts.append(" / ".join(b_lines[j1:j2]))
    b_out = (" | ".join(old_parts) or before.strip())[:MAX_DIFF_SNIPPET]
    a_out = (" | ".join(new_parts) or after.strip())[:MAX_DIFF_SNIPPET]
    return b_out, a_out


def _recent_edited_minutes(store: Store, *, limit: int = MINUTES_MEMO_MAX_ITEMS) -> tuple[tuple[str, str], ...]:
    rows = store.core.q(
        "SELECT text_llm, text_edited FROM summaries "
        "WHERE kind = ? AND text_llm IS NOT NULL AND text_edited IS NOT NULL AND text_edited != text_llm "
        "ORDER BY id DESC LIMIT ?",
        (str(SummaryKind.MINUTES), int(limit)),
    )
    return tuple(_compact_diff(str(r["text_llm"]), str(r["text_edited"])) for r in rows)


async def _call_memo(store: Store, cfg: LlmJobConfig, req: Request, provider: LLMProvider | None,
                     stopped: Callable[[], bool]) -> tuple[Completion | None, LlmError | None, bool]:
    p: LLMProvider | None = provider
    try:
        if p is None:
            p = RetryingProvider(build_provider(store, cfg.provider_id, retrying=False)[0], attempts=1)
        call = asyncio.ensure_future(p.complete(req))
        while True:
            done, _pending = await asyncio.wait({call}, timeout=POLL_S)
            if done:
                return call.result(), None, False
            if stopped():
                call.cancel()
                with suppress(BaseException):
                    await call
                return None, None, True
    except Exception as e:
        return None, classify_exception(e), False
    finally:
        if provider is None and p is not None:
            with suppress(Exception):
                await p.aclose()


def _parse_memo(comp: Completion | None, err: LlmError | None, was_cancelled: bool) -> tuple[str | None, str | None]:
    if was_cancelled:
        return None, CANCELLED
    if err is not None or comp is None:
        return None, redact.GLOBAL.redact(str(err) if err is not None else "sem resposta")
    try:
        raw: Any = comp.data if comp.data is not None else parse_json_text(comp.text)
        if isinstance(raw, Mapping) and isinstance(raw.get("memo"), str):
            raw = {**raw, "memo": raw["memo"].strip()[:MAX_MEMO]}
        data = validate(prompts.minutes_memo.SCHEMA, raw)
        memo = str(data["memo"]).strip()[:MAX_MEMO] or None
    except (SchemaError, ValueError) as e:
        return None, redact.GLOBAL.redact(f"{OFF_SCHEMA}: {e}")
    return (memo, None) if memo is not None else (None, "memorando vazio")


def run_minutes_memo(store: Store, *, cancelled: Callable[[], bool] | None = None,
                     provider: LLMProvider | None = None) -> MinutesMemoResult:
    """Refaz `minutes.memo` com edições recentes de atas, ações descartadas e títulos; sem limiar atingido, nada."""
    total = count_edits_since(store, "")
    if not minutes_memo_due(store):
        return MinutesMemoResult(Outcome.DONE, None, total)
    if provider is None and store.providers.active_with_key("llm") is None:
        return MinutesMemoResult(Outcome.NO_PROVIDER, error=NO_PROVIDER)
    cfg = LlmJobConfig.from_store(store)
    redact.GLOBAL.add(store.providers.key(cfg.provider_id))
    started = datetime.now().astimezone().isoformat(timespec="milliseconds")
    current = str(store.get(SPECS["minutes.memo"])).strip() or None
    ctx = MinutesMemoCtx(current, _recent_edited_minutes(store), recent_discarded_actions(store),
                         recent_title_examples(store), default_language(store))
    req = Request(LlmTask.MINUTES_MEMO, cfg.fast_model, cfg.build(LlmTask.MINUTES_MEMO, ctx), prompts.minutes_memo.SCHEMA,
                  max_output_tokens=MINUTES_MEMO_OUTPUT_TOKENS, reasoning=TASK_REASONING[LlmTask.MINUTES_MEMO], timeout_s=TIMEOUT_S)
    comp, err, was_cancelled = run_async(_call_memo(store, cfg, req, provider, cancelled or (lambda: False)))
    version, digest = cfg.version(LlmTask.MINUTES_MEMO), schema_hash(prompts.minutes_memo.SCHEMA)
    memo, error = _parse_memo(comp, err, was_cancelled)
    usage = comp.usage if comp is not None else Usage()
    cost = (cost_usd(usage, price_for(store.providers.list_prices(cfg.provider_kind or None), cfg.provider_kind, comp.model))
            if comp is not None else None)
    call_id = store.llm_calls.insert(LlmCallInsert(None, None, str(LlmTask.MINUTES_MEMO), cfg.provider_id,
                                                   comp.model if comp is not None else cfg.fast_model, version, digest, usage.input_tokens,
                                                   usage.output_tokens, usage.cached_tokens, 0, cost,
                                                   comp.latency_ms if comp is not None else 0,
                                                   LlmCallStatus.OK if memo is not None else LlmCallStatus.ERROR, error, "direct"),
                                     store_payloads=False)
    if memo is None:
        log.warning("memorando da ata não refeito: %s", error)
        return MinutesMemoResult(Outcome.CANCELLED if was_cancelled else Outcome.ERROR, None, total, call_id, cost, error)
    store.set_setting("minutes.memo", memo)
    store.set_setting("minutes.memo_at", started)
    store.set_setting("minutes.memo_edits", str(total))
    log.info("memorando da ata refeito com %d edição(ões) (%s)", total, fmt_usd(cost))
    return MinutesMemoResult(Outcome.DONE, memo, total, call_id, cost)


__all__ = [
    "MINUTES_MEMO_MAX_ITEMS", "MINUTES_MEMO_MIN_EDITS", "MINUTES_MEMO_OUTPUT_TOKENS",
    "MinutesMemoResult", "TermSuggestion", "count_edits_since", "extract_corrected_terms",
    "minutes_memo_due", "promote_glossary_term", "recent_discarded_actions", "recent_title_examples",
    "run_minutes_memo",
]
