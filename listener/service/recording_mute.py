"""F6.20. Mudo do dispositivo confirmado separadamente do silêncio aplicado à gravação local."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..log import get_logger
from ..platform.base import AudioDevice

if TYPE_CHECKING:
    from ..capture.recorder import Recorder
    from ..platform.base import MicMute

log = get_logger("service.recording_mute")


@dataclass(slots=True)
class RecordingMute:
    """Mutações na trava do runtime. Uma leitura externa vale apenas para a mesma geração e o mesmo gravador."""

    control: MicMute
    confirmed: bool | None = None
    pending: bool | None = None
    owned: bool = False
    generation: int = 0
    bound: bool = False
    endpoint: str = ""

    @property
    def warning(self) -> str:
        if self.pending is True:
            return "Só a gravação está silenciada. Confira o microfone no Windows."
        if self.pending is False:
            return "Não foi possível confirmar a reativação do microfone. Confira no Windows."
        return "Mudo do microfone não confirmado no Windows." if self.confirmed is None else ""

    def read(self) -> bool | None:
        if not self.bound:
            return None
        try:
            return self.control.get()
        except Exception as exc:
            log.warning("falha ao consultar mudo (%s)", type(exc).__name__)
            return None

    def _select(self, rec: Recorder) -> None:
        if self.endpoint != rec.mic_open_id:
            self.release()
        self.bound = False
        self.endpoint = rec.mic_open_id
        if not self.endpoint:
            return
        try:
            self.bound = self.control.set_device(AudioDevice(self.endpoint, "", "", 1, 0))
        except Exception as exc:
            log.warning("falha ao selecionar endpoint do mudo (%s)", type(exc).__name__)

    def bind(self, rec: Recorder) -> None:
        self.generation += 1
        self._select(rec)
        self.confirmed = self.read()
        self.pending = None
        if rec.muted and self.confirmed is not True:
            self._set(rec, True)
        elif self.confirmed is True:
            rec.set_muted(True, source="dispositivo")

    def toggle(self, rec: Recorder) -> None:
        self.generation += 1
        if not self.bound or self.confirmed is None:
            self._select(rec)
        self._set(rec, self.pending if self.pending is not None else self.confirmed is not True)

    def _set(self, rec: Recorder, target: bool) -> None:
        before = self.read()
        if target:
            rec.set_muted(True)
        try:
            ok = self.bound and self.control.set(target)
        except Exception as exc:
            log.warning("falha ao alterar mudo (%s)", type(exc).__name__)
            ok = False
        current = self.read()
        self.owned = ok and target and current is True and before is False
        if not ok or current is not target:
            self.pending = target
            self.confirmed = None
            return
        self.confirmed, self.pending = current, None
        rec.set_muted(target)

    def observe(self, rec: Recorder, current: bool | None) -> bool:
        previous = self.confirmed, self.pending
        if self.pending is None or self.pending is current:
            self.confirmed = current
            if current is not None:
                self.pending = None
                if not current:
                    self.owned = False
                rec.set_muted(current, source="dispositivo")
        return previous != (self.confirmed, self.pending)

    def release(self) -> None:
        """Só desfaz o mudo que o app aplicou com sucesso neste endpoint."""
        try:
            if self.owned and self.read() is True and not self.control.set(False):
                log.warning("não foi possível restaurar o mudo")
        except Exception as exc:
            log.warning("falha ao restaurar mudo (%s)", type(exc).__name__)
        self.owned = False
