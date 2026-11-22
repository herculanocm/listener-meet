"""Chat sobre uma reunião (F3 item 10, U-019): a transcrição vai como prefixo estável do prompt (cache dos provedores),
depois o histórico curto e a pergunta; resposta em streaming (`StreamTask`); cada `[mm:ss]` da resposta é reescrito para o
segmento mais próximo (até 5 s) como link `listener://play?seg=<id>` ou fica como texto quando não há segmento; tudo em
`chat_messages` (com `citations_json` e custo) e `llm_calls`. Roda fora da thread do Qt com `run_async` e cliente próprio.
F5 R7-03: o cancelamento vale também antes do primeiro pedaço (conferido a cada `POLL_S` enquanto espera a rede, no padrão
do resumo parcial): a saída do app não espera a rede presa. F5.3 (A-02): a resposta sai no idioma da reunião."""
from __future__ import annotations

import asyncio
import html
import re
import threading
from collections.abc import Callable, Coroutine, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import ChatRole, LlmCallStatus
from ..store.llm_calls import LlmCallInsert
from . import prompts, redact
from .aio import run_async, watched
from .base import LlmError, LLMProvider, classify_exception
from .costs import cost_usd, price_for
from .jobconfig import LlmJobConfig
from .prompts.common import Line
from .registry import build_provider
from .types import TASK_REASONING, Completion, LlmTask, Request

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("llm.chat")

STAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})\]")
MAX_DISTANCE_MS = 5000
HISTORY_TURNS = 8
POLL_S = 0.2                     # o cancelamento é conferido a cada 0,2 s enquanto espera a rede (R7-03)
CANCELLED = "cancelado"


@dataclass(frozen=True, slots=True)
class Citation:
    t_ms: int
    segment_id: int | None


@dataclass(frozen=True, slots=True)
class ChatAnswer:
    text: str
    html: str
    citations: tuple[Citation, ...]
    cost_usd: float | None
    call_id: int | None
    error: str | None = None
    cancelled: bool = False      # cancelada antes do primeiro pedaço: nenhuma resposta foi gravada (R7-03)


def nearest_segment(t_ms: int, lines: Sequence[Line], max_distance_ms: int = MAX_DISTANCE_MS) -> int | None:
    """O segmento mais próximo do tempo citado, até 5 s (a mesma regra do chat global, `rag.citations.nearest`)."""
    from ..rag.citations import SentLine, nearest

    best = nearest(t_ms, [SentLine(ln.t_start_ms, ln.segment_id) for ln in lines], max_distance_ms)
    return best.segment_id if best is not None else None


def rewrite_citations(text: str, lines: Sequence[Line]) -> tuple[str, tuple[Citation, ...]]:
    """`[12:03]` -> `<a href="listener://play?seg=143">[12:03]</a>` quando há segmento até 5 s; senão fica o texto. Devolve o
    HTML (texto escapado) e as citações em ordem."""
    citations: list[Citation] = []
    parts: list[str] = []
    pos = 0
    for m in STAMP_RE.finditer(text):
        t_ms = (int(m.group(1)) * 60 + int(m.group(2))) * 1000
        seg = nearest_segment(t_ms, lines)
        citations.append(Citation(t_ms, seg))
        parts.append(html.escape(text[pos:m.start()]))
        stamp = html.escape(m.group(0))
        parts.append(f'<a href="listener://play?seg={seg}">{stamp}</a>' if seg is not None else stamp)
        pos = m.end()
    parts.append(html.escape(text[pos:]))
    return "".join(parts).replace("\n", "<br>"), tuple(citations)


