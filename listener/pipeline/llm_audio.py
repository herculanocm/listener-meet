"""`LLMAudioTranscriber` (D-020, F3 item 9): implementa `Transcriber` com um provedor de LLM que aceita áudio nativo.
F5.28: mantém o `LLMProvider` e o event loop reutilizáveis entre janelas (`LlmSession`), fechados em `close()`/`release()`;
FLAC 16 kHz mono (Gemini aceita até 20 MB em linha; 10 min ≈ 8 a 10 MB [exp]); provedores sem FLAC recebem WAV em janelas
de até 5 min. A saída (falas com tempos relativos) vira `Word`s interpoladas: o `Segmenter` decide o falante pelo centro de
cada palavra (uma fala de 15 s com dois falantes iria inteira para um só). `name = llm:<provedor>:<modelo>`;
`language_prob = 0,9` fixa [chute]."""
from __future__ import annotations

import asyncio
import io
import sys
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any, Self

import numpy as np

from ..capture.audio import encode_flac, to_int16
from ..llm import prompts
from ..llm.base import LLMProvider, ProviderUnavailableError
from ..llm.chat_task import LlmSession
from ..llm.types import AudioPart, Capability, LlmTask, ProviderKind, Request
from ..log import get_logger
from .base import PermanentError, Progress
from .jobbase import JobCancelledError
from .types import AudioWindow, TranscriptWindow, Word

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("pipeline.llm_audio")

FLAC_PROVIDERS = frozenset({ProviderKind.GEMINI})
WAV_WINDOW_S = 300
LANGUAGE_PROB = 0.9
MAX_INLINE_BYTES = 20_000_000


def encode_wav(mono: np.ndarray, sample_rate: int) -> bytes:
    import soundfile as sf

    buf = io.BytesIO()
    with sf.SoundFile(buf, mode="w", samplerate=int(sample_rate), channels=1, format="WAV", subtype="PCM_16") as f:
        f.write(to_int16(mono))
    return buf.getvalue()


def interpolate_words(utterances: list[dict[str, Any]], t0_ms: int, t1_ms: int) -> tuple[tuple[Word, ...], int]:
    """Palavras com tempos espaçados igualmente dentro de cada fala (F3A-40); devolve também os ms de fala."""
    words: list[Word] = []
    speech = 0
    for u in utterances:
        try:
            a, b = int(float(u["start_s"]) * 1000), int(float(u["end_s"]) * 1000)
        except (KeyError, TypeError, ValueError):
            continue
        text = str(u.get("text") or "").strip()
        if not text or b <= a:
            continue
        a, b = max(0, a), min(b, t1_ms - t0_ms)
        if b <= a:
            continue
        speech += b - a
        toks = text.split()
        step = (b - a) / len(toks)
        for i, tok in enumerate(toks):
            ws = t0_ms + round(a + i * step)
            we = t0_ms + round(a + (i + 1) * step)
            words.append(Word(ws, max(ws + 1, we - 1), tok, LANGUAGE_PROB))
    return tuple(words), speech


