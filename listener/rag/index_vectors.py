"""Vetores do índice e seleção do modelo de embeddings (F5)."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import batched
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from ..llm import local_embed
from ..fmt import plural
from ..log import get_logger
from ..model import LlmCallStatus
from ..store.llm_calls import LlmCallInsert
from ..store.rag import VectorInsert
from . import chunker, vectors

if TYPE_CHECKING:
    from ..llm.base import LLMProvider
    from ..llm.types import Usage
    from ..store import Store
    from ..store.rag import RagChunkRow

log = get_logger("rag.index")

EMBED_DIM = 768                  # os dois pagos em 768 (D-009): Gemini `gemini-embedding-001` e OpenAI `text-embedding-3-small`

LOCAL = "local"                  # F5.1: o tipo do embedder local (e5-small na CPU, sem custo)
EMBED_DIMS: dict[str, int] = {LOCAL: local_embed.DIM}         # dimensão por tipo na chave do modelo (A-02); os pagos, 768
LOCAL_CHUNK_S = 0.19             # e5-small int8 com 2 threads por trecho de ~1.400 caracteres (D-051), até medir
DEFERRED = "vetores adiados: gravando"
NO_EMBEDDINGS = {"anthropic": "a Anthropic não oferece embeddings: escolha Gemini, OpenAI ou Local como ativo para embeddings "
                              "(Configurações, LLM)"}


class EmbedderStatus(NamedTuple):
    ready: bool
    reason: str                  # vazio quando pronto
    model_key: str | None        # "gemini/gemini-embedding-001@768": o `model` de `rag_vectors` (D-009)
    provider_id: str | None = None   # a linha de `providers` que atende (R5-10; hoje igual ao tipo nos pagos)


def model_key(kind: str, model: str, dim: int | None = None) -> str:
    """"gemini/gemini-embedding-001@768"; sem `dim`, a do tipo (`EMBED_DIMS`: 384 no local) ou 768 (D-009)."""
    return f"{kind}/{model.removeprefix('models/').strip()}@{int(dim or EMBED_DIMS.get(kind, EMBED_DIM))}"


def parse_model_key(key: str) -> tuple[str, str, int]:
    """"gemini/gemini-embedding-001@768" -> ("gemini", "gemini-embedding-001", 768)."""
    kind, _, rest = key.partition("/")
    model, _, dim = rest.rpartition("@")
    return kind, model, int(dim)


def is_local(key: str | None) -> bool:
    """A chave é do embedder local (F5.1): sem custo, lotes pequenos um por vez, vetores adiados durante a gravação."""
    return bool(key) and parse_model_key(str(key))[0] == LOCAL


def embedder_status(store: Store) -> EmbedderStatus:
    """O "ativo para embeddings" das Configurações (CP2): pronto com chave e um provedor que tem embeddings (D-009: modelo
    da linha do provedor, senão o padrão; dimensão 768), ou o local (F5.1) com o extra instalado e a marca `.ready` da
    pasta de modelos (um modelo só, 384 dimensões, sem chave). Uma função só para o índice, a busca e o `--check`."""
    from ..llm.models_table import DEFAULT_EMBED_MODELS
    from ..llm.types import ProviderKind

    row = store.providers.active_provider("embed")
    if row is None:
        return EmbedderStatus(False, "nenhum provedor ativo para embeddings (Configurações, LLM)", None)
    kind, pid = str(row["kind"]), str(row["id"])
    if kind in NO_EMBEDDINGS:
        return EmbedderStatus(False, NO_EMBEDDINGS[kind], None, pid)
    if kind == LOCAL:                                    # A-02: sem chave; pronto = o extra e a marca desta revisão
        ready, reason = local_embed.status(store.get_setting("pipeline.models_dir"))
        return EmbedderStatus(ready, reason, model_key(LOCAL, local_embed.MODEL), pid)
    try:
        default = DEFAULT_EMBED_MODELS.get(ProviderKind(kind), "")
    except ValueError:
        default = ""
    model = str(row.get("model") or default).strip()
    if not model:
        return EmbedderStatus(False, f"o provedor {pid} não tem modelo de embeddings (Configurações, LLM)", None, pid)
    key = model_key(kind, model)
    if not str(row.get("api_key") or "").strip():
        return EmbedderStatus(False, f"sem chave do provedor {pid} para embeddings (Configurações, Chaves de acesso)", key, pid)
    return EmbedderStatus(True, "", key, pid)


# ---------------------------------------------------------------- vetores
AUTO_OFF = "vetores automáticos desligados"


@dataclass(slots=True)
class FillResult:
    model_key: str | None
    wanted: int = 0                      # trechos sem vetor do modelo no começo
    written: int = 0
    missing: int = 0                     # trechos sem vetor do modelo no fim
    reason: str = ""                     # por que faltou (sem embedder, sem rede, vetores automáticos desligados...)
    calls: int = 0
    cost_usd: float = 0.0
    batches: int = 0
    pauses: int = 0                      # quantas vezes a fila foi pausada no meio (os lotes no ar terminaram antes)
    deferred: bool = False               # F5.1 (A-06): o local parou porque a gravação começou; a varredura completa depois
    retry: bool = False                  # R10-04: o local não abriu ou falhou no cálculo; a varredura tenta de novo, uma vez
    errors: list[str] = field(default_factory=list)

    @property
    def note(self) -> str:
        """"N trechos sem vetor: motivo" para o `timings_json` do job e o log; vazio quando nada faltou. Adiados pela gravação:
        "vetores adiados: gravando (N trechos)"."""
        if not self.missing:
            return ""
        chunks = f"{self.missing} {'trecho' if self.missing == 1 else 'trechos'}"
        if self.deferred:
            return f"{DEFERRED} ({chunks})"
        return f"{chunks} sem vetor: {self.reason or 'motivo desconhecido'}"


def refresh_mu(store: Store, key: str, dim: int) -> bool:
    """Refaz o `mu` do modelo quando os vetores dobraram (até 2 mil, depois congela) e regrava todas as assinaturas a partir
    dos float32, numa transação que também decide se é a hora (dois processos não refazem com contas velhas; sem rede).
    Reentrante: dentro da transação do lote, vale junto com ele. F5.18 (PF-18): a linha do modelo vem primeiro, e o
    `COUNT(*)` dos vetores (3 a 9 ms por lote) só sai enquanto o `mu` não congelou."""
    with store.transaction():
        row = store.rag.get_model(key)
        mu_n = int(row["mu_n"]) if row is not None else 0
        if mu_n >= vectors.MU_FREEZE or not vectors.mu_due(store.rag.count_vectors(key), mu_n):
            return False
        ids, mat = store.rag.vectors_by_model(key)
        if not len(ids):
            return False
        mu = mat.mean(axis=0).astype(np.float32)
        sigs = vectors.signatures(mat, mu)
        store.rag.set_signatures([(int(vid), sigs[i].tobytes()) for i, vid in enumerate(ids)])
        store.rag.set_model(key, dim, mu, len(ids))
    log.info("%s: média refeita com %d vetor(es)%s", key, len(ids), " (congelada)" if len(ids) >= vectors.MU_FREEZE else "")
    return True


def fill_vectors(store: Store, meeting_id: int, *, provider: LLMProvider | None = None, status: EmbedderStatus | None = None,
                 on_progress: Callable[[int, int], None] | None = None, check: Callable[[], None] | None = None,
                 paused: Callable[[], bool] | None = None, wait: Callable[[], None] | None = None,
                 batch_size: int | None = None, defer: Callable[[], bool] | None = None) -> FillResult:
    """Pede os vetores que faltam do modelo ativo em lotes de `batch_size` num `TaskGroup` sob `llm.max_parallel`, fora de
    transação; grava lote a lote. Antes de cada lote, dentro do laço asyncio e sem bloquear: `check` (heartbeat e
    cancelamento; se levantar, os lotes seguintes não saem e a exceção sobe depois dos que estavam no ar) e `paused` (a fila
    foi pausada: os lotes seguintes não saem, os do ar terminam). Na pausa, `wait` espera FORA do laço (bloqueante, como o
    `checkpoint` do runner: "entre tarefas, nunca no meio", F3) e a rodada recomeça com o que ainda falta (R5-04). Erro de
    rede ou de provedor não sobe: para os lotes seguintes e vira o motivo da nota. `on_progress(gravados, pedidos)`.
    O local (F5.1) vai em lotes de `local_embed.BATCH`, um por vez, sem custo (A-04, A-14), e consulta `defer` (a lease da
    gravação) antes de cada lote: verdadeiro encerra a rodada com os vetores adiados (A-06; os pagos não disputam a CPU e
    ignoram `defer`)."""
    from ..llm.aio import run_async, watched

    from .index import EMBED_BATCH

    status = status or embedder_status(store)
    key = status.model_key
    if not status.ready or key is None:
        n = store.rag.count_missing(meeting_id, key) if key else store.rag.count_chunks(meeting_id)
        return FillResult(key, n, 0, n, status.reason)
    result = FillResult(key, store.rag.count_missing(meeting_id, key))
    meeting = store.get_meeting(meeting_id) or {}
    date = str(meeting.get("started_at") or "")[:10]
    job_id = store.segments.current_job_id(meeting_id)
    size = max(1, batch_size or (local_embed.BATCH if is_local(key) else EMBED_BATCH))
    while True:
        rows = store.rag.missing_vectors(meeting_id, key)
        if not rows:
            break
        plan = _Plan(store, meeting_id, key, status.provider_id or parse_model_key(key)[0], date, job_id, list(batched(rows, size)),
                     result, on_progress, check, paused, defer if is_local(key) else None)
        run_async(watched(plan.run(provider)))                    # D-058: no worker, laço preso não trava a fila
        if plan.stop_exc is not None:
            result.missing = store.rag.count_missing(meeting_id, key)
            raise plan.stop_exc
        if plan.deferred:
            result.deferred, result.reason = True, DEFERRED
            log.info("reunião %s: gravação em curso; os vetores do local ficam para depois dela", meeting_id)
            break
        if plan.stop or not plan.paused:
            break
        result.pauses += 1
        log.info("reunião %s: fila pausada no meio dos vetores; os lotes no ar terminaram e a rodada espera", meeting_id)
        if wait is None:                                          # sem quem espere, a rodada para aqui (o resto fica na nota)
            result.reason = "fila pausada"
            break
        wait()                                                    # bloqueante, fora do laço asyncio; levanta no cancelamento
    result.missing = store.rag.count_missing(meeting_id, key)
    if result.missing and not result.reason:
        result.reason = "o trecho mudou durante o pedido"            # o próximo `index` pede de novo
    return result


class _Plan:
    """Uma rodada de `fill_vectors`: os lotes, o semáforo e o que parou a rodada."""

    def __init__(self, store: Store, meeting_id: int, key: str, provider_id: str, date: str, job_id: int | None,
                 batches: list[tuple[RagChunkRow, ...]], result: FillResult, on_progress: Callable[[int, int], None] | None,
                 check: Callable[[], None] | None, paused: Callable[[], bool] | None, defer: Callable[[], bool] | None = None):
        from ..config.defaults import SPECS

        self.store = store
        self.meeting_id = meeting_id
        self.key = key
        self.kind, self.model, self.dim = parse_model_key(key)
        self.local = self.kind == LOCAL
        self.provider_id = provider_id
        self.date = date
        self.job_id = job_id
        self.batches = batches
        self.result = result
        self.on_progress = on_progress
        self.check = check
        self.is_paused = paused
        self.defer = defer
        # o local calcula na CPU desta máquina, um lote por vez (A-04); os pagos, sob `llm.max_parallel`
        self.max_parallel = 1 if self.local else max(1, int(store.get(SPECS["llm.max_parallel"])))
        self.prices = [] if self.local else store.providers.list_prices(self.kind)
        self.stop = False                                          # erro do provedor: nenhum lote novo, nota com o motivo
        self.paused = False                                        # fila pausada: nenhum lote novo, espera fora do laço
        self.deferred = False                                      # gravação em curso com o local: nenhum lote novo (A-06)
        self.stop_exc: BaseException | None = None

    async def run(self, provider: LLMProvider | None) -> None:
        own = provider is None
        if provider is None:
            try:
                from ..llm.registry import build_provider

                provider = build_provider(self.store, self.provider_id, role="embed")[0]
            except Exception as e:  # SDK ausente, chave apagada no meio: vira a nota, sem derrubar o job
                self.stop = True
                self.result.reason = _reason(e)
                return
        sem = asyncio.Semaphore(self.max_parallel)
        try:
            async with asyncio.TaskGroup() as tg:
                for i, batch in enumerate(self.batches):
                    tg.create_task(self._one(provider, sem, i, batch))
        finally:
            if own:
                await provider.aclose()

    def _gate(self) -> bool:
        """Antes de cada lote, dentro do laço e sem bloquear: heartbeat e cancelamento (`check`), a pausa da fila e, no local,
        a gravação em curso (`defer`, A-06). False = este lote não sai."""
        if self.stop or self.paused or self.deferred or self.stop_exc is not None:
            return False
        try:
            if self.check is not None:
                self.check()
            if self.is_paused is not None and self.is_paused():
                self.paused = True
                return False
            if self.defer is not None and self.defer():
                self.deferred = True
                return False
        except BaseException as e:  # cancelamento (ou o banco): sobe depois dos lotes no ar
            self.stop, self.stop_exc = True, e
            return False
        return True

    async def _one(self, provider: LLMProvider, sem: asyncio.Semaphore, idx: int, rows: tuple[RagChunkRow, ...]) -> None:
        """Um lote: nunca levanta dentro do `TaskGroup` (as irmãs seguem até o fim delas). Falha do provedor vira o motivo da
        nota; falha ao gravar (banco) para os lotes seguintes e sobe depois, com a mensagem dela."""
        from ..llm import redact
        from ..llm.base import classify_exception
        from ..llm.types import EmbedTask

        async with sem:
            if not self._gate():
                return
            texts = [chunker.embed_input(str(r["kind"]), str(r.get("title") or ""), self.date, str(r["text"])) for r in rows]
            log.debug("reunião %s: lote %d de %d de embeddings começando (%d trecho(s), %s)", self.meeting_id, idx + 1,
                      len(self.batches), len(rows), self.key)
            t0 = time.perf_counter()
            try:
                emb = await provider.embed(texts, model=self.model, dim=self.dim, task=EmbedTask.DOCUMENT)
                await asyncio.sleep(0)                     # R-06: o embedder local calcula sem ceder; o laço respira (D-058)
                mat = _checked(emb.vectors, len(rows), self.dim)
            except Exception as e:
                err = classify_exception(e)
                message = redact.GLOBAL.redact(str(err))
                if not self.stop:
                    self.stop = True
                    self.result.reason = _reason(err)
                if self.local and isinstance(err, local_embed.LocalEmbedError):
                    self.result.retry = True                       # R10-04: passageira (memória, carga): a varredura refaz
                self.result.errors.append(message)
                log.warning("reunião %s: lote %d de embeddings falhou: %s", self.meeting_id, idx + 1, message)
                try:
                    self._call(len(rows), 0, None, int((time.perf_counter() - t0) * 1000), LlmCallStatus.ERROR, message)
                except Exception as db_error:  # o banco também falhou: o job falha com esta mensagem
                    self.stop_exc = self.stop_exc or db_error
                return
        try:
            self._store(rows, emb.usage, mat, int((time.perf_counter() - t0) * 1000))
        except Exception as e:  # banco ocupado além do `busy_timeout`, por exemplo: o job falha e o retry pede de novo
            self.stop = True
            if self.stop_exc is None:
                self.stop_exc = e

    def _store(self, rows: tuple[RagChunkRow, ...], usage: Usage, mat: np.ndarray, latency: int) -> None:
        """Grava o lote (fora do semáforo, sem `await`): primeiro a chamada paga em `llm_calls`; depois, numa transação só,
        o `mu` vigente lido de novo, os vetores normalizados assinados com ele e, se os vetores do modelo dobraram, o `mu`
        novo com todas as assinaturas (R5-06: nenhuma assinatura fica com um `mu` que outro processo já trocou)."""
        from ..llm.costs import cost_usd, price_for

        cost = 0.0 if self.local else cost_usd(usage, price_for(self.prices, self.kind, self.model))     # o local não custa (A-04)
        self._call(len(rows), usage.input_tokens, cost, latency, LlmCallStatus.OK, None)
        self.result.cost_usd += cost or 0.0
        unit = vectors.normalize(mat)
        with self.store.transaction():
            row = self.store.rag.get_model(self.key)
            sigs = vectors.signatures(unit, row["mu"] if row is not None else None)
            written = self.store.rag.insert_vectors(self.key, self.dim, [
                VectorInsert(int(r["id"]), str(r["text_hash"]), unit[i].tobytes(), sigs[i].tobytes()) for i, r in enumerate(rows)])
            refresh_mu(self.store, self.key, self.dim)
        self.result.written += written
        self.result.batches += 1
        log.debug("reunião %s: lote de embeddings gravado: %d vetor(es) em %d ms (%d de %d no total)", self.meeting_id, written,
                  latency, self.result.written, self.result.wanted)
        if self.on_progress is not None:
            self.on_progress(self.result.written, self.result.wanted)

    def _call(self, n: int, tokens: int, cost: float | None, latency: int, status: LlmCallStatus, error: str | None) -> None:
        from ..llm.types import LlmTask

        self.result.calls += 1
        self.store.llm_calls.insert(LlmCallInsert(self.meeting_id, self.job_id, str(LlmTask.RAG_EMBED), self.provider_id, self.model,
                                                  None, None, int(tokens), 0, 0, 0, cost, latency, status, error, f"batch:{n}"),
                                    store_payloads=False)


def _checked(raw: np.ndarray, n: int, dim: int) -> np.ndarray:
    """Uma linha por trecho, na dimensão do modelo (a do `model_key`); senão é erro do provedor, não vetor errado no banco."""
    mat = np.asarray(raw, np.float32)
    if mat.ndim != 2 or mat.shape != (n, dim):
        raise ValueError(f"o provedor devolveu {mat.shape} para {plural(n, 'trecho')} em {dim} dimensões")
    return mat


def _reason(e: BaseException) -> str:
    """Motivo curto para a nota: "sem rede (...)", "tempo esgotado" ou a mensagem do provedor, já redigida."""
    from ..llm import redact
    from ..llm.base import classify_exception

    err = classify_exception(e)
    text = redact.GLOBAL.redact(str(err))
    if err.retryable and text.startswith("rede"):
        return f"sem rede ({text.removeprefix('rede: ')})"
    return text
