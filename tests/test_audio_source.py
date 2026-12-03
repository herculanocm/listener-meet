"""Funções puras de `listener/media/audio_source.py` (F5 L4 / R7-04): intervalos de pausa da gravação, mistura L+R com
ganho 1/2, posição pelas âncoras e salto +/-10 s em tempo de áudio através das pausas."""
from __future__ import annotations

import numpy as np

from listener.media import audio_source as src

SR = 16000


def test_pure_helpers_pauses_mix_and_position():
    ev = [{"type": "pause", "t_ms": 1000}, {"type": "pause", "t_ms": 1500}, {"type": "resume", "t_ms": 3000},
          {"type": "marker", "t_ms": 3500}, {"type": "resume", "t_ms": 3600}, {"type": "pause", "t_ms": 5000}]
    spans = src.pause_intervals(ev)
    assert spans == [(1000, 3000), (5000, None)]                       # a pausa repetida vale a primeira; sem retomada: até o fim
    assert src.skip_paused(500, spans) == 500 and src.skip_paused(1000, spans) == 3000 and src.skip_paused(2999, spans) == 3000
    assert src.skip_paused(6000, spans) is None and src.next_pause(500, spans) == 1000 and src.next_pause(3000, spans) == 5000
    mixed = src.mix(np.full(4, 0.2, np.float32), np.full(2, 0.6, np.float32))
    assert mixed.dtype == np.float32 and np.allclose(mixed, [0.4, 0.4, 0.1, 0.1])     # ganho 1/2; o canal curto completa com silêncio
    anchors = [(0, 0), (16000, 3000)]                                  # 1 s tocado, depois a pausa de 2 s pulada
    assert src.position_ms(anchors, 8000, SR) == 500 and src.position_ms(anchors, 24000, SR) == 3500
    assert src.position_ms([(0, 1450)], 0, SR) == 1450


def test_seek_target_moves_in_audio_time_across_recording_pauses():
    """R7-04: +/-10 s em tempo de áudio. Para trás, alvo em [a, b) vira a - (b - alvo), repetindo, piso 0; para frente,
    b + (alvo - a); teto no fim do áudio; uma pausa que vai até o fim não tem áudio depois."""
    pauses = [(10_000, 70_000)]
    assert (src.audio_ms(73_000, pauses), src.audio_ms(40_000, pauses), src.audio_ms(5_000, pauses)) == (13_000, 10_000, 5_000)
    assert (src.meeting_ms(13_000, pauses), src.meeting_ms(10_000, pauses), src.meeting_ms(3_000, pauses)) == (73_000, 70_000, 3_000)
    assert src.seek_target(73_000, -10_000, pauses, 90_000) == 3_000           # 10 - (70 - 63): antes, preso nos 70 s
    assert src.seek_target(3_000, -10_000, pauses, 90_000) == 0                # piso 0
    assert src.seek_target(3_000, 10_000, pauses, 90_000) == 73_000            # 70 + (13 - 10)
    assert src.seek_target(0, 10_000, pauses, 90_000) == 70_000                # o começo da pausa: o fim dela
    assert src.seek_target(85_000, 10_000, pauses, 90_000) == 89_999           # teto no fim do áudio
    two = [(10_000, 20_000), (25_000, 40_000)]
    assert src.seek_target(45_000, -15_000, two, 60_000) == 5_000              # 30 s cai na 2a, 15 s na 1a: 10 - (20 - 15)
    assert src.seek_target(5_000, 15_000, two, 60_000) == 45_000               # 5 s até a 1a, 5 s entre as duas, 5 s depois
    assert src.seek_target(45_000, 10_000, [(50_000, None)], 60_000) == 50_000  # pausa até o fim: o player para ali
    assert src.seek_target(8_000, -10_000, [(0, 5_000)], 60_000) == 5_000      # pausa no começo: o primeiro áudio
