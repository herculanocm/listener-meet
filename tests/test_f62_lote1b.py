"""Testes do Lote 6.2B (F6.2, D-124, CP11, CP2): 2ª opinião por áudio sob CP11, prompt `identify` e `check_identify`."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.llm import prompts
from listener.llm.evidence import AUDIO_CONFIDENCE_FACTOR, CONFIDENCE_PENALTY, check_identify
from listener.llm.jobconfig import LlmJobConfig
from listener.llm.prompts.common import Line, MeetingCtx, Person
from listener.llm.prompts.identify import IdentifyCtx
from listener.llm.types import AudioPart, ProviderKind, Role
from listener.model import ClusterStatus
from listener.pipeline import identify_audio
from listener.pipeline.identify_audio import (
    PENDING_STATUSES,
    build_pending_audio_parts,
    pick_cluster_clip_range,
    supports_identify_audio,
)
from listener.pipeline.runner import USER_CLUSTER
from listener.store import Store

FROZEN_PATH = Path(__file__).parent / "data" / "prompts_ptbr.json"


def _tone_chunk(store: Store, meeting_id: int, channel: str = "R", t0_ms: int = 0, dur_s: float = 10.0, sr: int = 16_000) -> None:
    n = int(dur_s * sr)
    samples = (0.15 * np.sin(np.linspace(0, 2 * np.pi * 240 * dur_s, n))).astype(np.float32)
    store.audio.insert_chunk(meeting_id, channel, 0, t0_ms, n, sr, 0, encode_flac(samples, sr))


def test_supports_identify_audio_respects_toggle_and_strong_model_capability():
    gemini_on = LlmJobConfig(provider_id="gemini", provider_kind=ProviderKind.GEMINI, fast_model="gemini-2.5-flash",
                             strong_model="gemini-3.1-pro-preview", audio_second_opinion=True)
    gemini_off = LlmJobConfig(provider_id="gemini", provider_kind=ProviderKind.GEMINI, fast_model="gemini-2.5-flash",
                              strong_model="gemini-3.1-pro-preview", audio_second_opinion=False)
    openai_audio = LlmJobConfig(provider_id="openai", provider_kind=ProviderKind.OPENAI, fast_model="gpt-4.1-mini",
                                strong_model="gpt-4o-audio-preview", audio_second_opinion=True)
    openai_text_strong = LlmJobConfig(provider_id="openai", provider_kind=ProviderKind.OPENAI, fast_model="gpt-4o-audio-preview",
                                      strong_model="gpt-5", audio_second_opinion=True)
    openai_gpt41 = LlmJobConfig(provider_id="openai", provider_kind=ProviderKind.OPENAI, fast_model="gpt-4.1-mini",
                                strong_model="gpt-4.1", audio_second_opinion=True)
    claude_on = LlmJobConfig(provider_id="anthropic", provider_kind=ProviderKind.ANTHROPIC, fast_model="claude-haiku-5-5",
                             strong_model="claude-opus-5-5", audio_second_opinion=True)
    local_on = LlmJobConfig(provider_id="local", provider_kind=ProviderKind.LOCAL, fast_model="multilingual-e5-small",
                            strong_model="multilingual-e5-small", audio_second_opinion=True)
    fallback_fast = LlmJobConfig(provider_id="gemini", provider_kind=ProviderKind.GEMINI, fast_model="gemini-2.5-flash",
                                 strong_model="", audio_second_opinion=True)
    invalid = LlmJobConfig(provider_id="x", provider_kind="desconhecido", strong_model="gemini-2.5-pro", audio_second_opinion=True)
    empty_model = LlmJobConfig(provider_id="gemini", provider_kind=ProviderKind.GEMINI, fast_model="", strong_model="",
                               audio_second_opinion=True)

    assert supports_identify_audio(gemini_on) is True
    assert supports_identify_audio(gemini_off) is False
    assert supports_identify_audio(openai_audio) is True
    assert supports_identify_audio(openai_text_strong) is False        # checa strong_model, nunca fast_model
    assert supports_identify_audio(openai_gpt41) is False
    assert supports_identify_audio(claude_on) is False
    assert supports_identify_audio(local_on) is False
    assert supports_identify_audio(fallback_fast) is True              # model_for(True) cai em fast_model se strong vazio
    assert supports_identify_audio(invalid) is False
    assert supports_identify_audio(empty_model) is False


def test_pick_cluster_clip_range_selects_longest_trims_and_falls_back_to_1s():
    segments = [
        {"id": 1, "cluster_id": 10, "channel": "R", "t_start_ms": 0, "t_end_ms": 1_500, "text": "curta"},
        {"id": 2, "cluster_id": 10, "channel": "R", "t_start_ms": 2_000, "t_end_ms": 16_000, "text": "fala longa do falante"},
        {"id": 3, "cluster_id": 11, "channel": "R", "t_start_ms": 17_000, "t_end_ms": 20_500, "text": "outro falante"},
        {"id": 4, "cluster_id": 12, "channel": "R", "t_start_ms": 21_000, "t_end_ms": 22_400, "text": "meio curta"},
        {"id": 5, "cluster_id": 13, "channel": "R", "t_start_ms": 23_000, "t_end_ms": 23_800, "text": "curta demais"},
    ]
    # Recorta 14 s -> 8 s centrado dentro de [2000, 16000]
    picked_long = pick_cluster_clip_range(10, segments, min_ms=2_000, max_ms=8_000)
    assert picked_long == ("R", 5_000, 13_000)
    assert pick_cluster_clip_range(11, segments, min_ms=2_000, max_ms=8_000) == ("R", 17_000, 20_500)
    # Sem segmento >= 2 s, cai para >= 1 s
    assert pick_cluster_clip_range(12, segments, min_ms=2_000, max_ms=8_000) == ("R", 21_000, 22_400)
    # Abaixo de 1 s: None
    assert pick_cluster_clip_range(13, segments, min_ms=2_000, max_ms=8_000) is None
    assert pick_cluster_clip_range(999, segments) is None


def test_cp11_guard_rejects_auto_confirmed_merged_and_user_channel(store: Store, caplog: pytest.LogCaptureFixture):
    assert set(PENDING_STATUSES) == {str(ClusterStatus.AMBIGUOUS), str(ClusterStatus.UNNAMED)}
    mid = store.create_meeting("Reunião Sigilosa", None, None, None)
    _tone_chunk(store, mid, "R", 0, 12.0)
    _tone_chunk(store, mid, "L", 0, 12.0)
    clusters = [
        {"id": 1, "channel": "R", "cluster": "SPK_AUTO", "status": str(ClusterStatus.AUTO), "speech_ms": 9_000,
         "merged_into": None, "llm_name": "Carlos Diretor"},
        {"id": 2, "channel": "R", "cluster": "SPK_CONF", "status": str(ClusterStatus.CONFIRMED), "speech_ms": 8_500,
         "merged_into": None, "llm_name": "Ana CFO"},
        {"id": 3, "channel": "R", "cluster": "SPK_IGN", "status": str(ClusterStatus.IGNORED), "speech_ms": 8_000,
         "merged_into": None},
        {"id": 4, "channel": "R", "cluster": "SPK_MERGED", "status": str(ClusterStatus.UNNAMED), "speech_ms": 7_500,
         "merged_into": 2},
        {"id": 5, "channel": "L", "cluster": USER_CLUSTER, "status": str(ClusterStatus.UNNAMED), "speech_ms": 7_000,
         "merged_into": None},
        {"id": 6, "channel": "L", "cluster": "__user__", "status": str(ClusterStatus.AMBIGUOUS), "speech_ms": 6_500,
         "merged_into": None},
        {"id": 7, "channel": "R", "cluster": "SPK_1", "status": str(ClusterStatus.AMBIGUOUS), "speech_ms": 4_000,
         "merged_into": None, "llm_name": "Mariana Silva"},
        {"id": 8, "channel": "R", "cluster": "SPK_2", "status": str(ClusterStatus.UNNAMED), "speech_ms": 6_000,
         "merged_into": None},
    ]
    segments = [
        {"id": idx, "cluster_id": c["id"], "channel": c["channel"], "t_start_ms": 1_000, "t_end_ms": 4_500, "text": "fala"}
        for idx, c in enumerate(clusters, start=1)
    ]
    cfg = LlmJobConfig(provider_id="gemini", provider_kind=ProviderKind.GEMINI, fast_model="gemini-2.5-flash",
                       strong_model="gemini-3.1-pro-preview", audio_second_opinion=True)

    with caplog.at_level(logging.DEBUG, logger="listener.pipeline.identify_audio"):
        parts, attached = build_pending_audio_parts(store, mid, clusters, segments, cfg)

    assert attached == frozenset({"SPK_1", "SPK_2"})
    assert [p.label for p in parts] == ["voz SPK_2", "voz SPK_1"]      # ordenado por speech_ms DESC
    assert all(p.mime == "audio/flac" and p.data.startswith(b"fLaC") for p in parts)
    for forbidden in ("Carlos", "Ana", "Mariana", "Sigilosa"):
        assert forbidden not in caplog.text
        assert all(forbidden not in p.label for p in parts)


def test_build_pending_audio_parts_encodes_flac_for_gemini_wav_for_openai_and_caps_max_clips(store: Store):
    mid = store.create_meeting("Teste Codec", None, None, None)
    _tone_chunk(store, mid, "R", 0, 12.0)
    clusters = [
        {"id": 1, "channel": "R", "cluster": "SPK_0", "status": str(ClusterStatus.UNNAMED), "speech_ms": 2_000, "merged_into": None},
        {"id": 2, "channel": "R", "cluster": "SPK_1", "status": str(ClusterStatus.AMBIGUOUS), "speech_ms": 7_000, "merged_into": None},
        {"id": 3, "channel": "R", "cluster": "SPK_2", "status": str(ClusterStatus.UNNAMED), "speech_ms": 5_000, "merged_into": None},
    ]
    segments = [
        {"id": 1, "cluster_id": 1, "channel": "R", "t_start_ms": 0, "t_end_ms": 3_000, "text": "um"},
        {"id": 2, "cluster_id": 2, "channel": "R", "t_start_ms": 3_500, "t_end_ms": 7_000, "text": "dois"},
        {"id": 3, "cluster_id": 3, "channel": "R", "t_start_ms": 7_500, "t_end_ms": 11_000, "text": "três"},
    ]
    gemini_cfg = LlmJobConfig(provider_id="gemini", provider_kind=ProviderKind.GEMINI, strong_model="gemini-3.1-pro-preview",
                              audio_second_opinion=True)
    openai_cfg = LlmJobConfig(provider_id="openai", provider_kind=ProviderKind.OPENAI, strong_model="gpt-4o-audio-preview",
                              audio_second_opinion=True)

    g_parts, g_attached = build_pending_audio_parts(store, mid, clusters, segments, gemini_cfg, max_clips=2)
    o_parts, o_attached = build_pending_audio_parts(store, mid, clusters, segments, openai_cfg, max_clips=2)

    assert g_attached == frozenset({"SPK_1", "SPK_2"}) and o_attached == frozenset({"SPK_1", "SPK_2"})
    assert [p.label for p in g_parts] == ["voz SPK_1", "voz SPK_2"]
    assert all(p.mime == "audio/flac" and p.data.startswith(b"fLaC") for p in g_parts)
    assert [p.label for p in o_parts] == ["voz SPK_1", "voz SPK_2"]
    assert all(p.mime == "audio/wav" and p.data.startswith(b"RIFF") for p in o_parts)


def test_build_pending_audio_parts_falls_back_gracefully_without_audio_or_on_error(
    store: Store, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
):
    mid = store.create_meeting("Sem Áudio", None, None, None)
    clusters = [{"id": 1, "channel": "R", "cluster": "SPK_0", "status": str(ClusterStatus.UNNAMED), "speech_ms": 4_000,
                 "merged_into": None}]
    segments = [{"id": 1, "cluster_id": 1, "channel": "R", "t_start_ms": 0, "t_end_ms": 3_000, "text": "oi"}]
    gemini_cfg = LlmJobConfig(provider_id="gemini", provider_kind=ProviderKind.GEMINI, strong_model="gemini-3.1-pro-preview",
                              audio_second_opinion=True)
    claude_cfg = LlmJobConfig(provider_id="anthropic", provider_kind=ProviderKind.ANTHROPIC, strong_model="claude-opus-5-5",
                              audio_second_opinion=True)

    # Sem chunks no banco: retorna vazio sem erro
    assert build_pending_audio_parts(store, mid, clusters, segments, gemini_cfg) == ((), frozenset())

    # Provedor sem AUDIO_IN (CP2): cai para texto sem sequer decodificar
    called: list[int] = []

    def spy_decode(*_args: object, **_kwargs: object) -> tuple[np.ndarray, int]:
        called.append(1)
        return np.zeros(0, dtype=np.float32), 16_000

    monkeypatch.setattr(identify_audio, "decode_range", spy_decode)
    assert build_pending_audio_parts(store, mid, clusters, segments, claude_cfg) == ((), frozenset())
    assert called == []

    # Erro de E/S na decodificação: degrada sem quebrar e nunca vaza caminho no log (D-053)
    def boom(*_args, **_kwargs):
        raise OSError(r"C:\Users\segredo_pessoal\listener-audio.db ausente")

    monkeypatch.setattr(identify_audio, "decode_range", boom)
    with caplog.at_level(logging.DEBUG, logger="listener.pipeline.identify_audio"):
        assert build_pending_audio_parts(store, mid, clusters, segments, gemini_cfg) == ((), frozenset())
    assert "segredo_pessoal" not in caplog.text and "listener-audio.db" not in caplog.text


def test_identify_prompt_byte_identical_without_audio_and_attaches_audio_when_present():
    from tests import prompt_cases as pc

    frozen = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))["cases"]
    for case in ("identify/bare-en", "identify/full"):
        assert pc.render(case) == frozen[case]
        assert pc.CASES[case][2].audio == ()

    mctx = MeetingCtx(None, "2026-10-29", None, (), (), "pt-BR")
    lines = (Line(101, 0, "Ana Souza (CFO)", "Bom dia, vamos começar pelo orçamento.", "SPK_0"),
             Line(102, 65_000, "SPK_2", "Valeu, Ana. O corte de 8% em {marketing} fica?", "SPK_2"))
    clip = AudioPart(b"fLaC-fake-bytes", "audio/flac", "voz SPK_2")
    ctx_audio = IdentifyCtx(mctx, lines, ("SPK_2", "SPK_3"), (Person(7, "Ana Souza", "CFO"),), audio=(clip,))
    msgs_audio = prompts.identify.build(ctx_audio)
    msgs_no_audio = prompts.identify.build(IdentifyCtx(mctx, lines, ("SPK_2", "SPK_3"), (Person(7, "Ana Souza", "CFO"),)))

    assert msgs_no_audio[1].audio == ()
    assert msgs_audio[0] == msgs_no_audio[0]                          # sistema / instruções / contrato intocados
    assert msgs_audio[1].role == Role.USER
    assert msgs_audio[1].audio == (clip,)
    assert "voz SPK_2" in msgs_audio[1].text and "apoio complementar" in msgs_audio[1].text


def test_check_identify_applies_audio_factor_without_weakening_hallucination_guard():
    segments = {1: ("Valeu, Rodrigo, fechamos o orçamento hoje.", 12_000), 2: ("Oi pessoal, bom dia.", 25_000)}

    # Retrocompatível sem audio_labels
    assert check_identify([], 0.8, segments) == ((), round(0.8 * CONFIDENCE_PENALTY, 3))
    ev_ok, conf_ok = check_identify([{"segment_id": 1, "quote": "Valeu, Rodrigo"}], 0.8, segments)
    assert len(ev_ok) == 1 and conf_ok == 0.8

    # Cluster apoiado por áudio, sem citação textual: fator mais suave (0,85)
    ev_audio, conf_audio = check_identify([], 0.8, segments, cluster="SPK_2", audio_labels=frozenset({"SPK_2"}))
    assert ev_audio == () and conf_audio == round(0.8 * AUDIO_CONFIDENCE_FACTOR, 3)

    # Também aceita rótulo "voz SPK_2" em audio_labels
    _, conf_voice_label = check_identify([], 0.8, segments, cluster="SPK_2", audio_labels=("voz SPK_2",))
    assert conf_voice_label == round(0.8 * AUDIO_CONFIDENCE_FACTOR, 3)

    # Outro cluster fora de audio_labels continua sofrendo penalidade padrão (0,5)
    _, conf_other = check_identify([], 0.8, segments, cluster="SPK_3", audio_labels=frozenset({"SPK_2"}))
    assert conf_other == round(0.8 * CONFIDENCE_PENALTY, 3)

    # Anti-alucinação preservada: citação inventada aplica 0,5 mesmo com áudio anexado
    ev_halluc, conf_halluc = check_identify([{"segment_id": 1, "quote": "texto inventado"}], 0.8, segments,
                                            cluster="SPK_2", audio_labels=frozenset({"SPK_2"}))
    assert ev_halluc == () and conf_halluc == round(0.8 * CONFIDENCE_PENALTY, 3)

    ev_mixed, conf_mixed = check_identify(
        [{"segment_id": 1, "quote": "Valeu, Rodrigo"}, {"segment_id": 999, "quote": "inexistente"}],
        0.8, segments, cluster="SPK_2", audio_labels=frozenset({"SPK_2"}),
    )
    assert len(ev_mixed) == 1 and conf_mixed == round(0.8 * CONFIDENCE_PENALTY, 3)
