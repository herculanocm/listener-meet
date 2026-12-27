"""Índice da busca. O texto e o FTS são locais. A etapa de vetores mora em index_vectors.py."""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from itertools import batched
from typing import TYPE_CHECKING


from ..llm import local_embed
from ..fmt import plural
from ..log import get_logger
from ..model import ActionStatus, LlmCallStatus, SummaryKind
from ..pipeline import review
from ..store.rag import BATCH, ChunkInsert, ChunkMeta, person_ids_json
from . import chunk_hash, chunker, voice_sweep
from .chunker import ActionInput, Chunk, MeetingInput, Utterance

if TYPE_CHECKING:
    from ..store import Store
    from ..store.rag import RagChunkRow

from ..store import minutes_review
from .index_vectors import (
    AUTO_OFF, DEFERRED, EMBED_DIM, EMBED_DIMS, LOCAL, LOCAL_CHUNK_S, EmbedderStatus, FillResult, embedder_status,
    _checked, _reason,
    fill_vectors, is_local, model_key, parse_model_key, refresh_mu,
)

log = get_logger("rag.index")
EMBED_BATCH = 64

# ---------------------------------------------------------------- texto (trechos e FTS)
@dataclass(frozen=True, slots=True)
class SyncResult:
    total: int = 0
    kept: int = 0
    added: int = 0
    removed: int = 0
    moved: int = 0               # mantidos com tempos, segmentos, pessoas ou job novos


def _words(raw: str | None) -> tuple[tuple[int, int, str], ...]:
    try:
        data = json.loads(raw or "[]")
        return tuple((int(w[0]), int(w[1]), str(w[2])) for w in data)
    except (ValueError, TypeError, IndexError):
        return ()


def gather(store: Store, meeting_id: int) -> MeetingInput | None:
    """A reunião como a leitura mostra: falas revisadas com "Nome — Cargo" do dia, ata exibida, ações vigentes da ata atual,
    executivo e participantes (quem fala; sem transcrição, os esperados). None se a reunião não existe."""
    m = store.get_meeting(meeting_id)
    if m is None:
        return None
    rows = review.transcript_rows(store, meeting_id, prefer_llm=True)
    long_ids = [r.segment_id for r in rows if len(r.shown_text) > chunker.BODY_MAX - chunker.MIN_PIECE]
    words: dict[int, tuple[tuple[int, int, str], ...]] = {}
    for part in batched(long_ids, BATCH):                # F5.18 (PF-28): o `IN` em lotes, abaixo do limite de variáveis do SQLite
        words.update((int(r[0]), _words(r[1])) for r in store._q(
            f"SELECT id, words_json FROM segments WHERE id IN ({','.join('?' * len(part))})", part))  # noqa: S608
    utterances = tuple(Utterance(r.segment_id, r.t_start_ms, r.t_end_ms, f"{r.name} — {r.role}" if r.role else r.name, r.person_id,
                                 r.shown_text, words.get(r.segment_id, ())) for r in rows)
    who: dict[int, str] = {}
    for u in utterances:
        if u.person_id is not None and u.person_id not in who:
            who[u.person_id] = u.speaker
    people = {int(p["id"]): dict(p) for p in store.people.list_people()}
    if not who:                                          # sem transcrição: os esperados do warm-up (nomes cadastrados)
        try:
            expected = [int(pid) for pid in json.loads(str(m.get("expected_people_json") or "[]"))]
        except (ValueError, TypeError):
            expected = []
        who = {pid: str(people[pid]["name"]) for pid in expected if pid in people}
    participants = tuple(who.values())
    if not participants and m.get("expected_participants"):
        participants = tuple(p.strip() for p in str(m["expected_participants"]).replace(";", ",").split(",") if p.strip())
    minutes = store.summaries.current(meeting_id, SummaryKind.MINUTES)
    actions: list[ActionInput] = []
    if minutes is not None and not minutes.get("pending_review"):
        for a in store.actions.list_for_meeting(meeting_id, summary_id=int(minutes["id"])):
            if str(a.get("status") or ActionStatus.OPEN) not in (ActionStatus.OPEN, ActionStatus.DONE):
                continue
            owner_pid = a.get("owner_person_id")
            owner = str(people[int(owner_pid)]["name"]) if owner_pid is not None and int(owner_pid) in people else a.get("owner_text")
            actions.append(ActionInput(str(a.get("text") or ""), owner, int(owner_pid) if owner_pid is not None else None, a.get("due"),
                                       a.get("t_ms"), a.get("segment_id")))
    summary = store.summaries.current(meeting_id, SummaryKind.EXECUTIVE)
    executive = "" if summary and minutes and minutes_review.outdated(summary, minutes) else store.summaries.display_text(summary)
    return MeetingInput(str(m.get("title") or m.get("title_llm") or ""), str(m.get("started_at") or "")[:10], m.get("duration_ms"),
                        participants, tuple(who), utterances, store.summaries.display_text(minutes), tuple(actions), executive)


