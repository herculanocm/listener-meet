"""F5.9 (item 7): o fanout do desvio de áudio entrega o mesmo bloco a todos os consumidores, na ordem, e troca a lista sem
parar o gravador (`set_tap`); o `ChannelChunker.tap` (quadros contínuos, pausa e mudo marcados, buraco como GAP sem memória)
e o gravador (exceção do consumidor contida)."""
from __future__ import annotations

import itertools

import numpy as np

from listener.capture.chunker import ChannelChunker, TapFlag
from listener.capture.taps import TapFanout


class Tap:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int, int, int, int, float]] = []

    def __call__(self, channel: str, start: int, rate: int, block: np.ndarray, flags: int) -> None:
        self.calls.append((channel, start, rate, len(block), flags, float(np.abs(block).max()) if len(block) else 0.0))

    def of(self, channel: str) -> list[tuple[str, int, int, int, int, float]]:
        return [c for c in self.calls if c[0] == channel]


def test_the_fanout_delivers_to_every_consumer_and_swaps_the_list_at_once():
    fan = TapFanout()
    got: list[tuple[str, str, int]] = []
    assert fan.empty
    fan.set("probe", lambda ch, start, _rate, _block, f: got.append(("probe", ch, start)))
    fan.set("echo", lambda ch, start, _rate, _block, f: got.append(("echo", ch, start)))
    assert not fan.empty
    fan("L", 0, 16000, np.zeros(10, np.float32), 0)
    assert got == [("probe", "L", 0), ("echo", "L", 0)]
    fan.set("probe", None)
    fan("R", 10, 16000, np.zeros(10, np.float32), 0)
    assert got[-1] == ("echo", "R", 10) and len(got) == 3
    fan.set("echo", None)
    assert fan.empty
    fan("L", 20, 16000, np.zeros(10, np.float32), 0)
    assert len(got) == 3


def test_the_recorder_feeds_multiple_named_taps_through_the_fanout(platform, store, recorder_factory):
    rec = recorder_factory()
    probe: list[str] = []
    echo: list[str] = []
    rec.set_tap("probe", lambda ch, *_: probe.append(ch))
    rec.set_tap("echo", lambda ch, *_: echo.append(ch))
    rec.start()
    platform.pump(0.5)
    assert probe and echo and len(probe) == len(echo)
    rec.set_tap("probe", None)
    n = len(echo)
    platform.pump(0.3)
    assert len(probe) < len(echo) and len(echo) > n           # o primeiro saiu; a vigia segue
    rec.set_tap("echo", None)
    n = len(echo)
    platform.pump(0.3)
    assert len(echo) == n and rec.tap_errors == 0
    rec.stop()


def test_chunker_tap_gets_contiguous_frames_and_gaps_without_memory():
    tap = Tap()
    c = ChannelChunker("L", 100, 1, lambda _chunk: None, chunk_seconds=1.0, tap=tap)
    c.write(np.ones(50, np.float32), t_rel=0.0)
    c.write(np.ones(30, np.float32), t_rel=2.0, silenced=True)          # 1,5 s de buraco e um bloco em pausa
    c.close(end_rel=4.0)
    assert [(s, n, f) for _, s, _, n, f, _ in tap.calls] == [(0, 50, 0), (50, 150, TapFlag.GAP), (200, 30, TapFlag.SILENCED),
                                                             (230, 170, TapFlag.GAP)]
    strides = Tap()
    gap = ChannelChunker("R", 16000, 1, lambda _chunk: None,
                         tap=lambda ch, s, r, b, f: strides.calls.append((ch, s, r, len(b), f, float(b.strides[0]))))
    gap.write(np.ones(10, np.float32), t_rel=0.0)
    gap.write(np.ones(10, np.float32), t_rel=3600.0)                    # 1 h de buraco: vista de zeros sem memória
    assert strides.calls[-2][3] == 3600 * 16000 - 10 and strides.calls[-2][5] == 0
    assert int(TapFlag.SILENCED) == 1 and int(TapFlag.GAP) == 2


def test_recorder_tap_marks_pause_mute_and_gaps_and_survives_a_failing_tap(platform, store, recorder_factory):
    platform.r_silent_windows = [(0.8, 1.6)]                               # o loopback não entrega nada de 0,8 a 1,6 s
    rec = recorder_factory()
    tap = Tap()
    rec.start()
    platform.pump(0.4)
    assert tap.calls == []
    rec.set_tap("probe", tap)
    platform.pump(0.4)                                                     # 0,4..0,8 s
    rec.pause()
    platform.pump(0.4)                                                     # 0,8..1,2 s em pausa
    rec.resume()
    rec.set_muted(True)
    platform.pump(0.4)                                                     # 1,2..1,6 s: L mudo, R sem pacotes
    rec.set_muted(False)
    platform.pump(0.4)                                                     # 1,6..2,0 s: R volta e o buraco é preenchido
    rec.set_tap("probe", None)
    platform.pump(0.2)
    n_calls = len(tap.calls)
    rec.stop()
    assert len(tap.calls) == n_calls                                       # desligado: nada mais
    for ch in ("L", "R"):
        frames = tap.of(ch)
        assert all(r == 16000 for _, _, r, _, _, _ in frames)
        assert all(a[1] + a[3] == b[1] for a, b in itertools.pairwise(frames))   # contíguos na linha do tempo gravada
    l_flags = {round(s / 16000, 1): f for _, s, _, _, f, _ in tap.of("L")}
    assert l_flags[0.4] == 0 and l_flags[0.8] == TapFlag.SILENCED and l_flags[1.2] == TapFlag.SILENCED and l_flags[1.6] == 0
    assert all(peak == 0 for _, _, _, _, f, peak in tap.of("L") if f)     # pausa e mudo: zeros gravados, mas marcados
    gaps = [(s, n) for _, s, _, n, f, peak in tap.of("R") if f == TapFlag.GAP and peak == 0]
    assert len(gaps) == 1 and 0.8 * 16000 <= gaps[0][0] <= 0.95 * 16000 and gaps[0][1] >= 0.6 * 16000   # o buraco do R chega como GAP
    rec2 = recorder_factory()

    def boom(*_a: object) -> None:
        raise RuntimeError("cliente quebrado")

    rec2.set_tap("broken", boom)
    rec2.start()
    platform.pump(0.6)
    stats = rec2.stop()
    assert rec2.tap_errors > 2 and stats["chunks"]["L"] >= 1 and stats["unsaved"] == []       # a gravação não sente