class LLMAudioTranscriber:
    """`Transcriber` sobre `LLMProvider.complete` com `AudioPart`; `provider_factory` cria o provedor dentro do event loop.
    F5.6 L2 (A-26): `instructions` são as do usuário para a tarefa (None = as do app), lidas ao montar o transcritor; a
    transcrição não grava `llm_calls`: a marca vai ao log, pelo hash (A-46), e ao `timings_json` do job (revisão, R-06:
    `prompt_version`, que o runner grava na etapa; o `name` fica igual, porque é a chave da velocidade medida)."""

    def __init__(self, provider_factory: Callable[[], LLMProvider], kind: ProviderKind, model: str, provider_id: str = "",
                 instructions: str | None = None):
        self.provider_factory = provider_factory
        self.kind = kind
        self.model = model
        self.instructions = instructions
        mine = (instructions or "").strip()
        self.prompt_version = prompts.prompt_version(LlmTask.TRANSCRIBE, mine) if mine else ""
        self.name = f"llm:{provider_id or kind}:{model}"
        self.calls: list[tuple[int, int, str]] = []          # (idx, bytes de áudio, mime)
        self._session = LlmSession(provider_factory)         # F5.28: reusa loop e cliente entre janelas do job

    def close(self) -> None:
        """Fecha o `LLMProvider` e o event loop reutilizáveis (idempotente)."""
        self._session.close()

    def release(self) -> None:
        """Compatível com `PipelineDeps.release()`."""
        self.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __del__(self) -> None:
        if not sys.is_finalizing():
            with suppress(Exception):
                self.close()

    def _encode(self, window: AudioWindow) -> list[tuple[AudioPart, int, int]]:
        """[(parte, t0 relativo ms, t1 relativo ms)]: FLAC inteiro, ou WAV em fatias de 5 min para quem não aceita FLAC."""
        samples = np.asarray(window.samples, dtype=np.float32).reshape(-1)
        if self.kind in FLAC_PROVIDERS:
            data = encode_flac(samples, window.sample_rate)
            if len(data) <= MAX_INLINE_BYTES:
                return [(AudioPart(data, "audio/flac", "janela"), 0, window.duration_ms)]
        out: list[tuple[AudioPart, int, int]] = []
        step = WAV_WINDOW_S * window.sample_rate
        for i in range(0, max(1, len(samples)), step):
            chunk = samples[i:i + step]
            if not len(chunk):
                break
            t0 = int(i * 1000 / window.sample_rate)
            out.append((AudioPart(encode_wav(chunk, window.sample_rate), "audio/wav", f"janela parte {len(out) + 1}"), t0,
                        t0 + int(len(chunk) * 1000 / window.sample_rate)))
        return out

    def _transcribe_part(self, window_idx: int, part: AudioPart, *, language: str | None, initial_prompt: str,
                         on_segment: Progress | None, hook_runner: Any) -> dict[str, Any]:
        async def go(provider: LLMProvider) -> dict[str, Any]:
            if Capability.AUDIO_IN not in provider.capabilities:
                raise ProviderUnavailableError(f"{provider.id} não aceita áudio: escolha outro provedor ou volte ao Whisper")
            ctx = prompts.transcribe.TranscribeCtx(part, language, initial_prompt)
            msgs = prompts.transcribe.build(ctx, self.instructions)
            req = Request(LlmTask.TRANSCRIBE, self.model, msgs, prompts.transcribe.SCHEMA,
                          max_output_tokens=8192, timeout_s=300.0)
            call = asyncio.ensure_future(provider.complete(req))
            try:
                while not call.done():
                    await asyncio.wait({call}, timeout=0.25)
                    if not call.done():
                        if hook_runner is not None:
                            hook_runner._touch_activity()
                            if hook_runner.store.jobs.cancel_requested(hook_runner.job_id):
                                raise JobCancelledError
                        elif on_segment is not None:
                            on_segment()
                comp = call.result()
            finally:
                if not call.done():
                    call.cancel()
                    with suppress(BaseException):
                        await call
            self.calls.append((window_idx, len(part.data), part.mime))
            return dict(comp.data or {})

        try:
            return self._session.run(go)
        except ProviderUnavailableError as e:
            self.close()
            raise PermanentError(str(e)) from e

    def transcribe(self, window: AudioWindow, *, language: str | None, initial_prompt: str,
                   on_segment: Progress | None = None) -> TranscriptWindow:
        parts = self._encode(window)
        hook_runner = getattr(on_segment, "runner", None)
        results: list[tuple[dict[str, Any], int, int]] = []
        for part, t0, t1 in parts:
            if on_segment is not None:
                on_segment()
            data = self._transcribe_part(window.idx, part, language=language, initial_prompt=initial_prompt,
                                         on_segment=on_segment, hook_runner=hook_runner)
            results.append((data, t0, t1))
        words: list[Word] = []
        speech = 0
        lang: str | None = None
        for data, t0, t1 in results:
            w, s = interpolate_words(list(data.get("utterances") or []), window.t0_ms + t0, window.t0_ms + t1)
            words += w
            speech += s
            lang = lang or (str(data.get("language") or "").strip()[:5] or None)
        return TranscriptWindow(window.idx, window.t0_ms, window.t1_ms, tuple(words), lang or language, LANGUAGE_PROB if lang else 0.0,
                                speech, window.overlap_ms)


def llm_transcriber(store: Store) -> LLMAudioTranscriber:
    """Fábrica para `real_deps` com `pipeline.transcriber = llm`: provedor ativo e modelo rápido lidos do banco."""
    from ..llm.jobconfig import LlmJobConfig
    from ..llm.registry import build_provider

    cfg = LlmJobConfig.from_store(store)
    if not cfg.ready:
        raise PermanentError("transcrição pela IA: nenhum provedor ativo com modelo nas Configurações (LLM)")

    def factory() -> LLMProvider:
        return build_provider(store, cfg.provider_id)[0]

    if cfg.prompt(LlmTask.TRANSCRIBE):
        log.info("transcrição pela LLM com instruções suas (%s)", cfg.version(LlmTask.TRANSCRIBE))
    return LLMAudioTranscriber(factory, ProviderKind(cfg.provider_kind), cfg.fast_model, cfg.provider_id, cfg.prompt(LlmTask.TRANSCRIBE))
