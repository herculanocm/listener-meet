"""F5.26 (D-112): contagem de vozes pendentes que bloqueiam o vídeo e a faixa de texto MP4/ASS (uma amostra por legenda,
falas ao mesmo tempo juntas, escape de contrabarra, e o MP4 relido com as três faixas e as legendas nos tempos da imagem)."""
from __future__ import annotations

import threading
from typing import Any

import pytest

from listener.media import audio as ma
from listener.media import cues as mc
from listener.media import guards
from listener.media.text import ass_text
from listener.media.video import write_video
from listener.model import ClusterStatus
from listener.pipeline import review
from listener.store.segments import ClusterInsert, SegmentInsert
from tests.test_rag_index import _pipeline_job


def _voices_meeting(store: Any) -> tuple[int, dict[str, int]]:
    """A reunião de 12 s com cinco vozes: Ana confirmada, A sem nome que fala, B a confirmar que não fala, C sem nome mesclada
    na Ana e D sem nome que só fala pela E, mesclada nela."""
    mid = store.create_meeting("Orçamento 2027", None, None, None)
    store.finish_meeting(mid, 12_000)
    job = _pipeline_job(store, mid)
    ana = store.people.create_person("Ana", role="CFO")
    ids = store.segments.insert_clusters([
        ClusterInsert(mid, job, "R", "SPK_0", 3000, None, None, ClusterStatus.CONFIRMED, person_id=ana),
        ClusterInsert(mid, job, "R", "SPK_1", 2000, None, None, ClusterStatus.UNNAMED),
        ClusterInsert(mid, job, "R", "SPK_2", 0, None, None, ClusterStatus.AMBIGUOUS, person_id=ana),
        ClusterInsert(mid, job, "R", "SPK_3", 1000, None, None, ClusterStatus.UNNAMED),
        ClusterInsert(mid, job, "R", "SPK_4", 0, None, None, ClusterStatus.UNNAMED),
        ClusterInsert(mid, job, "R", "SPK_5", 1000, None, None, ClusterStatus.UNNAMED)])
    store.segments.insert_segments([
        SegmentInsert(mid, job, "R", 0, 2000, "Bom dia a todos.", "pyannote", "final", "SPK_0", ids["SPK_0"], ana),
        SegmentInsert(mid, job, "R", 2500, 3500, "Oi, tudo bem?", "pyannote", "final", "SPK_1", ids["SPK_1"]),
        SegmentInsert(mid, job, "R", 7000, 8000, "Concordo.", "pyannote", "final", "SPK_3", ids["SPK_3"]),
        SegmentInsert(mid, job, "R", 8500, 9500, "Fechado.", "pyannote", "final", "SPK_5", ids["SPK_5"]),
        SegmentInsert(mid, job, "R", 10000, 10500, "   ", "pyannote", "final", "SPK_2", ids["SPK_2"])])
    review.merge(store, ids["SPK_3"], ids["SPK_0"])
    review.merge(store, ids["SPK_5"], ids["SPK_4"])
    return mid, ids


def test_only_pending_voices_that_speak_block_counting_the_speech_of_voices_merged_into_them(store):
    mid, ids = _voices_meeting(store)
    assert guards.blocking_voices(store, mid) == 2                  # A fala; D fala pela E; B só tem fala vazia
    review.ignore(store, ids["SPK_1"])                              # "Ignorar" conta como decisão (sai "Voz N")
    assert guards.blocking_voices(store, mid) == 1
    review.merge(store, ids["SPK_4"], ids["SPK_0"])                 # mesclada numa voz decidida
    assert guards.blocking_voices(store, mid) == 0


def test_the_notice_agrees_in_number():
    assert guards.blocked_text(2) == "2 vozes sem nome falam no vídeo. Decida quem é cada uma para salvar."
    assert guards.blocked_text(1) == "1 voz sem nome fala no vídeo. Decida quem é ela para salvar."


# ---------------------------------------------------------------- a faixa de texto (puro)
def test_the_text_track_has_one_sample_per_cue_with_the_speaker_and_simultaneous_cues_share_the_interval():
    alone = [mc.Cue(0, 1200, "Ana", "CFO", "Bom dia."), mc.Cue(1500, 2700, "Bia", "", "Oi.")]
    assert [(s.start_ms, s.end_ms, s.lines) for s in mc.text_track(alone, 10_000)] == [   # a sobra até a seguinte e até 1,5 s
        (0, 1500, ("Ana — CFO: Bom dia.",)), (1500, 4200, ("Bia: Oi.",))]
    both = [mc.Cue(0, 2000, "Ana", "CFO", "Falando."), mc.Cue(1000, 3000, "Bia", "", "Junto.")]
    assert [(s.start_ms, s.end_ms, s.lines) for s in mc.text_track(both, 4000)] == [
        (0, 1000, ("Ana — CFO: Falando.",)), (1000, 2000, ("Ana — CFO: Falando.", "Bia: Junto.")), (2000, 4000, ("Bia: Junto.",))]
    repeated = [mc.Cue(0, 1200, "Bia", "", "Sim."), mc.Cue(1200, 2400, "Bia", "", "Sim.")]  # coladas e iguais: duas, como na imagem
    assert [(s.start_ms, s.end_ms) for s in mc.text_track(repeated, 2400)] == [(0, 1200), (1200, 2400)]
    assert mc.text_track([]) == []


