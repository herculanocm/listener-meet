"""Controle de velocidade do player sem alterar o tom (F6 Lote 6A, U-189, CP14): algoritmo WSOLA puro em `numpy`
(CPU-only, sem dependência nova) para acelerar blocos PCM `float32` mono ou estéreo em 1x, 1,25x, 1,5x e 2x."""
from __future__ import annotations

import numpy as np

SPEEDS: tuple[float, ...] = (1.0, 1.25, 1.5, 2.0)
WIN_S = 0.030                    # janela de análise/síntese (~30 ms: cobre dois períodos de voz grave)
SEARCH_S = 0.008                 # janela de busca WSOLA (±8 ms ao redor da posição nominal)


def format_speed(speed: float) -> str:
    """Formata a velocidade em PT-BR compacto: `"1x"`, `"1,25x"`, `"1,5x"`, `"2x"`."""
    return f"{float(speed):g}".replace(".", ",") + "x"


def valid_speed(speed: float) -> float:
    """Valida e normaliza a velocidade para o valor canônico em `SPEEDS`; recusa valores fora da grade."""
    val = float(speed)
    for item in SPEEDS:
        if abs(val - item) < 1e-6:
            return item
    raise ValueError(f"velocidade não suportada: {speed!r}")


def next_speed(speed: float) -> float:
    """Próxima velocidade no ciclo `1x -> 1,25x -> 1,5x -> 2x -> 1x`."""
    val = float(speed)
    for idx, item in enumerate(SPEEDS):
        if abs(val - item) < 1e-6:
            return SPEEDS[(idx + 1) % len(SPEEDS)]
    return SPEEDS[0]


def _best_offset(mono: np.ndarray, natural_pos: int, nominal_pos: int, hop: int, search: int, max_start: int) -> int:
    """Escolhe o deslocamento perto de `nominal_pos` mais alinhado em fase à continuação natural do bloco anterior."""
    clamped = max(0, min(max_start, nominal_pos))
    lo = max(0, clamped - search)
    hi = min(max_start, clamped + search)
    if lo >= hi:
        return clamped
    tmpl_start = max(0, min(len(mono) - hop, natural_pos))
    template = mono[tmpl_start:tmpl_start + hop]
    if float(np.dot(template, template)) < 1e-12:
        return clamped
    region = mono[lo:hi + hop]
    if len(region) < hop:
        return clamped
    corr = np.correlate(region, template, mode="valid")
    return lo + int(np.argmax(corr))


def _stretch_tiny(x: np.ndarray, target_len: int) -> np.ndarray:
    """Fallback para fragmentos menores que uma janela mínima: reamostra por índices lineares."""
    idx = np.linspace(0, len(x) - 1, target_len, dtype=np.float64)
    if x.ndim == 1:
        return np.interp(idx, np.arange(len(x), dtype=np.float64), x).astype(np.float32)
    cols = [np.interp(idx, np.arange(len(x), dtype=np.float64), x[:, c]) for c in range(x.shape[1])]
    return np.stack(cols, axis=1).astype(np.float32)


def time_stretch_pcm(samples: np.ndarray, speed: float, sample_rate: int = 16000) -> np.ndarray:
    """Acelera (ou desacelera) `samples` (`float32` mono `(N,)` ou estéreo `(N, C)`) por `speed` via WSOLA sem alterar o tom."""
    rate = float(speed)
    if rate <= 0.0:
        raise ValueError(f"velocidade inválida: {speed!r}")
    if sample_rate <= 0:
        raise ValueError(f"taxa de amostragem inválida: {sample_rate!r}")
    x = np.asarray(samples, dtype=np.float32)
    if x.ndim not in (1, 2):
        raise ValueError(f"esperado PCM 1D ou 2D, recebido shape {x.shape}")
    n_in = int(x.shape[0])
    if n_in == 0 or abs(rate - 1.0) < 1e-6:
        return x.copy()
    target_len = max(1, round(n_in / rate))
    win_len = max(16, (round(sample_rate * WIN_S) // 2) * 2)
    if n_in < win_len:
        if n_in < 16:
            return _stretch_tiny(x, target_len)
        win_len = (n_in // 2) * 2
    syn_hop = win_len // 2
    search = max(8, min(syn_hop // 2, round(sample_rate * SEARCH_S)))
    mono = x if x.ndim == 1 else x.mean(axis=1, dtype=np.float32)
    win = (0.5 - 0.5 * np.cos(2.0 * np.pi * (np.arange(win_len, dtype=np.float32) + 0.5) / win_len)).astype(np.float32)
    win_apply = win if x.ndim == 1 else win[:, None]
    out_len = target_len + win_len
    out = np.zeros((out_len,) if x.ndim == 1 else (out_len, x.shape[1]), dtype=np.float32)
    weight = np.zeros(out_len, dtype=np.float32)
    max_start = n_in - win_len
    prev_in = 0
    k = 0
    while (out_pos := k * syn_hop) < target_len:
        if k == 0:
            best = 0
        else:
            nom = round(k * syn_hop * rate)
            best = _best_offset(mono, prev_in + syn_hop, nom, syn_hop, search, max_start)
        out[out_pos:out_pos + win_len] += x[best:best + win_len] * win_apply
        weight[out_pos:out_pos + win_len] += win
        prev_in = best
        k += 1
    head = out[:target_len]
    w = weight[:target_len]
    mask = w > 1e-6
    if x.ndim == 1:
        head[mask] /= w[mask]
    else:
        head[mask] /= w[mask, None]
    return head


__all__ = ["SEARCH_S", "SPEEDS", "WIN_S", "format_speed", "next_speed", "time_stretch_pcm", "valid_speed"]
