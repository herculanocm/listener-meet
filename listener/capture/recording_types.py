"""Configuração, estado imutável e mensagens da gravação em dois canais."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

from ..config.defaults import SPECS, SettingSpec
from ..model import SourceKind
from ..platform.base import AudioDevice, log_id
from .reopen import _Lost

CH_INDEX = {"L": 0, "R": 1}


class SettingsReader(Protocol):
    def get[T](self, spec: SettingSpec[T]) -> T: ...


@dataclass(frozen=True, slots=True)
class SourceSpec:
    kind: str = SourceKind.SYSTEM        # SourceKind: "app" | "system" | "none"
    pid: int | None = None
    exe: str = ""
    label: str = ""                      # o que a tela mostra: o app e o título da janela
    output_id: str = ""                  # F5.3 (A-21): a saída gravada no sistema inteiro; vazio = acompanha a padrão
    fallback_exe: str = ""               # F5.9 (item 4): o app que não abriu e caiu no sistema inteiro; a volta o procura
    system_fallback: bool = False

    @property
    def follows(self) -> bool:
        """O sistema inteiro na saída padrão do Windows, que acompanha a troca do padrão (A-20)."""
        return self.kind == SourceKind.SYSTEM and not self.output_id

    def log_text(self) -> str:
        """A fonte para o log e os eventos: o programa e o pid, nunca o título da janela, que traz o nome de quem está do
        outro lado ("Chat | Fulano de Tal | Microsoft Teams"; LGPD, dado pessoal de terceiro). A saída escolhida vai pelo id
        do endpoint, nunca pelo nome do aparelho (A-22)."""
        if self.kind == SourceKind.APP:
            return f"{self.exe or 'app'} (pid {self.pid})"
        if self.kind == SourceKind.SYSTEM:
            return f"sistema inteiro (saída {log_id(self.output_id)})" if self.output_id else "sistema inteiro"
        return "sem saída"


@dataclass(frozen=True, slots=True)
class DeviceSwitch:
    """F5.3: uma troca de aparelho: se abriu, o endpoint aberto e, quando não, o motivo (vai para a tela)."""
    ok: bool
    endpoint_id: str = ""
    message: str = ""


@dataclass(slots=True, kw_only=True)
class RecordConfig:
    mic_device: AudioDevice | None = None
    source: SourceSpec = field(default_factory=SourceSpec)
    mic_rate: int = 16000
    target_rate: int = 16000
    chunk_seconds: float = 60.0
    silence_rms: float = 0.004
    l_alert_seconds: float = 15.0
    r_alert_seconds: float = 20.0
    echo_corr_min: float = 0.25         # F5.9 (item 7): o limiar do aviso de eco depois da troca de microfone
    stop_timeout_s: float = 120.0       # tempo máximo para gravar os pedaços pendentes ao parar (M-04)
    retry_base_s: float = 1.0           # backoff 1, 2, 4... 30 s (testes e medições usam um valor menor)

    @classmethod
    def from_settings(cls, settings: SettingsReader, mic_device: AudioDevice | None, source: SourceSpec) -> RecordConfig:
        """Lê as chaves `capture.*` já validadas (M-24); texto inválido no banco cai no padrão com aviso."""
        return cls(mic_device=mic_device, source=source,
                   mic_rate=settings.get(SPECS["capture.mic_rate"]), target_rate=settings.get(SPECS["capture.target_rate"]),
                   chunk_seconds=settings.get(SPECS["capture.chunk_seconds"]), silence_rms=settings.get(SPECS["capture.silence_rms"]),
                   l_alert_seconds=settings.get(SPECS["capture.l_alert_seconds"]),
                   r_alert_seconds=settings.get(SPECS["capture.r_alert_seconds"]),
                   echo_corr_min=settings.get(SPECS["capture.echo_corr_min"]))

    def apply_live(self, settings: SettingsReader) -> None:
        """Escopo `now`: vale na gravação em curso."""
        self.silence_rms = settings.get(SPECS["capture.silence_rms"])
        self.l_alert_seconds = settings.get(SPECS["capture.l_alert_seconds"])
        self.r_alert_seconds = settings.get(SPECS["capture.r_alert_seconds"])
        self.echo_corr_min = settings.get(SPECS["capture.echo_corr_min"])

    def validate(self) -> list[str]:
        """Erros que fariam a gravação morrer pedaço a pedaço (M-08); vazio = ok."""
        errors = []
        if self.target_rate <= 0:
            errors.append(f"taxa gravada inválida: {self.target_rate}")
        if self.mic_rate <= 0:
            errors.append(f"taxa do microfone inválida: {self.mic_rate}")
        if not 0.1 <= self.chunk_seconds <= 3600:
            errors.append(f"duração do pedaço fora de 0,1 a 3600 s: {self.chunk_seconds}")
        if not 0.0 <= self.silence_rms <= 1.0:
            errors.append(f"limiar de silêncio fora de 0 a 1: {self.silence_rms}")
        if self.l_alert_seconds <= 0 or self.r_alert_seconds <= 0:
            errors.append("tempo de alerta precisa ser positivo")
        return errors


@dataclass(slots=True)
class ChannelState:
    """Estado de um canal visto pela thread da interface (quem abre e fecha as streams)."""
    name: str
    active: bool = False
    detail: str = ""
    lost_since: float | None = None    # instante (sessão) em que o dispositivo sumiu (M-09)
    last_reopen: float = -1e9
    lost_reason: str = ""              # F5.9: por que está perdido (`LostReason`); vazio quando não está


@dataclass(frozen=True, slots=True)
class CaptureSnapshot:
    """O que a interface lê: imutável, trocado por referência pela thread de trabalho."""
    levels: tuple[float, float] = (0.0, 0.0)            # RMS do último bloco (L, R)
    last_signal: tuple[float, float] = (0.0, 0.0)       # último instante com sinal acima do limiar
    blocks: tuple[int, int] = (0, 0)
    chunks: tuple[int, int] = (0, 0)                    # pedaços gravados no destino
    worker_failed: bool = False
    processed_ms: tuple[int, int] = (0, 0)
    persisted_ms: tuple[int, int] = (0, 0)
    bytes_written: int = 0
    drift: dict[str, dict[str, Any]] = field(default_factory=dict)   # por canal; dicionário novo a cada publicação
    pending: int = 0                                    # pedaços codificados à espera do banco
    pending_since: float | None = None                  # instante (sessão) do primeiro pedaço pendente
    db_error: str = ""
    unsaved: tuple[str, ...] = ()                       # "L3", "R7": retidos após falha definitiva
    lost: frozenset[str] = frozenset()                  # canais cujo dispositivo sumiu
    signal_ms: tuple[int, int] = (0, 0)                 # F5.11 (A-32): o tempo com sinal acima do limiar, por canal


    def progress(self) -> dict[str, Any]:
        return {"capture_failed": self.worker_failed,
                "processed_ms": dict(zip(("L", "R"), self.processed_ms, strict=True)),
                "persisted_ms": dict(zip(("L", "R"), self.persisted_ms, strict=True))}


# ---------------------------------------------------------------- mensagens da fila (imutáveis)
@dataclass(frozen=True, slots=True)
class _Block:
    channel: str
    source: int
    data: np.ndarray
    t_perf: float


@dataclass(frozen=True, slots=True)
class _Open:
    channel: str
    source: int
    sample_rate: int
    channels: int


@dataclass(frozen=True, slots=True)
class _Flags:
    paused: bool
    muted: bool


@dataclass(frozen=True, slots=True)
class _Stop:
    end_rel: float
    cancel: bool


type _Msg = _Block | _Open | _Flags | _Lost | _Stop
