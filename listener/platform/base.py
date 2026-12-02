"""Interfaces da camada de plataforma. Nada específico de sistema operacional aqui."""
from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from .audio_types import (KIND_BROWSER, KIND_MEETING, NAME_ID_PREFIX, TEXT_SCALE_PERCENT, AppAudio, AudioActivity, AudioDevice,
                          Endpoint, Endpoints, PlayingApp, TaskbarTask, WatchedApp, log_id, pick_device, text_scale_from_percent)
from .screen_types import Frame, MeetingWindow, Monitor, ScreenRect

import numpy as np

__all__ = [
    "KIND_BROWSER", "KIND_MEETING", "NAME_ID_PREFIX", "TEXT_SCALE_PERCENT",
    "AppAudio", "AudioActivity", "AudioCallback", "AudioDevice", "ByteSink", "ByteSource", "CaptureHandle",
    "ChildProcess", "Endpoint", "Endpoints", "ErrorCallback", "Frame", "Hotkeys",
    "MeetingWindow", "MicMute", "MicWatch", "Monitor", "OutputStream", "OutputUnknownError",
    "Platform", "PlayingApp", "ProcessExitWaiter", "ScreenRect", "TaskbarTask", "WatchedApp", "log_id",
    "pick_device", "text_scale_from_percent",
]


# Callback de áudio: (bloco float32 com shape (frames, canais), perf_counter do primeiro frame). Roda na thread do
# driver: só copiar e enfileirar. Callback de erro: motivo em texto quando a stream morre sozinha (dispositivo sumiu).
type AudioCallback = Callable[[np.ndarray, float], None]
type ErrorCallback = Callable[[str], None]


class OutputUnknownError(Exception):
    """D-067 (R-11): a plataforma não tem como saber qual dispositivo da biblioteca é este endpoint (sem a host API certa,
    sem o mapa de ids e sem o nome): o player fica onde está, sem aviso e sem reler a lista à toa."""


class OutputStream(Protocol):
    """O fluxo de saída do player, mono float32 (o `sounddevice.OutputStream`; a falsa dos testes imita isto). D-067:
    `endpoint_id` é o endpoint aberto ("" quando não se sabe), que o player compara com o padrão de agora."""
    endpoint_id: str

    @property
    def samplerate(self) -> float: ...
    @property
    def latency(self) -> float: ...                   # segundos (num fluxo só de saída o `sounddevice` dá um número)
    def start(self) -> None: ...
    def write(self, data: np.ndarray, /) -> Any: ...  # bloqueante
    def stop(self) -> None: ...                       # espera o buffer tocar
    def abort(self) -> None: ...                      # descarta o buffer
    def close(self) -> None: ...


class CaptureHandle(Protocol):
    """Stream devolvida parada: quem chama registra o formato e só então chama `start()` (F1.2 M-06). `device_id` é o
    endpoint realmente aberto (F5.3, A-16: o pedido pode ter caído no padrão); vazio quando não se sabe ou no loopback de
    um app. F5.9 (item 1): `alive()` diz se a stream segue viva, para a vigia do gravador que o driver não avisa (o app que
    saiu, o endpoint invalidado): None = não se sabe; nunca bloqueia (lido na thread da interface a cada segundo)."""
    sample_rate: int
    channels: int
    device_id: str

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def alive(self) -> bool | None: ...


class MicMute(Protocol):
    """Afinizado à thread em que foi usado pela primeira vez quando a plataforma usa COM (win32): `get()` e `set()`
    podem ser chamados de outra thread, mas o adaptador refaz o endpoint ao notar a troca (M-07). F5.3 (A-18): a troca
    de endpoint é atômica sob uma trava; com `muted`, tira o mudo do antigo e põe no novo."""
    def set_device(self, device: AudioDevice | None, muted: bool = False) -> bool: ...   # True se achou o endpoint
    def get(self) -> bool | None: ...          # None = não sei
    def set(self, muted: bool) -> bool: ...    # True se conseguiu