SYNC_ATTEMPTS = 3                # PF-17: quantas vezes o `sync_text` relê quando o job vigente muda entre a leitura e a transação


def sync_text(store: Store, meeting_id: int) -> SyncResult:
    """Lê e monta FORA da transação (F5.18, PF-17: `gather` e `build_chunks` levam 65 ms por hora de reunião e, dentro do
    `BEGIN IMMEDIATE`, as legendas e as escritas do app esperavam por eles); dentro, relê o job vigente e os trechos gravados
    e compara por (tipo, `text_hash`, ocorrência; `chunk_hash.match_rows`): os mantidos ganham tempos, segmentos, pessoas e job
    novos sem perder os vetores; os novos entram (o FTS pelo gatilho); os que sumiram saem, com os vetores pela cascata. F5.18
    (PF-29): o trecho de transcrição gravado com o hash legado (com o título) é mantido e tem o hash regravado no lugar, e o
    mantido depois de renomear a reunião recebe o título novo (só a linha dele no FTS): nenhum vetor refeito nem apagado. Se o
    job vigente mudou no meio (um reprocessamento concluiu entre a leitura e a transação), recomeça, até `SYNC_ATTEMPTS` vezes;
    uma ata alterada na última tentativa impede a publicação dos trechos antigos."""
    attempt = 0
    while True:
        attempt += 1
        job_id = store.segments.current_job_id(meeting_id)     # antes do `gather` (R-02 do lote 4): um reprocessamento que
        source = minutes_review.version(store.summaries.current(meeting_id, SummaryKind.MINUTES))
        data = gather(store, meeting_id)                       # conclua entre os dois cai na releitura da transação
        if data is None:
            return SyncResult()
        built = chunker.build_chunks(data)
        with store.transaction():
            changed = source != minutes_review.version(store.summaries.current(meeting_id, SummaryKind.MINUTES))
            if changed and attempt >= SYNC_ATTEMPTS:
                raise RuntimeError("A ata mudou durante a indexação. Repita a atualização do índice.")
            if attempt < SYNC_ATTEMPTS and (changed or store.segments.current_job_id(meeting_id) != job_id):
                log.info("reunião %s: a origem mudou durante a leitura dos trechos; lendo de novo (%d de %d)", meeting_id, attempt,
                         SYNC_ATTEMPTS)
                continue
            result = _apply_chunks(store, meeting_id, job_id, built, data.date)
        log.info("reunião %s: %d trecho(s); %d mantido(s) (%d com tempos, título ou hash novos), %d novo(s), %d removido(s)", meeting_id,
                 result.total, result.kept, result.moved, result.added, result.removed)
        return result