class LlmSession:
    """Mantém um único event loop e uma instância de `LLMProvider` abertos entre chamadas síncronas consecutivas
    (F5.28: rodadas de `rag/agent.py` e janelas de `LLMAudioTranscriber`), sem esperar o executor ao fechar."""

    def __init__(self, factory: Callable[[], LLMProvider]):
        self._factory = factory
        self._loop: asyncio.AbstractEventLoop | None = None
        self._provider: LLMProvider | None = None
        self._thread_id: int | None = None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        tid = threading.get_ident()
        if self._loop is not None and (self._loop.is_closed() or self._thread_id != tid):
            self.close()
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
            self._thread_id = tid
        return self._loop

    def run[T](self, fn: Callable[[LLMProvider], Coroutine[Any, Any, T]]) -> T:
        loop = self._ensure_loop()

        async def go() -> T:
            if self._provider is None:
                self._provider = self._factory()
            return await fn(self._provider)

        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(watched(go()))
        finally:
            asyncio.set_event_loop(None)

    def close(self) -> None:
        loop, provider = self._loop, self._provider
        self._loop = self._provider = self._thread_id = None
        if loop is None or loop.is_closed() or loop.is_running():
            return
        asyncio.set_event_loop(loop)
        try:
            if provider is not None:
                with suppress(Exception):
                    loop.run_until_complete(provider.aclose())
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            asyncio.set_event_loop(None)
            loop.close()


async def ask_provider(provider: LLMProvider, req: Request, emit: Callable[[str], None] | None = None,
                       cancelled: Callable[[], bool] | None = None) -> tuple[Completion | None, str, LlmError | None]:
    """Uma chamada num `LLMProvider` já aberto, sem fechá-lo: streaming com `emit` e cancelamento cooperativo a cada
    `POLL_S` (inclusive antes do primeiro pedaço, R7-03); erros classificados e devolvidos (F5.28)."""
    collected: list[str] = []
    stop = cancelled or (lambda: False)

    async def consume() -> Completion | None:
        if emit is None:
            return await provider.complete(req)
        stream = provider.stream(req)
        async for piece in stream:
            collected.append(piece)
            emit(piece)
            if stop():
                break
        return stream.result

    call = asyncio.ensure_future(consume())
    try:
        while not call.done():
            await asyncio.wait({call}, timeout=POLL_S)
            if stop() and not call.done():
                return None, "".join(collected), None          # o `finally` cancela a chamada presa na rede
        comp = call.result()
        return comp, comp.text if emit is None and comp is not None else "".join(collected), None
    except Exception as e:
        return None, "".join(collected), classify_exception(e)
    finally:
        if not call.done():
            call.cancel()
            with suppress(BaseException):
                await call


async def ask(store: Store, provider_id: str, req: Request, emit: Callable[[str], None] | None = None,
              cancelled: Callable[[], bool] | None = None) -> tuple[Completion | None, str, LlmError | None]:
    """Uma pergunta ao provedor (o chat de uma reunião e o chat global da F5): abre o provedor, chama `ask_provider` e fecha."""
    provider, _row = build_provider(store, provider_id)
    try:
        return await ask_provider(provider, req, emit, cancelled)
    finally:
        await provider.aclose()