class MicWatch(Protocol):
    """F5.7 (L1): a espera da mudança do indicador de microfone do sistema, sem callback. `wait` na thread que lê: True
    quando o indicador mudou (e já rearmado: o aviso do sistema é de uma vez só), False no tempo-limite ou depois de
    `cancel`; `cancel` de qualquer thread acorda quem espera; `close` solta tudo, na thread que lê, depois de sair do `wait`."""
    def wait(self, timeout_s: float) -> bool: ...
    def cancel(self) -> None: ...
    def close(self) -> None: ...


class Hotkeys(Protocol):
    def validate(self, combo: str) -> str | None: ...   # motivo da recusa (sintaxe) ou None quando o atalho é aceitável
    def register(self, combo: str, callback: Callable[[], None]) -> bool: ...
    def errors(self) -> dict[str, str]: ...    # combo -> motivo da falha (sintaxe, já usado por outro app...)
    def unregister_all(self) -> None: ...
    def stop(self) -> None: ...


class ByteSink(Protocol):
    def write(self, data: bytes, /) -> int: ...
    def flush(self) -> None: ...
    def close(self) -> None: ...


class ByteSource(Protocol):
    def readline(self, size: int = -1, /) -> bytes: ...
    def close(self) -> None: ...


class ChildProcess(Protocol):
    """Filho com pipes (F4, `spawn_child`): o que o cliente do ao vivo usa de um `subprocess.Popen` em modo binário."""
    @property
    def pid(self) -> int: ...
    @property
    def stdin(self) -> ByteSink | None: ...
    @property
    def stdout(self) -> ByteSource | None: ...
    def poll(self) -> int | None: ...
    def wait(self, timeout: float | None = None) -> int: ...
    def kill(self) -> None: ...
    def terminate(self) -> None: ...


class ProcessExitWaiter(Protocol):
    """F6.5 (E): espera o encerramento de um processo externo aberto na partida. `wait(stop)` devolve True se o processo
    terminou (ou já estava encerrado na abertura), False se `stop` foi sinalizado e None se não foi possível saber."""
    def wait(self, stop: threading.Event) -> bool | None: ...
    def close(self) -> None: ...