def _apply_chunks(store: Store, meeting_id: int, job_id: int | None, built: list[Chunk], date: str) -> SyncResult:
    """O diff dos trechos montados contra os gravados e as escritas, na transação de quem chama."""
    old = store.rag.list_chunks(meeting_id)
    kept, new = chunk_hash.match_rows(old, built, date)
    kept_ids = {int(m.row["id"]) for m in kept}
    moved = [meta for meta in (_meta(m, job_id) for m in kept) if meta is not None]
    removed = [int(r["id"]) for r in old if int(r["id"]) not in kept_ids]
    added = [_insert(meeting_id, c, job_id) for c in new]
    store.rag.delete_chunks(removed)
    store.rag.update_meta(moved)
    store.rag.insert_chunks(added)
    return SyncResult(len(built), len(kept), len(added), len(removed), len(moved))


def _meta(m: chunk_hash.Match, job_id: int | None) -> ChunkMeta | None:
    """O que regravar num trecho mantido: tempos, segmentos, pessoas e job quando mudaram; o `text_hash` novo no casamento pelo
    legado (PF-29, a migração no lugar); o título quando a reunião foi renomeada (o gatilho refaz só a linha dele no FTS; o vetor
    fica, com o cabeçalho velho dentro). None = nada a regravar."""
    row, c = m.row, m.chunk
    title = c.title if str(row.get("title") or "") != c.title else None
    if title is None and not m.legacy and not _meta_changed(row, c, job_id):
        return None
    return ChunkMeta(int(row["id"]), c.t_start_ms, c.t_end_ms, c.seg_first, c.seg_last, c.person_ids, job_id,
                     c.text_hash if m.legacy else None, title)


def _meta_changed(row: RagChunkRow, c: Chunk, job_id: int | None) -> bool:
    return (row.get("t_start_ms"), row.get("t_end_ms"), row.get("seg_first"), row.get("seg_last"), row.get("person_ids"),
            row.get("job_id")) != (c.t_start_ms, c.t_end_ms, c.seg_first, c.seg_last, person_ids_json(c.person_ids), job_id)


def _insert(meeting_id: int, c: Chunk, job_id: int | None) -> ChunkInsert:
    return ChunkInsert(meeting_id, str(c.kind), c.t_start_ms, c.t_end_ms, c.seg_first, c.seg_last, c.title, c.speakers, c.person_ids,
                       c.text, c.text_hash, job_id)


EDIT_DELAY_S = 30.0                  # edição de falantes, título, ata ou ações: o `index` espera 30 s sem edição (R5-07)


def auto_index_enabled(store: Store) -> bool:
    """`rag.auto_index` (Q1): "vetores automáticos" (o custo dos embeddings). Desligado, os jobs `index` continuam e gravam
    trechos e FTS (locais e grátis); só a etapa de vetores fica de fora, salvo no pedido forçado ("reindexar")."""
    from ..config.defaults import SPECS

    return bool(store.get(SPECS["rag.auto_index"]))


def enqueue_index(store: Store, meeting_id: int, reason: str, *, force: bool = False, delay_s: float | None = None,
                  now: str | None = None) -> int | None:
    """Ponto único de entrada do `index` (F5A-04): um pendente por reunião; devolve o id do job novo, ou None quando já havia
    um pendente (que fica com a espera e o `force` deste pedido). `delay_s` é a espera durável das edições (R5-07): o job
    entra já, com "não antes de" agora + `delay_s`, renovado a cada edição; 0 tira a espera ("Concluir", fechar a revisão).
    `force` é o pedido do usuário ("reindexar", L5): pede os vetores mesmo com os vetores automáticos desligados."""
    job_id = store.jobs.enqueue_index(meeting_id, reason, force=force, delay_s=delay_s, now=now)
    if job_id is not None:
        log.info("reunião %s: índice na fila (job %s, %s%s)", meeting_id, job_id, reason,
                 f", espera {delay_s:.0f} s" if delay_s else "")
    return job_id


def model_confirmed(store: Store, key: str) -> bool:
    """A varredura pode completar o modelo nas reuniões antigas? Os pagos, como o `RagRepo.model_confirmed` diz (o primeiro
    do índice ou o "reindexar agora", R5-09); o local, só depois do "Reindexar agora" (F5.1 Q3: a varredura sozinha ocuparia
    a CPU por minutos sem o usuário pedir, mesmo sendo o primeiro modelo do índice)."""
    if is_local(key):
        row = store.rag.get_model(key)
        return bool(row is not None and row.get("backfill"))
    return store.rag.model_confirmed(key)


