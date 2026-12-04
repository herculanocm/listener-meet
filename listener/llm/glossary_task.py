"""Glossário do warm-up (handoff §4, F3 item 4, U-018): o app casa os participantes digitados com `people` localmente
(casefold, `difflib`, nome inteiro ou primeiro nome único) e pede à LLM os termos prováveis e o mapeamento do que sobrou,
numa única chamada feita numa `Task` do app (`run_async` com cliente próprio). `llm_calls.meeting_id` fica nulo até a
reunião existir (o controlador religa). Sem provedor com chave: `GlossaryResult.error` e o warm-up segue sem glossário.
F5 R8-04: `should_stop` (a saída do app, pelo cancelamento da `Task`) cancela a chamada presa na rede em até 0,2 s.
F5.3 (A-02): pedido no idioma do combo "Idioma da reunião" do warm-up (sem ele, o padrão das Configurações)."""
from __future__ import annotations

import difflib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..config.language import default_language, output_code
from ..log import get_logger
from ..model import LlmCallStatus
from ..store.llm_calls import LlmCallInsert
from . import prompts, redact
from .aio import run_async, until_stopped
from .base import LlmError, classify_exception
from .briefing import collect_recent_terms
from .costs import cost_usd, price_for
from .jobconfig import LlmJobConfig
from .prompts.common import Person
from .registry import build_provider
from .schema import schema_hash
from .types import TASK_REASONING, LlmTask, Request

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("llm.glossary")

MATCH_RATIO = 0.85
MAX_TERMS = 40
CANCELLED = "cancelado"


@dataclass(frozen=True, slots=True)
class GlossaryResult:
    terms: tuple[str, ...] = ()
    people: tuple[tuple[str, int], ...] = ()        # (nome digitado, person_id)
    call_id: int | None = None
    error: str | None = None
    cost_usd: float | None = None

    @property
    def glossary_text(self) -> str:
        return ", ".join(self.terms)

    @property
    def expected_people_json(self) -> str | None:
        ids = sorted({pid for _, pid in self.people})
        return json.dumps(ids) if ids else None


def split_names(text: str | None) -> list[str]:
    """'Ana, Bia; Carlos Lima' -> ['Ana', 'Bia', 'Carlos Lima']."""
    if not text:
        return []
    return [n.strip() for n in re.split(r"[,;\n]", text) if n.strip()]


def match_people_locally(names: Sequence[str], people: Sequence[dict[str, Any]]) -> tuple[list[tuple[str, int]], list[str]]:
    """Casa cada nome com `people` sem LLM: igual (casefold), primeiro nome único ou semelhança `difflib` >= 0,85.
    Devolve (casados, não resolvidos). Uma pessoa não é usada duas vezes."""
    resolved: list[tuple[str, int]] = []
    unresolved: list[str] = []
    taken: set[int] = set()
    rows = [(int(p["id"]), str(p.get("name") or "").strip()) for p in people if p.get("name")]
    for name in names:
        key = name.casefold()
        hit: int | None = None
        exact = [pid for pid, full in rows if full.casefold() == key]            # ambiguidade conta todas as fichas, não só as livres
        if len(exact) == 1 and exact[0] not in taken:
            hit = exact[0]
        if hit is None:
            firsts = [pid for pid, full in rows if full.casefold().split(" ")[0] == key.split(" ")[0]]
            if len(firsts) == 1 and len(key.split(" ")) == 1 and firsts[0] not in taken:
                hit = firsts[0]
        if hit is None:
            scored = sorted(((difflib.SequenceMatcher(None, key, full.casefold()).ratio(), pid) for pid, full in rows if pid not in taken),
                            reverse=True)
            if scored and scored[0][0] >= MATCH_RATIO and (len(scored) == 1 or scored[1][0] < scored[0][0]):
                hit = scored[0][1]
        if hit is None:
            unresolved.append(name)
        else:
            taken.add(hit)
            resolved.append((name, hit))
    return resolved, unresolved


def merge_glossary(llm_terms: Sequence[str], user_text: str) -> str:
    """Termos da LLM mais os que o usuário já tinha, sem repetir (casefold), na ordem."""
    seen: set[str] = set()
    out: list[str] = []
    for term in [*llm_terms, *split_names(user_text)]:
        key = term.casefold()
        if key and key not in seen:
            seen.add(key)
            out.append(term)
    return ", ".join(out)


def _dedupe_terms(*groups: Sequence[str], limit: int = MAX_TERMS) -> tuple[str, ...]:
    """Combina grupos de termos na ordem, sem repetir (casefold), respeitando `limit`."""
    seen: set[str] = set()
    out: list[str] = []
    for group in groups:
        for raw in group:
            term = str(raw).strip()
            key = term.casefold()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(term)
            if len(out) >= limit:
                return tuple(out)
    return tuple(out)


