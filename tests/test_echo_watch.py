"""F5.9 (item 7, Aceite 8): o eco depois da troca de microfone (`listener/capture/echo_watch.py`), com blocos sintéticos
(o L igual ao R atrasado 60 ms acha a correlação e o atraso; sem correlação, não; mudo, pausa e buraco zeram a janela; sem
áudio em 60 s desiste calada; uma rodada por troca)."""
from __future__ import annotations

import time

import numpy as np

from listener.capture.chunker import TapFlag
from listener.capture.echo_watch import EchoWatch

SR = 16000


def _wait_round(watch: EchoWatch, n: int = 1) -> None:
    deadline = time.monotonic() + 5.0
    while watch.rounds < n and time.monotonic() < deadline:
        time.sleep(0.01)
    assert watch.rounds == n


def _feed(watch: EchoWatch, l: np.ndarray, r: np.ndarray, block: int = 1600, flags: int = 0) -> None:
    """Entrega L e R em blocos de 100 ms, intercalados, como o chunker faz."""
    for start in range(0, len(l), block):
        watch.tap("L", start, SR, l[start:start + block], flags)
        watch.tap("R", start, SR, r[start:start + block], flags)


def test_the_watch_finds_the_echo_and_its_delay_once_per_round():
    rng = np.random.default_rng(7)
    r = rng.standard_normal(SR * 6).astype(np.float32) * 0.3
    l = np.concatenate([np.zeros(960, np.float32), r[:-960]])          # o L ouve o R 60 ms depois
    now = [0.0]
    watch = EchoWatch(clock=lambda: now[0])
    _feed(watch, l[:SR * 2], r[:SR * 2])
    assert watch.poll() is None and watch.rounds == 0                   # sem `arm()`, nada acumula
    watch.arm()
    _feed(watch, l, r)
    _wait_round(watch)
    res = watch.poll()
    assert res is not None and res.correlation > 0.9 and abs(res.offset_ms + 60) < 2   # o R está 60 ms antes do L
    assert watch.poll() is None and not watch.armed                     # lido uma vez; a rodada acabou
    _feed(watch, l, r)
    assert watch.rounds == 1                                            # só outra troca arma de novo
    other = rng.standard_normal(SR * 6).astype(np.float32) * 0.3
    watch.arm()
    _feed(watch, other, r)
    _wait_round(watch, 2)
    res = watch.poll()
    assert res is not None and res.correlation < 0.1                    # sem eco: a interface compara com o limiar


def test_silenced_blocks_restart_the_window_and_the_round_gives_up_quietly_after_a_minute():
    rng = np.random.default_rng(3)
    r = rng.standard_normal(SR * 4).astype(np.float32) * 0.3
    now = [0.0]
    watch = EchoWatch(clock=lambda: now[0])
    watch.arm()
    _feed(watch, r, r)                                                  # 4 s acumulados...
    watch.tap("L", SR * 4, SR, np.zeros(1600, np.float32), TapFlag.SILENCED)   # ...o mudo zera a janela
    _feed(watch, r[:SR * 4], r[:SR * 4])                                # 4 s de novo: ainda não chega
    assert watch.rounds == 0 and watch.armed
    _feed(watch, r[:SR * 2], r[:SR * 2])
    _wait_round(watch)
    assert watch.poll() is not None
    watch.arm()
    now[0] = 61.0                                                       # um minuto sem 5 s de áudio
    assert watch.poll() is None and not watch.armed
    _feed(watch, r, r)
    _feed(watch, r, r)
    assert watch.rounds == 1                                            # desistiu calada


def test_a_switch_during_the_round_discards_its_result_and_a_failing_correlation_is_logged(monkeypatch, caplog):
    """Revisão do L4: `arm()` no meio de uma rodada: a thread da troca anterior não grava o resultado (seria o do microfone
    antigo); a correlação que levanta acaba a rodada com um aviso no log, sem matar a thread com traceback."""
    import logging
    import threading

    from listener.capture import echo_watch

    rng = np.random.default_rng(5)
    r = rng.standard_normal(SR * 5).astype(np.float32) * 0.3
    gate = threading.Event()
    monkeypatch.setattr(echo_watch, "estimate_offset", lambda l, r, sr: gate.wait(5) and {"correlation": 0.9, "offset_ms": 60.0})
    watch = EchoWatch()
    watch.arm()
    _feed(watch, r, r)                                                  # a rodada 1 está na thread, presa na correlação
    watch.arm()                                                         # outra troca no meio
    gate.set()
    _wait_round(watch)
    assert watch.poll() is None and watch.armed                         # o resultado da troca anterior foi descartado
    monkeypatch.setattr(echo_watch, "estimate_offset", lambda l, r, sr: 1 // 0)
    with caplog.at_level(logging.WARNING, logger="listener"):
        _feed(watch, r, r)
        _wait_round(watch, 2)
    assert watch.poll() is None and not watch.armed and "a correlação falhou" in caplog.text
