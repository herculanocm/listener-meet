"""Protocolo de entrega em fluxo HTTP com `Range`/`ETag` para áudio e forma de onda (F6.3, 0A.6 / Contratos 6 e 7).

Na Onda 0 embrulha `meetings_api.get_audio_wav` e `meetings_api.get_waveform`; o Lote 1B substitui o miolo pela
decodificação sob demanda com cache LRU sem alterar o contrato externo.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

STREAM_CHUNK_BYTES = 65_536


class RangeNotSatisfiableError(ValueError):
    """Cabeçalho `Range` inválido ou fora dos limites do recurso (HTTP 416)."""

    def __init__(self, total: int, message: str = "faixa fora do arquivo") -> None:
        self.total = total
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class StreamBody:
    """Resposta HTTP em fluxo por faixa de bytes (F6.3, Contrato 6)."""

    total: int
    etag: str
    content_type: str
    iter_range: Callable[[int, int], Iterator[bytes]]


def parse_byte_range(header: str | None, total: int) -> tuple[int, int] | None:
    """Valida `Range: bytes=...` e devolve `(start, end)` inclusivos, ou `None` sem cabeçalho."""
    if header is None or not header.strip():
        return None
    if total <= 0:
        raise RangeNotSatisfiableError(total)
    unit, sep, spec = header.strip().partition("=")
    if sep != "=" or unit.strip().lower() != "bytes" or "," in spec:
        raise RangeNotSatisfiableError(total)
    a_raw, dash, b_raw = spec.strip().partition("-")
    if dash != "-":
        raise RangeNotSatisfiableError(total)
    a_s, b_s = a_raw.strip(), b_raw.strip()
    if not a_s and not b_s:
        raise RangeNotSatisfiableError(total)
    if not a_s:
        if not b_s.isdigit():
            raise RangeNotSatisfiableError(total)
        suffix = int(b_s)
        if suffix <= 0:
            raise RangeNotSatisfiableError(total)
        return max(0, total - suffix), total - 1
    if not a_s.isdigit():
        raise RangeNotSatisfiableError(total)
    start = int(a_s)
    if start >= total:
        raise RangeNotSatisfiableError(total)
    if not b_s:
        return start, total - 1
    if not b_s.isdigit():
        raise RangeNotSatisfiableError(total)
    end = int(b_s)
    if start > end:
        raise RangeNotSatisfiableError(total)
    return start, min(end, total - 1)


def _meeting_audio_etag(rt: ServiceRuntime, meeting_id: int) -> str:
    m = rt.store.get_meeting(meeting_id)
    if m is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    chunks = rt.store.list_chunks(meeting_id)
    nchunks = len(chunks)
    maxidx = max((int(c.get("idx") or 0) for c in chunks), default=-1)
    duration_ms = int(m.get("duration_ms") or 0)
    return f'"a{meeting_id}-{nchunks}-{maxidx}-{duration_ms}"'


def stream_meeting_audio(rt: ServiceRuntime, meeting_id: int, query: dict[str, str],
                         headers: Mapping[str, str] | None = None) -> StreamBody | tuple[str, bytes]:
    """Entrega o WAV completo em `StreamBody` ou trecho curto (`t0_ms`/`t1_ms`/`channel`) em `bytes` (F6.3, 0A.6)."""
    from . import meetings_api

    del headers
    if any(k in query for k in ("t0_ms", "t1_ms", "channel")):
        return ("audio/wav", meetings_api.get_audio_wav(rt, meeting_id, query))
    etag = _meeting_audio_etag(rt, meeting_id)
    data = meetings_api.get_audio_wav(rt, meeting_id, query)

    def _iter_range(start: int, end: int) -> Iterator[bytes]:
        view = memoryview(data)[start:end + 1]
        for offset in range(0, len(view), STREAM_CHUNK_BYTES):
            yield bytes(view[offset:offset + STREAM_CHUNK_BYTES])

    return StreamBody(total=len(data), etag=etag, content_type="audio/wav", iter_range=_iter_range)


def get_meeting_waveform(rt: ServiceRuntime, meeting_id: int, query: dict[str, str]) -> dict[str, Any]:
    """Embrulha a forma de onda atual na Onda 0 (F6.3, 0A.6 / Contrato 7)."""
    from . import meetings_api

    return meetings_api.get_waveform(rt, meeting_id, query)
