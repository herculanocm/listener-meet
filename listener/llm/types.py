"""Tipos da camada de LLM (F3, `specs/llm-contrato.md`): tudo `frozen, slots`, enumerações `StrEnum`. Nenhum SDK entra aqui.
Os estados do domínio que o banco guarda (`SummaryKind`, `ActionStatus`, `DecisionSource`...) moram em `model.py` e são
reexportados para quem só conhece esta camada."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import numpy as np

from ..model import (ActionStatus, ChatRole, DecisionSource, Evidence, LlmCallStatus, RatingReason, SuggestKind, SuggestMode,
                     SuggestStatus, SummaryKind, SummaryStatus)

__all__ = ["LLM_JOB_TASKS", "TASK_CLASS", "TASK_REASONING", "ActionStatus", "AudioPart", "Capability", "ChatRole", "Completion",
           "ConnectionTest", "DecisionSource", "EmbedTask", "Embeddings", "Evidence", "ImagePart", "LlmCallStatus", "LlmTask", "Message",
           "ModelClass", "ModelInfo", "ProviderKind", "RatingReason", "Reasoning", "Request", "Role", "SuggestKind", "SuggestMode",
           "SuggestStatus", "SummaryKind", "SummaryStatus", "Usage"]


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class Capability(StrEnum):
    TEXT = "text"
    JSON = "json"
    AUDIO_IN = "audio_in"
    IMAGE_IN = "image_in"          # F5.21: imagem na entrada (a tela das sugestões ao vivo)
    EMBEDDINGS = "embeddings"
    STREAMING = "streaming"
    COUNT_TOKENS = "count_tokens"
    CACHE = "cache"


class LlmTask(StrEnum):
    GLOSSARY = "glossary"
    IDENTIFY = "identify"
    MINUTES = "minutes"
    EXECUTIVE = "executive"
    PRE_SUMMARY = "pre_summary"
    TITLE = "title"
    REVISE = "revise"
    TRANSCRIBE = "transcribe"
    CHAT = "chat"
    TEST = "test"
    PARTIAL = "partial"            # F4: resumo parcial ao vivo
    RAG_EMBED = "rag_embed"        # F5: embeddings do índice (um registro em `llm_calls` por lote)
    RAG_CHAT = "rag_chat"          # F5: chat sobre todas as reuniões
    RAG_SQL = "rag_sql"            # F5.10: cada rodada de "Perguntar à base" (consultas SQL e buscas, em JSON)
    RAG_ANSWER = "rag_answer"      # F5.10: a resposta de "Perguntar à base", em streaming
    SUGGEST = "suggest"            # F5.20: as sugestões ao vivo do que falar, a pedido, em streaming
    SUGGEST_MEMO = "suggest_memo"  # F5.20: o memorando do que o usuário prefere nas sugestões, ao parar a gravação
    MINUTES_MEMO = "minutes_memo"  # F6.2 (D-124): o memorando do que o usuário prefere nas atas e títulos


class Reasoning(StrEnum):
    NONE = "none"
    LOW = "low"
    HIGH = "high"


class ProviderKind(StrEnum):
    GEMINI = "gemini"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    LOCAL = "local"                # F5.1: só embeddings (e5-small na CPU, `llm/local_embed.py`), sem chave nem custo


class EmbedTask(StrEnum):
    DOCUMENT = "document"
    QUERY = "query"


class ModelClass(StrEnum):
    FAST = "fast"
    STRONG = "strong"


# Classe de modelo e raciocínio por tarefa (contrato "Prompts"; F3A-45): rápido nas leves, forte nas que decidem
TASK_CLASS: dict[LlmTask, ModelClass] = {
    LlmTask.GLOSSARY: ModelClass.FAST, LlmTask.TITLE: ModelClass.FAST, LlmTask.PRE_SUMMARY: ModelClass.FAST,
    LlmTask.REVISE: ModelClass.FAST, LlmTask.TRANSCRIBE: ModelClass.FAST, LlmTask.CHAT: ModelClass.FAST, LlmTask.TEST: ModelClass.FAST,
    LlmTask.PARTIAL: ModelClass.FAST, LlmTask.RAG_EMBED: ModelClass.FAST, LlmTask.RAG_CHAT: ModelClass.FAST,   # F5 Q11: o rápido
    LlmTask.RAG_SQL: ModelClass.FAST, LlmTask.RAG_ANSWER: ModelClass.FAST,      # F5.10 (D-073): o forte nas rodadas, por opção
    LlmTask.SUGGEST: ModelClass.FAST, LlmTask.SUGGEST_MEMO: ModelClass.FAST,     # F5.20: o rápido (a latência manda)
    LlmTask.MINUTES_MEMO: ModelClass.FAST,                                       # F6.2: memorando de estilo da ata
    LlmTask.IDENTIFY: ModelClass.STRONG, LlmTask.MINUTES: ModelClass.STRONG, LlmTask.EXECUTIVE: ModelClass.STRONG,
}
TASK_REASONING: dict[LlmTask, Reasoning] = {t: (Reasoning.LOW if c == ModelClass.STRONG else Reasoning.NONE) for t, c in TASK_CLASS.items()}
# as tarefas do job `llm` da reunião (a estimativa da fila mede só elas, não os vetores nem o chat, R5-05)
LLM_JOB_TASKS: tuple[LlmTask, ...] = (LlmTask.IDENTIFY, LlmTask.MINUTES, LlmTask.EXECUTIVE, LlmTask.PRE_SUMMARY, LlmTask.TITLE,
                                      LlmTask.REVISE)


BYTES_PER_SECOND = {"audio/wav": 32_000, "audio/x-wav": 32_000, "audio/flac": 12_000, "audio/mpeg": 16_000, "audio/mp3": 16_000}


@dataclass(frozen=True, slots=True)
class AudioPart:
    data: bytes
    mime: str                      # "audio/flac", "audio/wav"
    label: str                     # "voz SPK_3, trecho 1"

    @property
    def seconds(self) -> float:
        """Duração estimada pelo tamanho (16 kHz mono: WAV 32 kB/s; FLAC ≈ 12 kB/s [exp]); só para custo prévio e o fake."""
        return len(self.data) / BYTES_PER_SECOND.get(self.mime, 12_000)


@dataclass(frozen=True, slots=True)
class ImagePart:
    """F5.21: uma imagem na mensagem (a tela das sugestões ao vivo), já reduzida e em JPEG. O rótulo vai ao pedido guardado
    e ao log no lugar dos bytes, e nunca é o título de uma janela."""
    data: bytes
    mime: str                      # "image/jpeg"
    width: int
    height: int
    label: str                     # "tela: janela do Teams"

    def describe(self) -> str:
        return f"{self.label}, {self.width}x{self.height}, {len(self.data) // 1024} kB"


@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    text: str
    audio: tuple[AudioPart, ...] = ()
    images: tuple[ImagePart, ...] = ()       # F5.21


@dataclass(frozen=True, slots=True)
class Request:
    task: LlmTask
    model: str
    messages: tuple[Message, ...]
    json_schema: Mapping[str, Any] | None = None
    temperature: float = 0.2
    max_output_tokens: int = 8192
    reasoning: Reasoning = Reasoning.NONE
    timeout_s: float = 120.0
    cache_prefix: bool = False     # a primeira mensagem de usuário é um prefixo estável (transcrição): cache dos provedores

    @property
    def text_chars(self) -> int:
        return sum(len(m.text) for m in self.messages)

    @property
    def audio_seconds(self) -> float:
        """Estimativa da duração do áudio anexado pelo tamanho e pelo tipo; só para custo prévio."""
        return sum(a.seconds for m in self.messages for a in m.audio)

    @property
    def image_count(self) -> int:
        return sum(len(m.images) for m in self.messages)

    def with_messages(self, messages: tuple[Message, ...]) -> Request:
        return Request(self.task, self.model, messages, self.json_schema, self.temperature, self.max_output_tokens, self.reasoning,
                       self.timeout_s, self.cache_prefix)


@dataclass(frozen=True)
class Usage:
    """Sem `slots`: as chamadas de uma soma (`parts`) moram fora dos campos, e assim a igualdade e o JSON gravado
    (`store.core.json_default`, pelo `asdict`) seguem só com os tokens (a revisão de 03/11)."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    audio_tokens: int = 0
    cache_write_tokens: int = 0    # parte de `input_tokens` gravada no cache (a Anthropic cobra 1,25 vez a entrada, F3.1 R3-10)

    @property
    def parts(self) -> tuple[Usage, ...]:
        """As chamadas somadas (o reenvio e o fallback); vazio fora de uma soma. O pedido longo do Haiku 5.5 se cobra por
        chamada (`costs.cost_usd`)."""
        calls: tuple[Usage, ...] = self.__dict__.get("_parts", ())
        return calls

    def __add__(self, other: Usage) -> Usage:
        total = Usage(self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens,
                      self.cached_tokens + other.cached_tokens, self.audio_tokens + other.audio_tokens,
                      self.cache_write_tokens + other.cache_write_tokens)
        calls = tuple(u for u in (*(self.parts or (self,)), *(other.parts or (other,))) if u != Usage())
        object.__setattr__(total, "_parts", calls)        # congelado: o atributo fora dos campos só se grava assim
        return total


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    data: Mapping[str, Any] | None
    usage: Usage
    model: str
    latency_ms: int
    finish: str = "stop"           # stop, length, blocked, tool, unknown
    raw_id: str | None = None


@dataclass(frozen=True, slots=True)
class ModelInfo:
    id: str
    display_name: str
    input_limit: int
    output_limit: int
    capabilities: frozenset[Capability]
    price_ref: str = ""            # família de preço em `llm_prices` (ex.: gemini-2.5-flash)

    def has(self, cap: Capability) -> bool:
        return cap in self.capabilities


@dataclass(frozen=True, slots=True)
class ConnectionTest:
    ok: bool
    latency_ms: int
    model: str
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Embeddings:
    model: str
    dim: int
    vectors: np.ndarray = field(repr=False)     # float32 (n, dim)
    usage: Usage = Usage()