def _complete_glossary(store: Store, provider_id: str, req: Request,
                       should_stop: Callable[[], bool] | None) -> tuple[Any, LlmError | None]:
    async def go() -> tuple[Any, LlmError | None]:
        provider, _row = build_provider(store, provider_id)
        try:
            return await until_stopped(provider.complete(req), should_stop), None     # None: cancelada (R8-04)
        except Exception as e:
            return None, classify_exception(e)
        finally:
            await provider.aclose()

    return run_async(go())


def _finish_glossary(store: Store, cfg: LlmJobConfig, req: Request, comp: Any, err: LlmError | None,
                     people: Sequence[dict[str, Any]], resolved: Sequence[tuple[str, int]],
                     unresolved: Sequence[str], historical: tuple[str, ...]) -> GlossaryResult:
    prices = store.providers.list_prices(cfg.provider_kind or None)
    version, digest = cfg.version(LlmTask.GLOSSARY), schema_hash(prompts.glossary.SCHEMA)     # F5.6 L2 (A-28): `+u<hash>`
    if err is not None or comp is None:
        message = redact.GLOBAL.redact(str(err)) if err is not None else CANCELLED
        call_id = store.llm_calls.insert(LlmCallInsert(None, None, str(LlmTask.GLOSSARY), cfg.provider_id, cfg.fast_model, version, digest,
                                                       0, 0, 0, 0, None, 0, LlmCallStatus.ERROR, message, "direct"), store_payloads=False)
        if err is not None:
            log.warning("glossário: %s", message)
        else:
            log.info("glossário cancelado (a saída do app)")
        fallback = _dedupe_terms(historical) if err is not None else ()
        return GlossaryResult(fallback, tuple(resolved), call_id, message)
    cost = cost_usd(comp.usage, price_for(prices, cfg.provider_kind, comp.model))
    payload_req = [{"role": str(m.role), "text": m.text} for m in req.messages] if cfg.store_payloads else None
    u = comp.usage
    row = LlmCallInsert(None, None, str(LlmTask.GLOSSARY), cfg.provider_id, comp.model, version, digest, u.input_tokens, u.output_tokens,
                        u.cached_tokens, 0, cost, comp.latency_ms, LlmCallStatus.OK, None, "direct", payload_req,
                        {"text": comp.text} if cfg.store_payloads else None)
    call_id = store.llm_calls.insert(row, store_payloads=cfg.store_payloads)
    data = comp.data or {}
    llm_terms = [str(t).strip() for t in data.get("terms") or [] if str(t).strip()]
    terms = _dedupe_terms(llm_terms, historical)
    by_id = {int(p["id"]) for p in people}
    extra = [(str(p.get("name") or ""), int(p["person_id"])) for p in data.get("people") or []
             if isinstance(p.get("person_id"), int) and int(p["person_id"]) in by_id and p.get("name") in unresolved]
    return GlossaryResult(terms, tuple(resolved) + tuple(extra), call_id, None, cost)


def request_glossary(store: Store, title: str | None, participants: str | None, language: str | None = None,
                     should_stop: Callable[[], bool] | None = None, *, series_id: int | None = None) -> GlossaryResult:
    """Chamada síncrona (roda numa `Task`): casa localmente, reúne termos históricos dos participantes/série,
    pergunta à LLM o resto e grava em `llm_calls` (reunião nula). `language` é o idioma da reunião (qualquer código);
    `should_stop()` verdadeiro durante a espera cancela a chamada (R8-04): erro "cancelado", sem termos."""
    from ..config.defaults import SPECS

    people: list[dict[str, Any]] = [dict(p) for p in store.people.list_people()]
    resolved, unresolved = match_people_locally(split_names(participants), people)
    if not store.get(SPECS["llm.glossary_enabled"]):
        return GlossaryResult((), tuple(resolved))
    resolved_ids = [pid for _raw, pid in resolved]
    historical = collect_recent_terms(store, resolved_ids, series_id=series_id) if (resolved_ids or series_id is not None) else ()
    has_manual = bool((title or "").strip() or (participants or "").strip())
    if not has_manual:
        return GlossaryResult(_dedupe_terms(historical), tuple(resolved))
    if store.providers.active_with_key("llm") is None:
        return GlossaryResult(_dedupe_terms(historical), tuple(resolved),
                              error="sem chave da IA: informe em Configurações, Chaves de acesso")
    cfg = LlmJobConfig.from_store(store)
    known = tuple(Person(int(p["id"]), str(p["name"]), str(p.get("role") or ""), str(p.get("company") or "")) for p in people)
    fixed = str(store.get(SPECS["pipeline.glossary"]))
    lang = output_code(language) if language else default_language(store)
    ctx = prompts.glossary.GlossaryCtx(title, participants, unresolved, known, fixed, lang, recent_terms=", ".join(historical))
    req = Request(LlmTask.GLOSSARY, cfg.fast_model, cfg.build(LlmTask.GLOSSARY, ctx), prompts.glossary.SCHEMA, max_output_tokens=1024,
                  reasoning=TASK_REASONING[LlmTask.GLOSSARY], timeout_s=30.0)
    comp, err = _complete_glossary(store, cfg.provider_id, req, should_stop)
    return _finish_glossary(store, cfg, req, comp, err, people, resolved, unresolved, historical)