def sweep(store: Store, should_stop: Callable[[], bool] | None = None) -> int:
    """Varredura da abertura (F5A-12): reuniões com pipeline concluído e nenhum trecho (todo índice grava ao menos o trecho
    `reuniao`, logo a reunião sem fala não volta a cada abertura), reuniões cujo último `index` terminou em erro (uma vez por
    abertura, R5-07), as que adiaram os vetores do local durante uma gravação (F5.1 A-07: também ao parar ou cancelar a gravação,
    sem exigir modelo confirmado), as em que o local falhou de passagem (R10-04: memória, carga; uma tentativa por varredura,
    sem laço) e, só com os vetores automáticos ligados, o embedder pronto e o modelo confirmado (`model_confirmed`), as que têm
    trecho sem vetor dele (as anteriores à F5, as que ficaram sem rede) e, uma vez, as com voz sem pessoa nos trechos (F5.5,
    `voice_sweep`). `should_stop` (a saída do app) interrompe entre as consultas e as reuniões (R5-02). Devolve os `index` novos."""
    stop = should_stop or (lambda: False)
    meetings = set(store.rag.meetings_without_chunks())
    if stop():
        return 0
    meetings |= {*store.jobs.failed_index_meetings(), *store.jobs.deferred_index_meetings(), *store.jobs.retry_index_meetings()}
    if stop():
        return 0
    status = embedder_status(store)
    voices: set[int] | None = None                       # F5.5 (A-16): a varredura única, só sob o portão dos vetores (P-02)
    if auto_index_enabled(store) and status.ready and status.model_key and model_confirmed(store, status.model_key):
        store.rag.mark_backfill(status.model_key, parse_model_key(status.model_key)[2])   # o primeiro fica confirmado de vez
        meetings |= set(store.rag.meetings_missing_vectors(status.model_key)) | ((voices := voice_sweep.pending(store)) or set())
    n = 0
    for mid in sorted(meetings):
        if stop():
            log.info("varredura do índice interrompida (saída do app) depois de %d reunião(ões)", n)
            break
        n += enqueue_index(store, mid, "sweep") is not None
    else:                                                # a volta completa, sem `should_stop`: só então a marca (A-16)
        voice_sweep.done(store, voices)
    if n:
        log.info("varredura do índice: %d reunião(ões) na fila", n)
    return n


# ---------------------------------------------------------------- "completar" e "reindexar" (L5, comportamento 4)
CHARS_PER_TOKEN_EMBED = 4.0          # tokens ≈ caracteres da entrada do embedding ÷ 4 (estimativa antes de pedir)
DEFAULT_BATCH_S = 2.0                # sem lote medido em `llm_calls`, 2 s por lote de 64