def test_the_text_sample_holds_the_cue_like_the_picture_until_the_next_or_the_end_of_the_file():
    """Revisão do diff: a imagem segura a legenda mais `HOLD_MS` quando nada começa antes; a amostra também, e o fim dela é
    uma troca da imagem (±1 ms)."""
    single = [mc.Cue(0, 2000, "Ana", "CFO", "Só eu.")]
    assert [(s.start_ms, s.end_ms) for s in mc.text_track(single, 10_000)] == [(0, 3500)]
    assert dict(mc.screens(single, 10_000))[3500] == mc.IDLE                 # a imagem apaga no mesmo ms
    assert [(s.start_ms, s.end_ms) for s in mc.text_track(single, 2800)] == [(0, 2800)]   # não passa o fim do arquivo
    cues = [mc.Cue(0, 2000, "Ana", "CFO", "um"), mc.Cue(2600, 4000, "Bia", "", "dois"), mc.Cue(9000, 9500, "Ana", "CFO", "três")]
    samples = mc.text_track(cues, 20_000)
    assert [(s.start_ms, s.end_ms) for s in samples] == [(0, 2600), (2600, 5500), (9000, 11_000)]
    changes = [t for t, _s in mc.screens(cues, 20_000)]
    for s in samples:
        assert any(abs(s.end_ms - t) <= 1 for t in changes), (s, changes)   # o fim da amostra é uma troca da imagem
        assert any(abs(s.start_ms - t) <= 1 for t in changes)


def test_the_text_of_a_sample_escapes_the_backslash_and_puts_one_line_per_speaker():
    assert ass_text(["Ana: a\\b {ok}", "Bia: oi"]) == "Ana: a" + chr(0x2216) + "b {ok}\\NBia: oi"


def test_speeches_for_uses_short_names_nicknames_and_deduplicates_role(store: Any) -> None:
    """F6.14: `speeches_for` aplica nomes curtos/apelidos, mantém cores por pessoa e não repete cargo já usado no desempate."""
    mid = store.create_meeting("Alinhamento", None, None, None)
    store.finish_meeting(mid, 8_000)
    job = _pipeline_job(store, mid)
    me_id = store.upsert_me("Eduardo Souza", role="Diretor")
    store.people.update_person(me_id, "Eduardo Souza", role="Diretor", nickname="Dudu")
    joao = store.people.create_person("João Carlos Pereira", role="PM")
    ana_cfo = store.people.create_person("Ana Silva", role="CFO")
    ana_cto = store.people.create_person("Ana Silva", role="CTO")
    ids = store.segments.insert_clusters([
        ClusterInsert(mid, job, "R", "SPK_0", 1400, None, None, ClusterStatus.CONFIRMED, person_id=joao),
        ClusterInsert(mid, job, "R", "SPK_1", 1400, None, None, ClusterStatus.CONFIRMED, person_id=ana_cfo),
        ClusterInsert(mid, job, "R", "SPK_2", 1400, None, None, ClusterStatus.CONFIRMED, person_id=ana_cto),
        ClusterInsert(mid, job, "R", "SPK_3", 1400, None, None, ClusterStatus.UNNAMED),
    ])
    store.segments.insert_segments([
        SegmentInsert(mid, job, "L", 0, 1500, "Começando.", "channel", "final", person_id=me_id, role_at_time="Diretor"),
        SegmentInsert(mid, job, "R", 1600, 3000, "Tudo certo.", "pyannote", "final", "SPK_0", ids["SPK_0"], joao),
        SegmentInsert(mid, job, "R", 3100, 4500, "Orçamento ok.", "pyannote", "final", "SPK_1", ids["SPK_1"], ana_cfo),
        SegmentInsert(mid, job, "R", 4600, 6000, "Arquitetura ok.", "pyannote", "final", "SPK_2", ids["SPK_2"], ana_cto),
        SegmentInsert(mid, job, "R", 6100, 7500, "Dúvida rápida.", "pyannote", "final", "SPK_3", ids["SPK_3"]),
    ])
    speeches = guards.speeches_for(store, mid, True)
    assert [(s.name, s.role) for s in speeches] == [
        ("Dudu", "Diretor"),
        ("João", "PM"),
        ("Ana Silva (CFO)", ""),
        ("Ana Silva (CTO)", ""),
        ("Voz 4", ""),
    ]
    assert speeches[0].color == 0 and speeches[2].color != speeches[3].color
    cues = mc.build_cues(speeches, [], 8_000)
    assert [mc.caption_line(c) for c in cues] == [
        "Dudu — Diretor: Começando.",
        "João — PM: Tudo certo.",
        "Ana Silva (CFO): Orçamento ok.",
        "Ana Silva (CTO): Arquitetura ok.",
        "Voz 4: Dúvida rápida.",
    ]


