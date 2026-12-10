"""Tipos de áudio, atividade e aparência da camada de plataforma (sem dependência de SO)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

NAME_ID_PREFIX = "name:"        # o id de um aparelho sem id do sistema: o prefixo e o nome (que pode ter nome de pessoa)
TEXT_SCALE_PERCENT = (100, 225)  # F5.4 (A-08): a faixa do "Tamanho do texto" da acessibilidade do Windows
KIND_MEETING, KIND_BROWSER = "meeting", "browser"   # F5.7 (L1): os tipos de `WatchedApp`


def log_id(device_id: str | None) -> str:
    """F5.3 (A-22, R-05): o id de um aparelho para o log e os eventos. O do endpoint vai como está; o `name:<nome>`, montado
    quando o sistema não deu id, traz o nome do aparelho ("AirPods de Fulano") e vira um resumo curto e estável."""
    if not device_id:
        return "(sem id)"
    if device_id.startswith(NAME_ID_PREFIX):
        return "name#" + hashlib.sha256(device_id.encode("utf-8")).hexdigest()[:8]
    return device_id


def text_scale_from_percent(value: object) -> float:
    """F5.4 (A-08): o fator de texto a partir da porcentagem do sistema (100 a 225; fora da faixa fica na borda); o que não
    é número inteiro vale 1,0."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 1.0
    low, high = TEXT_SCALE_PERCENT
    return min(max(value, low), high) / 100


@dataclass(frozen=True, slots=True)
class AudioDevice:
    id: str            # identificador estável (ID do endpoint no Windows; "name:<nome>" quando não há): é o que se persiste
    name: str
    api: str           # "WASAPI", "CoreAudio", "PulseAudio"...
    channels: int
    sample_rate: int
    index: int | None = None   # índice na biblioteca de áudio nesta sessão: muda ao plugar e desplugar, nunca persistir


def pick_device(devices: list[AudioDevice], device_id: str | None, name: str | None) -> AudioDevice | None:
    """Acha o dispositivo salvo: pelo id estável, depois pelo nome exato; prefixo nunca (F5.9, item 5: a lista é só WASAPI,
    com o nome inteiro, e dois fones da mesma família só diferem no fim). Índices antigos (só dígitos, F1) são ignorados.
    None = não está mais nesta máquina: quem chama avisa e cai no padrão."""
    if device_id and not device_id.isdigit():
        for d in devices:
            if d.id == device_id:
                return d
    if name:
        for d in devices:
            if d.name == name:
                return d
    return None


@dataclass(frozen=True, slots=True)
class Endpoint:
    """F5.3 (A-19): um endpoint de áudio como o sistema o vê agora, sem a biblioteca de captura (que só relê os
    dispositivos reiniciando). `container` é o aparelho físico: o microfone e as saídas de um fone têm o mesmo; vazio
    quando não se sabe ou quando o aparelho é parte do computador."""
    id: str
    name: str
    container: str = ""


@dataclass(frozen=True, slots=True)
class Endpoints:
    """F5.3 (A-19), a leitura única dos endpoints ativos: microfones, saídas e os padrões de console e de comunicação de
    cada fluxo. `signature` muda quando o sistema ganha ou perde um endpoint ou troca um padrão (a mesma da U-043)."""
    capture: tuple[Endpoint, ...] = ()
    render: tuple[Endpoint, ...] = ()
    capture_default: str = ""          # padrão de console ("" = nenhum microfone)
    capture_comm: str = ""             # padrão de comunicação
    render_default: str = ""
    render_comm: str = ""

    @property
    def signature(self) -> tuple[object, ...]:
        return (tuple(sorted(e.id for e in self.capture)), self.capture_default, self.capture_comm,
                tuple(sorted(e.id for e in self.render)), self.render_default, self.render_comm)

    def ids(self) -> frozenset[str]:
        return frozenset(e.id for e in (*self.capture, *self.render))

    def mic(self, endpoint_id: str) -> Endpoint | None:
        return next((e for e in self.capture if e.id == endpoint_id), None)

    def output(self, endpoint_id: str) -> Endpoint | None:
        return next((e for e in self.render if e.id == endpoint_id), None)


@dataclass(frozen=True, slots=True)
class PlayingApp:
    pid: int
    exe: str                   # nome do executável
    title: str = ""            # título da janela principal, se conhecido
    peak: float = 0.0          # pico de áudio recente, 0 a 1 (o maior entre as saídas)
    is_meeting_app: bool = False
    outputs: tuple[tuple[str, float], ...] = ()   # F5.9 (item 9): (id do endpoint, pico) de cada saída em que o app toca
    suggested_title: str = ""  # F6.17: título limpo da reunião extraído da janela, nunca vai para o log (D-053)

    @property
    def label(self) -> str:
        base = self.exe.removesuffix(".exe")
        return f"{base} — {self.title}" if self.title else base


@dataclass(frozen=True, slots=True)
class WatchedApp:
    """F5.7 (L1): um app da lista de fábrica do aviso de reunião sem gravação. `exe` em minúsculas; `label` é o nome na
    tela ("Teams"); `kind` é `KIND_MEETING` (app de reunião) ou `KIND_BROWSER` (navegador)."""
    exe: str
    label: str
    kind: str


@dataclass(frozen=True, slots=True)
class AppAudio:
    """F5.7 (L1): os sinais de um app (a raiz, D-055) numa leitura. `mic`: alguma sessão de captura ATIVA em qualquer
    microfone; `peak`: o maior pico agora entre as saídas (0 a 1); `service`: só navegador, o serviço reconhecido pelo
    título da janela ("Google Meet" ou vazio), nunca o título. No modo só pelo registro, `pid` 0 e `peak` 0."""
    pid: int
    exe: str
    mic: bool
    peak: float
    service: str = ""


@dataclass(frozen=True, slots=True)
class TaskbarTask:
    """F5.13 (L2, U-131): uma tarefa do menu do ícone na barra de tarefas (o Jump List no Windows): o título, o programa que
    ela abre (também o ícone dela) e os argumentos."""
    title: str
    program: str
    arguments: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AudioActivity:
    """F5.7 (L1): uma leitura do sensor. `degraded`: só o indicador de microfone do sistema (sem pid, pico nem serviço)."""
    apps: tuple[AppAudio, ...]
    degraded: bool = False