@dataclass(frozen=True, slots=True)
class ReindexEstimate:
    """O que "reindexar" (ou completar) custaria no modelo ativo: os trechos sem vetor dele, tokens, US$ e minutos."""
    model_key: str | None
    ready: bool
    reason: str
    chunks: int = 0                  # trechos sem vetor do modelo ativo
    meetings: int = 0                # reuniões com algum desses trechos
    without_chunks: int = 0          # reuniões processadas ainda sem trechos (o FTS é grátis; os vetores delas vêm depois)
    tokens: int = 0
    cost_usd: float | None = None    # None = sem preço cadastrado para o modelo
    batches: int = 0
    seconds: float = 0.0
    measured: bool = False           # latência dos lotes medida (`rag_embed`) ou o padrão de 2 s (0,19 s por trecho no local)

    @property
    def local(self) -> bool:
        """O embedder local (F5.1): sem custo; os textos "com custo" ficam só para os pagos (A-05)."""
        return is_local(self.model_key)

    def text(self) -> str:
        """"1.234 trechos sem vetor em 12 reuniões · ≈ 456.789 tokens · ≈ US$ 0,07 · ≈ 3 min" (o que as Configurações mostram);
        no local, "1.234 trechos sem vetor em 12 reuniões · sem custo · ≈ 4 min nesta máquina"."""
        from ..llm.costs import fmt_usd

        if not self.chunks:
            base = "nenhum trecho sem vetor do modelo ativo"
        elif self.local:
            base = (f"{_n(self.chunks)} {'trecho' if self.chunks == 1 else 'trechos'} sem vetor em {self.meetings} "
                    f"{'reunião' if self.meetings == 1 else 'reuniões'} · sem custo · ≈ {_duration(self.seconds)} nesta máquina"
                    + ("" if self.measured else f" (pela estimativa de {LOCAL_CHUNK_S:.2f} s por trecho)".replace(".", ",")))
        else:
            cost = f"≈ {fmt_usd(self.cost_usd)}" if self.cost_usd is not None else "sem preço cadastrado"
            minutes = max(1, round(self.seconds / 60)) if self.seconds else 0
            base = (f"{_n(self.chunks)} {'trecho' if self.chunks == 1 else 'trechos'} sem vetor em {self.meetings} "
                    f"{'reunião' if self.meetings == 1 else 'reuniões'} · ≈ {_n(self.tokens)} tokens · {cost} · ≈ {minutes} min"
                    + ("" if self.measured else " (pela estimativa de 2 s por lote)"))
        if self.without_chunks and self.ready:          # completar e reindexar pedem os vetores delas também (`force`, R8-05)
            base += f"; mais {plural(self.without_chunks, 'reunião', 'reuniões')} ainda sem trechos, que também recebem vetores"
            base += "" if self.local else " (o custo delas só se sabe depois do corte em trechos)"   # R10-07: o local, sem custo
        elif self.without_chunks:
            base += f"; mais {plural(self.without_chunks, 'reunião', 'reuniões')} ainda sem trechos (entram com o índice por palavra)"
        return base