# ---------------------------------------------------------------- o MP4 com a faixa (Aceite)
def _write_and_read(store: Any, mid: int, cues: list[Any], out: Any) -> tuple[list[str], list[int], list[tuple[int, int, str]]]:
    """Grava o MP4 com a faixa (numa thread, como o exportador) e relê: os tipos das faixas, os quadros (ms) e as amostras de
    texto com conteúdo (começo e duração em ms, texto)."""
    import av

    from listener.media.pil_frames import PilFrameRenderer

    plan = ma.plan_audio(store, mid)
    assert plan is not None
    renderer = PilFrameRenderer("Orçamento 2027", "07/11/2026", cues)

    def run() -> None:
        try:
            write_video(store, plan, mc.screens(cues, plan.duration_ms), renderer.render, out, lambda _s, _f: False,
                        (renderer.width, renderer.height), mc.text_track(cues, plan.duration_ms))
        finally:
            store.close_thread()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(120)
    with av.open(str(out)) as c:
        kinds = [str(s.type) for s in c.streams]
        assert c.streams.subtitles[0].codec_context.name == "mov_text"
        frames = [round(float(f.time) * 1000) for f in c.decode(video=0)]
    with av.open(str(out)) as c:
        text = c.streams.subtitles[0]
        read = [(round(float(p.pts * text.time_base) * 1000), round(float(p.duration * text.time_base) * 1000), bytes(p)[2:].decode())
                for p in c.demux(text) if p.pts is not None and p.size > 2]
    return kinds, frames, read


def _assert_track(cues: list[Any], frames: list[int], read: list[tuple[int, int, str]], duration_ms: int) -> None:
    """Cada amostra relida tem o começo e a duração da sua (±1 ms), o texto dela e um quadro da imagem no começo e no fim."""
    samples = mc.text_track(cues, duration_ms)
    assert len(read) == len(samples)
    for (start, span, body), sample in zip(read, samples, strict=True):
        assert abs(start - sample.start_ms) <= 1 and abs(span - (sample.end_ms - sample.start_ms)) <= 1
        assert body == chr(10).join(line.replace(chr(92), chr(0x2216)) for line in sample.lines)   # \N vira a quebra de linha
        assert any(abs(start - t) <= 1 for t in frames)                     # a legenda da faixa troca com a imagem
        end = start + span                                                  # e sai com ela (ou no fim do arquivo)
        assert any(abs(end - t) <= 1 for t in frames) or abs(end - duration_ms) <= 1, (end, frames)


def test_the_mp4_has_video_audio_and_text_and_the_text_has_the_cue_times_of_the_picture(store, tmp_path):
    pytest.importorskip("av")
    pytest.importorskip("PIL")
    from tests.test_media_export import _speech_meeting

    mid = _speech_meeting(store)
    plan = ma.plan_audio(store, mid)
    assert plan is not None
    cues = mc.build_cues(guards.speeches_for(store, mid, True), plan.pauses, plan.duration_ms)
    kinds, frames, read = _write_and_read(store, mid, cues, tmp_path / "reuniao.mp4")
    assert kinds == ["video", "audio", "subtitle"] and len(cues) == len(read) == 4
    _assert_track(cues, frames, read, plan.duration_ms)
    assert read[0][2] == "Ana — CFO: Bom dia a todos."


def test_a_longer_mp4_keeps_the_text_times_across_blocks_gaps_repeats_and_simultaneous_speech(store, tmp_path):
    """34 s de áudio (quatro blocos de 10 s): uma legenda em cada bloco, uma cruzando os 10 s, duas iguais coladas, falas
    ao mesmo tempo e um silêncio de mais de 10 s."""
    pytest.importorskip("av")
    pytest.importorskip("PIL")
    from tests.test_media_export import _audio_meeting

    mid = _audio_meeting(store, seconds=34, pause=None)
    cues = [mc.Cue(500, 2000, "Ana", "CFO", "Começando."), mc.Cue(9200, 11300, "Bia", "", "Cruzando os dez segundos."),
            mc.Cue(11300, 12500, "Bia", "", "Sim."), mc.Cue(12500, 13700, "Bia", "", "Sim."),
            mc.Cue(14000, 16000, "Ana", "CFO", "Falo junto."), mc.Cue(15000, 17000, "Bia", "", "Eu também."),
            mc.Cue(29000, 31000, "Ana", "CFO", "Depois do silêncio a" + chr(92) + "b.")]
    kinds, frames, read = _write_and_read(store, mid, cues, tmp_path / "longa.mp4")
    assert kinds == ["video", "audio", "subtitle"] and len(read) == 8
    _assert_track(cues, frames, read, 34_000)
    assert read[-1][2] == "Ana — CFO: Depois do silêncio a" + chr(0x2216) + "b."
