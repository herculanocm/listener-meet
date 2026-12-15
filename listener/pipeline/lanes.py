"""F6.20: faixas paralelas do job pesado (spec `specs/features/F6.20-faixas-paralelas-no-job-pesado.md`, D-174).

`plan_lanes` divide `pipeline.torch_threads` entre a faixa de vozes (V: diarização, embeddings e casamento, no torch) e os
trabalhadores do Whisper (R e L, no CTranslate2), conforme `pipeline.parallel_streams`; `1` é o job em série de antes.
`LaneState` é o estado partilhado de um job em faixas: qual faixa é a thread atual, etapa e fração de cada uma (a coluna
`step` mostra V até os clusters ficarem gravados, para o `voices_ready` do serviço seguir valendo "pós-casamento"), a
atividade por faixa (vigia de progresso), o portão único de pausa e o aborto das irmãs quando uma falha ou cancela.
Durante a lease da gravação, sem pausar a fila, só a primeira faixa viva (na ordem V, R, L) calcula; as outras esperam."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import JobStatus, JobStep

if TYPE_CHECKING:
    from .jobbase import BaseJobRunner
    from .types import JobConfig

log = get_logger("pipeline.lanes")

VOICES, LANE_R, LANE_L, LANE_T = "V", "R", "L", "T"      # T: R e depois L numa faixa só (transcritor pela LLM)
MAX_STREAMS = 3                                          # o padrão por fórmula mora em `config/defaults.py` (`_default_streams`)


class LaneAbortedError(Exception):
    """Uma faixa irmã falhou ou viu o cancelamento: esta para no próximo gancho (os artefatos gravados ficam)."""


@dataclass(frozen=True, slots=True)
class LanePlan:
    """Quantas faixas o job usa e as threads de cada motor (o total nunca passa de `pipeline.torch_threads`, CP14)."""
    streams: int
    torch_threads: int
    whisper_threads: int
    whisper_workers: int

    @property
    def parallel(self) -> bool:
        return self.streams > 1

    def as_dict(self) -> dict[str, int]:
        return {"streams": self.streams, "torch_threads": self.torch_threads, "whisper_threads": self.whisper_threads,
                "whisper_workers": self.whisper_workers}


def plan_lanes(config: JobConfig, *, diarization: bool) -> LanePlan:
    """O plano do job. Com o Whisper e 3 faixas: V + R + L, com as threads em três partes (o resto vai para o torch). Com 2
    faixas: V + uma faixa de transcrição (R e depois L). Pela LLM, a transcrição é rede: V fica com todas as threads e a
    transcrição numa faixa só. Sem diarização (F5.16): R e L em paralelo com o Whisper."""
    total = max(1, int(config.torch_threads))
    asked = max(1, min(MAX_STREAMS, int(config.parallel_streams)))
    whisper = config.transcriber != "llm"
    if asked == 1 or total < 2 or (not whisper and not diarization):
        return LanePlan(1, total, total, 1)
    if not whisper:
        return LanePlan(2, total, total, 1)
    if not diarization:
        return LanePlan(2, total, max(1, total // 2), 2)
    workers = 2 if asked >= MAX_STREAMS and total >= MAX_STREAMS else 1
    per = max(1, total // (workers + 1))
    return LanePlan(workers + 1, max(1, total - workers * per), per, workers)


def lane_order(plan: LanePlan, *, diarization: bool) -> tuple[str, ...]:
    """As faixas na ordem de prioridade (a primeira viva é a que segue calculando durante a gravação)."""
    names = [VOICES] if diarization else []
    names += [LANE_R, LANE_L] if plan.whisper_workers > 1 else [LANE_T]
    return tuple(names)


class LaneState:
    """O estado partilhado das faixas de um job; toda leitura e escrita cruzada passa pela trava."""

    def __init__(self, runner: BaseJobRunner, order: tuple[str, ...]):
        self.runner = runner
        self.order = order
        self.lock = threading.RLock()
        self.abort = threading.Event()
        self._local = threading.local()
        now = time.monotonic()
        self.alive: set[str] = set()
        self.step: dict[str, JobStep | None] = dict.fromkeys(order)
        self.share = dict.fromkeys(order, 1.0)
        self.done = dict.fromkeys(order, 0.0)
        self.frac = dict.fromkeys(order, 0.0)
        self.activity = dict.fromkeys(order, now)
        self.voices_done = VOICES not in order
        self.base = runner._done_weight              # o peso já concluído antes das faixas (sem diarização: as marcas de V)
        self._paused_count = 0
        self._written = 0.0

    # ---------------------------------------------------------------- faixa da thread atual
    def current(self) -> str | None:
        return getattr(self._local, "name", None)

    def touch(self) -> None:
        name = self.current()
        if name is not None:
            self.activity[name] = time.monotonic()

    def max_idle(self) -> tuple[str, float] | None:
        """A faixa viva parada há mais tempo (o vigia de 300 s é por faixa: uma parada não se esconde atrás das outras)."""
        now = time.monotonic()
        with self.lock:
            idle = [(n, now - self.activity[n]) for n in self.order if n in self.alive]
        return max(idle, key=lambda x: x[1]) if idle else None

    def check_abort(self) -> None:
        if self.abort.is_set() and self.current() is not None:
            raise LaneAbortedError

    # ---------------------------------------------------------------- progresso e etapa exibida
    def begin(self, step: JobStep, share: float) -> bool:
        """A faixa atual entra numa etapa; True quando a etapa dela mudou (o runner grava o evento)."""
        name = self.current()
        if name is None:
            return False
        with self.lock:
            changed = self.step[name] != step
            self.step[name], self.share[name], self.frac[name] = step, share, 0.0
            self._write()
        return changed

    def progress(self, fraction: float) -> None:
        name = self.current()
        if name is None:
            return
        with self.lock:
            self.frac[name] = max(0.0, min(1.0, fraction))
            self._write()

    def end(self, share: float, weight: float) -> None:
        name = self.current()
        if name is None:
            return
        with self.lock:
            self.done[name] += weight * share
            self.frac[name] = 0.0
            self._write()

    def mark_voices_ready(self) -> None:
        """V gravou os clusters de todos os canais: a coluna `step` passa a mostrar a transcrição (o `voices_ready`)."""
        with self.lock:
            self.voices_done = True
            self._write()

    def done_weight(self) -> float:
        with self.lock:
            return min(1.0, self.base + sum(self.done.values()))

    def reported_step(self) -> JobStep | None:
        """A etapa de V até os clusters gravados (mesmo com V caída: a fila não anuncia vozes que não existem), depois a
        transcrição mais atrasada."""
        with self.lock:
            if VOICES in self.order and not self.voices_done:
                return self.step[VOICES] or JobStep.DIARIZE
            for name in self.order:
                if name != VOICES and name in self.alive and self.step[name] is not None:
                    return self.step[name]
            return self.step.get(VOICES) if VOICES in self.alive else None

    def _fraction(self) -> float:
        weights = self.runner.step_weights
        total = self.base + sum(self.done[n] + weights.get(self.step[n] or "", 0.0) * self.share[n] * self.frac[n] for n in self.order)
        return round(min(1.0, total), 4)

    def _write(self) -> None:
        """Grava etapa exibida e fração global (monótona) sob a trava: duas faixas não fazem o progresso voltar."""
        step = self.reported_step()
        self._written = max(self._written, self._fraction())
        if step is not None:
            self.runner._step = step
        self.runner.store.jobs.set_progress(self.runner.job_id, step, self._written, self.runner._timings_dict())

    # ---------------------------------------------------------------- pausa, lease e espera
    def throttled(self) -> bool:
        """Lease da gravação ativa, sem pausar a fila: só a primeira faixa viva calcula; esta espera."""
        name = self.current()
        if name is None:
            return False
        with self.lock:
            first = next((n for n in self.order if n in self.alive), None)
        return first is not None and name != first and self.runner._lease_active()

    def wait(self, in_window: bool) -> float:
        """O laço de espera da faixa atual: pausa (manual, ou lease com a fila pausando) ou vez de outra faixa na gravação;
        devolve os segundos esperados, que saem do `wall_s` da etapa."""
        r = self.runner
        t0 = time.perf_counter()
        paused = waited = False
        try:
            while True:
                if r._paused():
                    if not paused:
                        self._enter_pause(in_window)
                        paused = True
                elif self.throttled():
                    if paused:
                        self._leave_pause()
                        paused = False
                    if not waited:
                        log.info("job %s faixa %s: espera a vez (gravação em curso)", r.job_id, self.current())
                else:
                    break
                waited = True
                r.sleep(r.wait_poll_s)
                r._beat()
        finally:
            if paused:
                self._leave_pause()
        return time.perf_counter() - t0 if waited else 0.0

    def _enter_pause(self, in_window: bool) -> None:
        with self.lock:
            if self._paused_count == 0:
                self.runner._waiting(in_window)
            self._paused_count += 1

    def _leave_pause(self) -> None:
        with self.lock:
            self._paused_count -= 1
            if self._paused_count == 0:
                self.runner.store.jobs.set_status(self.runner.job_id, JobStatus.RUNNING, self.runner._step)
                log.info("job %s: retomado (faixas)", self.runner.job_id)

    # ---------------------------------------------------------------- execução
    def run(self, lanes: list[tuple[str, Callable[[], Any]]]) -> dict[str, Any]:
        """Roda cada faixa numa thread própria e espera todas; a primeira exceção real sobe (cancelamento quando pedido)."""
        results: dict[str, Any] = {}
        errors: list[tuple[BaseException, JobStep | None]] = []
        with self.lock:                                  # todas vivas antes da largada: a ordem da lease e o vigia valem já
            self.alive.update(n for n, _ in lanes)
            self.activity.update((n, time.monotonic()) for n, _ in lanes)

        def main(name: str, fn: Callable[[], Any]) -> None:
            self._local.name = name
            try:
                results[name] = fn()
            except BaseException as e:  # qualquer falha de uma faixa para as irmãs; o runner decide o estado final
                with self.lock:
                    errors.append((e, self.step[name]))
                self.abort.set()
            finally:
                with self.lock:
                    self.alive.discard(name)
                self.runner.store.close_thread()

        threads = [threading.Thread(target=main, args=(n, fn), name=f"lane-{n}-{self.runner.job_id}", daemon=True) for n, fn in lanes]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self._raise_first(errors)
        return results

    def _raise_first(self, errors: list[tuple[BaseException, JobStep | None]]) -> None:
        """A exceção que decide o fim do job; a falha leva a etapa da faixa que falhou ao `_fail` (log, evento e fila)."""
        if not errors:
            return
        from .jobbase import JobCancelledError

        real = [(e, st) for e, st in errors if not isinstance(e, LaneAbortedError)]
        if any(isinstance(e, JobCancelledError) for e, _ in real) and self.runner.store.jobs.cancel_requested(self.runner.job_id):
            raise JobCancelledError
        failure = next(((e, st) for e, st in real if not isinstance(e, JobCancelledError)), real[0] if real else None)
        if failure is None:
            raise RuntimeError("faixa abortada sem causa registrada")
        if failure[1] is not None:
            self.runner._step = failure[1]
        raise failure[0]


__all__ = ["LANE_L", "LANE_R", "LANE_T", "MAX_STREAMS", "VOICES", "LaneAbortedError", "LanePlan", "LaneState", "lane_order",
           "plan_lanes"]