class Platform(Protocol):
    name: str

    # processo
    def app_init(self) -> None: ...                      # antes de criar a interface: identidade do processo etc.
    def keep_awake(self, on: bool) -> bool: ...          # impede a suspensão do sistema enquanto grava
    def bring_to_front(self, window_id: int) -> bool: ...  # traz uma janela nossa para a frente mesmo em segundo plano
    # F5.3 (A-13): tira uma janela nossa da captura de tela (compartilhamento, gravação, print) e ela segue visível aqui;
    # True quando o sistema aceitou (o aviso que não sai da captura mostra só o tipo durante a gravação)
    def exclude_from_capture(self, window_id: int) -> bool: ...
    # F5.4 (A-08): a aparência que vem do sistema. O "Tamanho do texto" da acessibilidade, de 1,0 a 2,25 (lido na abertura:
    # mudar vale na próxima); e o estilo base do Qt por baixo do tema ("windows11" no Windows, "Fusion" no fake)
    def text_scale(self) -> float: ...
    def ui_style(self) -> str: ...

    # F5.13 (L1) / F6.5 (A3): trava de instância única por mutex `Local\` no Windows (`claim_instance` segura até o fim;
    # `instance_exists` só consulta sem tomar; `hand_over_foreground` cede foco antes do pedido). Outras plataformas na F7.
    def claim_instance(self, name: str) -> bool:
        del name                                           # sem trava nesta plataforma: segue como a única
        return True

    def instance_exists(self, name: str) -> bool:
        del name
        return False

    def hand_over_foreground(self) -> None:
        return None

    # F5.13 (L2, U-131): as tarefas do menu do ícone na barra de tarefas (no Windows, o Jump List), refeitas a cada abertura;
    # True quando o sistema as aceitou. Sem esse menu nesta plataforma (até a F7), False
    def set_taskbar_tasks(self, tasks: Sequence[TaskbarTask]) -> bool:
        del tasks
        return False

    # F5.13 (L3, U-132): a dica de fixar o app na barra de tarefas, numa linha da última página do assistente; None quando a
    # plataforma não tem o que ensinar (até a F7)
    def pin_hint(self) -> str | None:
        return None

    # F5.21 (A-10): a tela das sugestões ao vivo, em pixels físicos (os tipos em `platform/screen_types.py`). A janela do app
    # da reunião (o pid da fonte da gravação, o executável e depois os `apps`, R-03), os monitores, o monitor em uso (o
    # da janela em primeiro plano, senão o do cursor) e o print de um retângulo; todos rodam em qualquer thread e nunca levam
    # título no retorno nem no log. Sem tela nesta plataforma (até a F7): nada, e a chave fica apagada
    def meeting_window(self, pid: int | None, exe: str, apps: Sequence[str] = ()) -> MeetingWindow | None:
        del pid, exe, apps
        return None

    def monitors(self) -> tuple[Monitor, ...]:
        return ()

    def active_monitor(self) -> Monitor | None:
        return None

    def grab_screen(self, rect: ScreenRect) -> Frame | None:
        del rect
        return None

    # F5.27: o processo sem Qt (o filho da tela, a sonda) pede os pixels físicos antes de ler os monitores ou tirar o print;
    # sem isso, o monitor com escala sai em pixels lógicos. True quando o processo já fala pixels físicos
    def use_physical_pixels(self) -> bool:
        return False

    # dispositivos e apps
    def list_input_devices(self) -> list[AudioDevice]: ...
    def default_input_device(self) -> AudioDevice | None: ...
    def list_playing_apps(self) -> list[PlayingApp]: ...
    # U-043: relê os dispositivos de áudio se o sistema ganhou ou perdeu um (ou trocou o padrão), só sem stream aberto
    # além dos `own_streams` de quem pede (`release` os fecha antes); True quando a lista foi relida
    def refresh_audio_devices(self, own_streams: int = 0, release: Callable[[], None] | None = None) -> bool: ...
    # F5.3 (A-17): o sistema mudou desde a última leitura da biblioteca de áudio (reler pede todo stream fechado)
    def audio_devices_changed(self) -> bool: ...
    # F5.3 (A-19): os endpoints ativos e os padrões direto do sistema, sem reler a biblioteca de áudio (que segura o
    # microfone aberto); nomes em cache por id, relidos com `refresh_names`. None quando o sistema não responde (aí a
    # lista é a da biblioteca, sem "novo"). Na thread da interface
    def audio_endpoints(self, refresh_names: bool = False) -> Endpoints | None: ...

    # D-067: o aparelho padrão de agora (console/multimídia, não o de comunicação), que a biblioteca de áudio só relê ao
    # reiniciar. `default_output_id` e `default_input_id` são a leitura barata que o player e o medidor repetem, em qualquer
    # thread (nada do sistema fica guardado); None quando o sistema não diz (aí nada acompanha). `open_output(None)` abre
    # o fluxo do player no padrão de agora (fora da lista da biblioteca, no padrão dela); com um id, exatamente ele, ou
    # `LookupError` (fora da lista ou ambíguo: o player segue onde está e avisa) ou `OutputUnknownError` (sem como saber: segue
    # calado). `play_sound` toca o teste do warm-up na saída pedida ou, sem ela ou fora da lista, no padrão, sem esperar
    def default_output_id(self) -> str | None:
        return None

    def default_input_id(self) -> str | None:
        return None

    def open_output(self, endpoint_id: str | None = None) -> OutputStream:
        from .common import output

        return output.open_default(endpoint_id)

    def play_sound(self, samples: np.ndarray, sample_rate: int, endpoint_id: str | None = None) -> None:
        from .common import output

        del endpoint_id                                    # sem escolha por endpoint aqui: o padrão da biblioteca
        output.play(samples, sample_rate)

    # captura (o callback roda em thread de áudio: só copiar e enfileirar); a stream volta parada. F5.3 (A-16): com
    # `strict`, o microfone pedido que não está na lista é erro, não o padrão; `output_id` (A-21) é a saída cujo som o
    # loopback do sistema inteiro grava (None = a padrão de console; a escolhida que sumiu cai na padrão)
    def open_mic(self, device: AudioDevice | None, sample_rate: int, on_audio: AudioCallback,
                 on_error: ErrorCallback | None = None, strict: bool = False) -> CaptureHandle: ...
    def open_app_loopback(self, pid: int, on_audio: AudioCallback, on_error: ErrorCallback | None = None) -> CaptureHandle: ...
    def open_system_loopback(self, on_audio: AudioCallback, on_error: ErrorCallback | None = None,
                             output_id: str | None = None) -> CaptureHandle: ...

    # controles
    def mic_mute(self) -> MicMute: ...
    def hotkeys(self) -> Hotkeys: ...

    # processos
    def root_pid(self, exe: str) -> int | None: ...
    def spawn_detached(self, argv: list[str], env: Mapping[str, str] | None = None) -> int: ...   # worker da F2 solto do app; pid
    # F4: processo ao vivo preso ao app, com stdin e stdout binários (stderr descartado), prioridade abaixo do normal e,
    # no Windows, sem janela e com o EcoQoS desligado; morre com a gravação
    def spawn_child(self, argv: list[str], env: Mapping[str, str] | None = None) -> ChildProcess: ...
    # F4, chamados pelo próprio filho ao vivo ao nascer: num venv do Windows o pid do `Popen` é o do lançador, então o
    # EcoQoS se desliga de dentro; e, depois do `dup2` do fd 1, o handle padrão do SO passa a seguir o fd
    def disable_own_power_throttling(self) -> bool: ...
    def sync_stdout_handle(self) -> None: ...
    def lower_own_priority(self) -> bool: ...        # o worker se rebaixa ao nascer (nunca `preexec_fn`)
    def memory_rss(self) -> int | None: ...          # RSS do próprio processo em bytes: o log e o teto das consultas da F5.10

    def watch_process(self, pid: int) -> ProcessExitWaiter | None:
        """F6.5 (E): abre `pid` na partida para aguardar seu fim; None quando a plataforma não sabe esperar."""
        del pid
        return None

    # F5.18 (PF-02): a prioridade do próprio processo seguindo a lease da gravação, pela thread do heartbeat do job pesado:
    # `idle=True` baixa o processo à classe ociosa (só CPU; nunca o modo background, D-F2-14), False o devolve a abaixo do
    # normal. True = pedido aplicado. Sem o controle nesta plataforma (até a F7), False, e o worker fica como nasceu
    def set_own_priority(self, idle: bool) -> bool:
        del idle
        return False

    # F5.7 (L1): o sensor do aviso de reunião sem gravação; sem ele (outras plataformas, CP15), None ou vazio.
    # `audio_activity` e `close_audio_activity` só na thread que lê: os objetos do sistema nascem, vivem e morrem nela.
    # `titles_for`: os executáveis (minúsculos) cujo título de janela vira `service`; com `degraded`, só o indicador de
    # microfone do sistema. Levanta quando a leitura inteira falha: quem lê conta as falhas e espaça as tentativas
    def audio_activity(self, titles_for: frozenset[str] = frozenset(), degraded: bool = False) -> AudioActivity | None:
        del titles_for, degraded                           # sem sensor nesta plataforma
        return None

    def close_audio_activity(self) -> None:
        return None

    def mic_users(self) -> frozenset[str] | None:          # ids opacos das entradas em uso do indicador de microfone
        return None

    def watched_apps(self) -> tuple[WatchedApp, ...]:      # a lista de fábrica dos apps de reunião e dos navegadores
        return ()

    def mic_watch(self) -> MicWatch | None:                # None quando o sistema não avisa (aí quem lê consulta)
        return None

    # pastas do sistema
    def config_dir(self) -> Path: ...
    def data_dir_suggestion(self) -> Path: ...
    def synced_folder_name(self, path: Path) -> str | None: ...