def _n(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def _duration(seconds: float) -> str:
    """"40 s" abaixo de um minuto, senão "3 min" (o local é rápido: uma reunião leva segundos)."""
    return f"{max(1, round(seconds))} s" if seconds < 59.5 else f"{round(seconds / 60)} min"


def local_seconds_per_chunk(store: Store, model: str, last: int = 20) -> float | None:
    """Segundos por trecho medidos nos últimos lotes do local (`rag_embed`, `batch:N` com a latência do lote; A-05: a
    estimativa usa o próprio modelo assim que ele tiver medida); None sem lote medido."""
    from ..llm.types import LlmTask

    rows = store._q("SELECT latency_ms, strategy FROM llm_calls WHERE status = ? AND task = ? AND model = ? AND strategy LIKE ? "
                    "ORDER BY id DESC LIMIT ?", (str(LlmCallStatus.OK), str(LlmTask.RAG_EMBED), model, "batch:%", int(last)))
    total_ms = 0.0
    chunks = 0
    for latency, strategy in rows:
        try:
            n = int(str(strategy).removeprefix("batch:"))
        except ValueError:
            continue
        if n > 0:
            total_ms += float(latency or 0)
            chunks += n
    return total_ms / chunks / 1000 if chunks else None


def reindex_estimate(store: Store) -> ReindexEstimate:
    """A estimativa do "reindexar tudo" e da troca do embedder (L5, comportamento 4): os trechos sem vetor do modelo ativo
    (os que já têm vetor ficam: só os que faltam são pedidos), tokens ≈ caracteres da entrada ÷ 4, custo pela tabela de
    preços do modelo e minutos pelos lotes de 64 de cada reunião (sob `llm.max_parallel`) e pela latência média dos lotes
    já medidos do modelo (`rag_embed`, `batch:`), ou 2 s por lote sem medida. O local (F5.1, A-05): custo 0 e os segundos
    por trecho medidos no próprio modelo, ou 0,19 s por trecho sem medida. Só leitura."""
    from ..config.defaults import SPECS
    from ..llm.costs import price_for
    from ..llm.types import LlmTask

    status = embedder_status(store)
    without = len(store.rag.meetings_without_chunks())
    if status.model_key is None:
        return ReindexEstimate(None, False, status.reason, without_chunks=without)
    stats = store.rag.missing_stats(status.model_key)
    chunks = sum(n for _mid, n, _chars in stats)
    tokens = math.ceil(sum(chars for _mid, _n, chars in stats) / CHARS_PER_TOKEN_EMBED)
    kind, model, _dim = parse_model_key(status.model_key)
    if kind == LOCAL:
        per_chunk = local_seconds_per_chunk(store, model)
        batches = sum(math.ceil(n / local_embed.BATCH) for _mid, n, _chars in stats)
        return ReindexEstimate(status.model_key, status.ready, status.reason, chunks, len(stats), without, tokens, 0.0, batches,
                               chunks * (per_chunk if per_chunk is not None else LOCAL_CHUNK_S), per_chunk is not None)
    price = price_for(store.providers.list_prices(kind), kind, model)
    cost = round(tokens * price.input_usd_m / 1_000_000, 6) if price is not None else None
    parallel = max(1, int(store.get(SPECS["llm.max_parallel"])))
    batches = sum(math.ceil(n / EMBED_BATCH) for _mid, n, _chars in stats)
    rounds = sum(math.ceil(math.ceil(n / EMBED_BATCH) / parallel) for _mid, n, _chars in stats)
    latency = store.llm_calls.avg_latency_ms(task=str(LlmTask.RAG_EMBED), model=model, strategy_prefix="batch:")
    per_batch = latency / 1000 if latency else DEFAULT_BATCH_S
    return ReindexEstimate(status.model_key, status.ready, status.reason, chunks, len(stats), without, tokens, cost, batches,
                           rounds * per_batch, latency is not None)


def complete_index(store: Store) -> int:
    """"Completar índice" (L5): põe na fila, com `force` (vale com os vetores automáticos desligados), as reuniões com trecho
    sem vetor do modelo ativo e as processadas ainda sem trechos. Não confirma o modelo para a varredura (isso é do
    "reindexar tudo", que mostra a estimativa antes). Devolve quantos `index` novos entraram."""
    status = embedder_status(store)
    meetings = set(store.rag.meetings_without_chunks())
    if status.ready and status.model_key:
        meetings |= set(store.rag.meetings_missing_vectors(status.model_key))
    return sum(1 for mid in sorted(meetings) if enqueue_index(store, mid, "reindex", force=True) is not None)


def reindex_all(store: Store) -> int:
    """"Reindexar agora" (L5): confirma o modelo ativo para completar as reuniões antigas (a varredura passa a pedir os
    vetores dele, R5-09) e põe todas as reuniões processadas na fila com `force` (vale mesmo com os vetores automáticos
    desligados). Devolve quantos `index` novos entraram (os já pendentes ficam com o `force`)."""
    status = embedder_status(store)
    if status.model_key:
        store.rag.mark_backfill(status.model_key, parse_model_key(status.model_key)[2])
    return sum(1 for mid in store.rag.processed_meetings() if enqueue_index(store, mid, "reindex", force=True) is not None)


__all__ = [
    "AUTO_OFF",
    "DEFERRED",
    "EDIT_DELAY_S",
    "EMBED_DIM",
    "EMBED_DIMS",
    "LOCAL",
    "EmbedderStatus",
    "FillResult",
    "ReindexEstimate",
    "SyncResult",
    "_checked",
    "_reason",
    "auto_index_enabled",
    "complete_index",
    "embedder_status",
    "enqueue_index",
    "fill_vectors",
    "gather",
    "is_local",
    "local_seconds_per_chunk",
    "model_confirmed",
    "model_key",
    "parse_model_key",
    "refresh_mu",
    "reindex_all",
    "reindex_estimate",
    "sweep",
    "sync_text",
]
