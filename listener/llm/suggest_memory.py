"""F6.1 (D-122): micro-RAG local ao vivo para as sugestões. Extrai termos significativos do `nudge`, das últimas legendas e do
objetivo e consulta o FTS5 local (`query_vector=None`, zero rede, zero custo), excluindo a reunião atual, para injetar até
três trechos históricos compactos (`- [R<id> dd/mm/aaaa] <trecho>`) em `SuggestCtx.memory`.

O log leva apenas ids, contagens e tipos de erro; nunca a consulta, falas, trechos nem nomes (D-053, D-057)."""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..rag.fts import STOPWORDS, fold
from ..rag.search import search
from ..store.rag import SearchFilters
from .suggest_compact import clip

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("llm.suggest_memory")

DEFAULT_MAX_TERMS = 8
DEFAULT_MAX_ITEMS = 3
DEFAULT_MAX_CHARS = 900
RECENT_CAPTIONS = 20
MIN_TERM_LEN = 3
ITEM_MAX_CHARS = 280
WORD_RE = re.compile(r"[^\W_]+")

_EXTRA_STOPWORDS = frozenset({
    "nao", "sim", "ok", "okay", "tudo", "aqui", "ali", "bem", "bom", "boa", "dia", "tarde", "noite", "entao", "agora",
    "gente", "coisa", "coisas", "fazer", "fazendo", "feito", "falar", "falando", "disse", "acho", "achar", "pode", "podemos",
    "vamos", "quero", "temos", "tinha", "estava", "mais", "menos", "muito", "muita", "tambem", "ainda", "depois", "antes",
    "tipo", "vai", "vou", "ter", "tem", "just", "like", "yeah", "yes", "not", "have", "has", "had", "will", "would", "could",
    "should", "can", "may", "might", "our", "your", "they", "them", "their", "she", "his", "her", "him", "into", "out",
    "very", "also", "more", "some", "any", "all", "being", "there", "here", "then", "than", "now", "well", "get", "got",
    "let", "see", "say", "said", "think", "know", "want", "need", "make", "going",
})
MEMORY_STOPWORDS = STOPWORDS | _EXTRA_STOPWORDS


def _collect_terms(text: str, seen: set[str], out: list[str], limit: int) -> None:
    """Adiciona palavras significativas (>= 3 chars, fora das stopwords) em `out`, sem duplicar por forma dobrada."""
    if len(out) >= limit or not text:
        return
    for raw in WORD_RE.findall(text):
        key = fold(raw)
        if len(key) < MIN_TERM_LEN or key in MEMORY_STOPWORDS or key in seen:
            continue
        seen.add(key)
        out.append(raw)
        if len(out) >= limit:
            return


def extract_query(captions: Sequence[Mapping[str, Any]], nudge: str = "", goal: str = "",
                  max_terms: int = DEFAULT_MAX_TERMS) -> str:
    """Extrai termos significativos do `nudge`, das últimas legendas (mais recentes primeiro) e do `goal`."""
    if max_terms <= 0:
        return ""
    seen: set[str] = set()
    picked: list[str] = []
    _collect_terms(nudge, seen, picked, max_terms)
    for row in reversed(captions[-RECENT_CAPTIONS:]):
        _collect_terms(str(row.get("text") or ""), seen, picked, max_terms)
        if len(picked) >= max_terms:
            break
    _collect_terms(goal, seen, picked, max_terms)
    return " ".join(picked[:max_terms])


def _fmt_date(iso: str) -> str:
    """Converte `AAAA-MM-DD` para `dd/mm/aaaa`; devolve vazio sem data válida."""
    s = (iso or "").strip()[:10]
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return f"{s[8:10]}/{s[5:7]}/{s[0:4]}"
    return s


def retrieve_memory(store: Store, meeting_id: int, captions: Sequence[Mapping[str, Any]], *, nudge: str = "", goal: str = "",
                    max_items: int = DEFAULT_MAX_ITEMS, max_chars: int = DEFAULT_MAX_CHARS) -> str | None:
    """Busca FTS5 puramente local em reuniões anteriores (zero rede/custo) e formata até `max_items` trechos compactos."""
    if max_items <= 0 or max_chars <= 0:
        return None
    query = extract_query(captions, nudge=nudge, goal=goal)
    if not query:
        return None
    try:
        res = search(store, query, SearchFilters(exclude_meeting_ids=(int(meeting_id),)), query_vector=None, k=12, per_meeting=2,
                     snippets=False)
    except Exception as e:
        log.warning("reunião %s: micro-RAG local falhou (%s)", meeting_id, type(e).__name__)
        return None
    lines: list[str] = []
    seen_texts: set[str] = set()
    total = 0
    for hit in res.hits:
        if len(lines) >= max_items or hit.meeting_id == int(meeting_id):
            continue
        flat = " ".join((hit.text or "").split())
        norm = fold(flat)
        if not norm or norm in seen_texts:
            continue
        date = _fmt_date(hit.meeting_date)
        prefix = f"- [R{hit.meeting_id} {date}] " if date else f"- [R{hit.meeting_id}] "
        sep = 1 if lines else 0
        avail = max_chars - total - sep - len(prefix)
        if avail < 12:
            break
        body = clip(flat, min(ITEM_MAX_CHARS, avail))
        line = f"{prefix}{body}"
        if total + sep + len(line) > max_chars:
            break
        seen_texts.add(norm)
        lines.append(line)
        total += sep + len(line)
    if not lines:
        return None
    log.debug("reunião %s: micro-RAG local retornou %d trecho(s), %d caracteres", meeting_id, len(lines), total)
    return "\n".join(lines)


__all__ = ["DEFAULT_MAX_CHARS", "DEFAULT_MAX_ITEMS", "DEFAULT_MAX_TERMS", "MEMORY_STOPWORDS", "extract_query", "retrieve_memory"]