def run_chat(store: Store, meeting_id: int, question: str, emit: Callable[[str], None] | None = None,
             cancelled: Callable[[], bool] | None = None) -> ChatAnswer:
    """Pergunta -> resposta (em streaming quando `emit` é dado); grava pergunta e resposta em `chat_messages`."""
    from ..pipeline.llm_steps import build_context

    question = question.strip()
    if not question:
        raise ValueError("escreva uma pergunta")
    parent = store.segments.current_job_id(meeting_id)
    if parent is None:
        raise ValueError("a reunião ainda não foi processada")
    if store.providers.active_with_key("llm") is None:
        raise ValueError("nenhum provedor de IA ativo com chave: informe a chave em Configurações, Chaves de acesso")
    cfg = LlmJobConfig.from_store(store)
    ctx = build_context(store, meeting_id, parent)
    history = [(str(m["role"]), str(m["text"])) for m in store.chat.list_for_meeting(meeting_id, HISTORY_TURNS)]
    chat_ctx = prompts.chat.ChatCtx(ctx.meeting_ctx, ctx.lines, history, question)
    req = Request(LlmTask.CHAT, cfg.fast_model, cfg.build(LlmTask.CHAT, chat_ctx), None, max_output_tokens=2048,
                  reasoning=TASK_REASONING[LlmTask.CHAT], timeout_s=120.0, cache_prefix=True)
    store.chat.add(meeting_id, ChatRole.USER, question)
    comp, text, err = run_async(ask(store, cfg.provider_id, req, emit, cancelled))
    version = cfg.version(LlmTask.CHAT)                       # F5.6 L2 (A-28): `chat/1.3+u<hash>` com instruções suas
    task = str(LlmTask.CHAT)
    if err is not None:
        message = redact.GLOBAL.redact(str(err))
        row = LlmCallInsert(meeting_id, parent, task, cfg.provider_id, cfg.fast_model, version, None, 0, 0, 0, 0, None, 0,
                            LlmCallStatus.ERROR, message, "direct")
        call_id = store.llm_calls.insert(row, store_payloads=False)
        log.warning("chat: %s", message)
        return ChatAnswer(text, html.escape(text), (), None, call_id, message)
    if comp is None and not text and cancelled is not None and cancelled():
        # cancelada antes do primeiro pedaço (R7-03): a pergunta fica, a chamada vai para `llm_calls` como cancelada e
        # nenhuma resposta vazia é gravada
        row = LlmCallInsert(meeting_id, parent, task, cfg.provider_id, cfg.fast_model, version, None, 0, 0, 0, 0, None, 0,
                            LlmCallStatus.ERROR, CANCELLED, "stream" if emit else "direct")
        return ChatAnswer("", "", (), None, store.llm_calls.insert(row, store_payloads=False), cancelled=True)
    text = text or (comp.text if comp else "")
    model = comp.model if comp else cfg.fast_model
    usage = comp.usage if comp else None
    prices = store.providers.list_prices(cfg.provider_kind or None)
    cost = cost_usd(usage, price_for(prices, cfg.provider_kind, model)) if usage else None
    payload_req = [{"role": str(m.role), "text": m.text} for m in req.messages] if cfg.store_payloads else None
    row = LlmCallInsert(meeting_id, parent, task, cfg.provider_id, model, version, None, usage.input_tokens if usage else 0,
                        usage.output_tokens if usage else 0, usage.cached_tokens if usage else 0, 0, cost, comp.latency_ms if comp else 0,
                        LlmCallStatus.OK, None, "stream" if emit else "direct", payload_req, {"text": text} if cfg.store_payloads else None)
    call_id = store.llm_calls.insert(row, store_payloads=cfg.store_payloads)
    rendered, citations = rewrite_citations(text, ctx.lines)
    cites = [{"t_ms": c.t_ms, "segment_id": c.segment_id} for c in citations]
    store.chat.add(meeting_id, ChatRole.ASSISTANT, text, cfg.provider_id, model, cites, cost)
    return ChatAnswer(text, rendered, citations, cost, call_id)


def history_html(store: Store, meeting_id: int, lines: Sequence[Line] | None = None) -> str:
    """Conversa guardada como HTML (citações reescritas de novo quando há linhas; senão como texto)."""
    out: list[str] = []
    for m in store.chat.list_for_meeting(meeting_id):
        text = str(m["text"])
        body = rewrite_citations(text, lines)[0] if lines else html.escape(text).replace("\n", "<br>")
        who = "Você" if str(m["role"]) == ChatRole.USER else "Resposta"
        out.append(f"<p><b>{who}:</b> {body}</p>")
    return "".join(out)


def transcript_lines(store: Store, meeting_id: int) -> tuple[Line, ...]:
    from ..pipeline.llm_steps import build_context

    parent = store.segments.current_job_id(meeting_id)
    if parent is None:
        return ()
    return build_context(store, meeting_id, parent).lines


def citation_segment(link: str) -> int | None:
    m = re.search(r"seg=(\d+)", link)
    return int(m.group(1)) if m else None


def play_range(store: Store, segment_id: int) -> tuple[str, int, int] | None:
    """(canal, t0, t1) do segmento citado, a partir da primeira palavra menos 150 ms (R-14)."""
    from ..pipeline.review import PLAY_LEAD_MS

    rows = store._q("SELECT channel, t_start_ms, t_end_ms, words_json FROM segments WHERE id = ?", (segment_id,))
    if not rows:
        return None
    r: Any = rows[0]
    first = int(r["t_start_ms"])
    try:
        import json

        words = json.loads(r["words_json"] or "[]")
        if words:
            first = int(words[0][0])
    except (ValueError, TypeError, IndexError):
        pass
    t0 = max(0, first - PLAY_LEAD_MS)
    return str(r["channel"] or "R"), t0, max(int(r["t_end_ms"]), t0 + 500)
