"""Revisão de falantes e leitura (F2 L6): lógica sem Qt sobre um job do pipeline falso."""
from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from listener.fmt import points
from listener.model import ClusterStatus, EventType, MeetingStatus
from listener.pipeline import review
from listener.pipeline.review_suggest import similarity_to
from listener.pipeline.runner import JobRunner
from tests.fake_pipeline import FakeDeps
from tests.test_runner import CFG, SCRIPT, _record


@pytest.fixture
def platform(tmp_path, clock):
    """Tons a 16 kHz mono nos dois canais: sem reamostragem bloco a bloco, a gravação falsa custa 10x menos (a reamostragem
    é coberta em test_pipeline_core e test_recorder)."""
    from tests.fake_platform import FakePlatform

    return FakePlatform(tmp_path, clock=clock, r_format=(16000, 1), system_format=(16000, 1))


def _processed(platform, store) -> tuple[int, list[review.ReviewItem]]:
    store.upsert_me("Eu", role="Gerente")
    mid = _record(platform, store)
    store.jobs.enqueue(mid)
    job = store.jobs.claim(pid=1)
    assert JobRunner(store, FakeDeps(SCRIPT), job, config=CFG, heartbeat_thread=False).run() == "concluído"
    items = review.review_items(store, mid)
    return mid, items


def test_review_logic_confirm_new_person_merge_ignore_and_finish(platform, store, caplog):
    mid, items = _processed(platform, store)
    assert len(items) == 2 and all(i.pending and i.has_centroid and i.channel == "R" for i in items)      # o L do usuário não entra
    assert [i.title for i in items] == ["Voz SPK_0", "Voz SPK_1"] and items[0].summary() == "sem nome" and "min" in items[0].minutes_text
    assert len(review.pending(items)) == 2
    with pytest.raises(ValueError, match="escolha a pessoa"):
        review.confirm(store, items[0].cluster_id)                                   # sem sugestão, Enter não basta
    ana = review.new_person(store, items[0].cluster_id, "Ana", role="CFO")
    c0 = store.segments.get_cluster(items[0].cluster_id)
    assert c0["status"] == ClusterStatus.CONFIRMED and c0["person_id"] == ana
    segs = [s for s in store.segments.list_segments(mid) if s["cluster_id"] == items[0].cluster_id]
    assert segs and all(s["person_id"] == ana and s["role_at_time"] == "CFO" for s in segs)
    prof = store.profiles.profile_for(ana, "fake-tone-256")
    assert prof["n_samples"] == 1 and prof["sim_mean"] is None                       # sem similaridade medida: só o vetor
    emb = store.profiles.embeddings(prof["id"])
    assert [e[2] for e in emb] == ["confirmacao"]
    assert store._q("SELECT segment_id FROM voice_embeddings WHERE source = 'confirmacao'")[0][0] == segs[0]["id"]
    assert store._q("SELECT field, after FROM revisions WHERE entity = 'cluster'")[0]["after"] == str(ana)
    assert EventType.PROFILE_CONFIRM in [e["type"] for e in store.list_events(mid)]
    # mesma pessoa de novo (outro cluster): a nota pelas referências dela vai ao evento; o limiar sai das amostras (F5.15)
    sim = similarity_to(store, store.segments.get_cluster(items[1].cluster_id), ana)
    assert sim is not None and sim < 0.2
    with caplog.at_level(logging.INFO, logger="listener.pipeline.review"):
        review.confirm(store, items[1].cluster_id, ana)
    assert f"confirmada como pessoa {ana}" in caplog.text and "Ana" not in caplog.text        # D-056: o id, nunca o nome
    prof = store.profiles.profile_for(ana, "fake-tone-256")
    assert prof["n_samples"] == 2 and prof["sim_mean"] is None and prof["calib_n"] == 0 and prof["threshold"] is None
    assert next(e for e in reversed(store.list_events(mid)) if e["type"] == EventType.PROFILE_CONFIRM)["data"]["similarity"] == sim
    assert review.pending(review.review_items(store, mid)) == []
    # ignorar e mesclar: segmentos perdem a pessoa; a mescla segue a pessoa do alvo e registra revisão
    review.ignore(store, items[1].cluster_id)
    assert store.segments.get_cluster(items[1].cluster_id)["status"] == ClusterStatus.IGNORED
    assert all(s["person_id"] is None for s in store.segments.list_segments(mid) if s["cluster_id"] == items[1].cluster_id)
    review.merge(store, items[1].cluster_id, items[0].cluster_id)
    c1 = store.segments.get_cluster(items[1].cluster_id)
    assert c1["merged_into"] == items[0].cluster_id and c1["person_id"] == ana and c1["status"] == ClusterStatus.CONFIRMED
    assert review.review_items(store, mid)[1].summary().startswith("mesclada")
    with pytest.raises(ValueError):
        review.merge(store, items[0].cluster_id, items[1].cluster_id)                 # ciclo
    with pytest.raises(ValueError):
        review.merge(store, items[0].cluster_id, items[0].cluster_id)
    assert store.get_meeting(mid)["status"] == MeetingStatus.PROCESSED
    review.finish(store, mid)
    assert store.get_meeting(mid)["status"] == MeetingStatus.REVIEWED
    assert review.new_person(store, items[0].cluster_id, "ana") == ana                # nome repetido reaproveita a pessoa
    with pytest.raises(ValueError):
        review.new_person(store, items[0].cluster_id, "  ")


def test_clip_range_from_segments_or_stitch_and_transcript_rows(platform, store):
    mid, items = _processed(platform, store)
    rng = review.clip_range(store, items[0].cluster_id)
    assert rng is not None and rng[0] == "R" and 0 < rng[2] - rng[1] <= 5000
    samples, sr = review.decode_clip(store, mid, *rng)
    assert sr == 16000 and len(samples) == round((rng[2] - rng[1]) * 16)
    assert review.clip_range(store, 9999) is None
    # antes dos segmentos (job interrompido na transcrição): o trecho vem do artefato da costura, com áudio decodificável
    plat3 = type(platform)(platform.tmp)
    mid3 = _record(plat3, store)
    store.jobs.enqueue(mid3)
    job3 = store.jobs.claim(pid=1)
    assert JobRunner(store, FakeDeps(SCRIPT, fail_once_at={("R", 0)}), job3, config=CFG, heartbeat_thread=False).run() == "erro"
    pending_items = review.review_items(store, mid3)
    assert pending_items and store.segments.count_segments(mid3) == 0
    rng3 = review.clip_range(store, pending_items[0].cluster_id)
    assert rng3 is not None and rng3[0] == "R" and 0 < rng3[2] - rng3[1] <= 5000
    assert review.decode_clip(store, mid3, *rng3)[0].size == round((rng3[2] - rng3[1]) * 16)
    # leitura: nome, cargo e ponto de reprodução (plataforma nova: o relógio manual da anterior já andou 3 s)
    mid2, items2 = _processed(type(platform)(platform.tmp), store)
    review.new_person(store, items2[0].cluster_id, "Ana", role="CFO")
    rows = review.transcript_rows(store, mid2)
    assert [r.line for r in rows] == ["[00:00] Ana — CFO: bom dia pessoal", "[00:00] Eu — Gerente: oi gente sim claro",
                                      "[00:01] Voz 2: tudo certo então"]
    assert rows[0].play_from_ms == 50 and rows[1].play_from_ms == 150 and rows[2].play_from_ms == 1600 - 150
    assert rows[2].role == "" and rows[0].stamp == "00:00"


def test_reading_does_not_name_pending_voices_and_merge_into_suggestion_confirms_nobody(platform, store):
    """R2-07/R2-08: a sugestão guardada em `sem_nome` não vira nome na leitura nem pessoa numa mescla."""
    import numpy as np

    store.upsert_me("Eu", role="Gerente")
    mid = _record(platform, store)
    ana = store.people.create_person("Ana")
    far = np.zeros(256, np.float32)
    far[200] = 1.0                                                                        # perfil longe dos tons
    from listener.model import EmbeddingSource

    store.profiles.confirm(ana, "fake-tone-256", far, None, source=EmbeddingSource.ENROLL)
    store.jobs.enqueue(mid)
    job = store.jobs.claim(pid=1)
    assert JobRunner(store, FakeDeps(SCRIPT), job, config=CFG, heartbeat_thread=False).run() == "concluído"
    items = review.review_items(store, mid)
    assert all(i.status == ClusterStatus.UNNAMED and i.person_id == ana for i in items)   # sugestão guardada
    assert items[0].summary().startswith("sem nome; parecida com Ana")
    rows = review.transcript_rows(store, mid)
    assert [r.name for r in rows if r.channel == "R"] == ["Voz 1", "Voz 2"]                # e não "Ana"
    review.merge(store, items[1].cluster_id, items[0].cluster_id)
    assert [r.name for r in review.transcript_rows(store, mid) if r.channel == "R"] == ["Voz 1", "Voz 1"]   # F5.5: o número do alvo
    c1 = store.segments.get_cluster(items[1].cluster_id)
    assert c1["merged_into"] == items[0].cluster_id and c1["status"] == ClusterStatus.UNNAMED and c1["person_id"] == ana
    assert [e[2] for e in store.profiles.embeddings(store.profiles.profile_for(ana, "fake-tone-256")["id"])] == ["cadastro"]
    review.confirm(store, items[0].cluster_id)                                           # agora sim: Enter aceita a sugestão
    assert review.transcript_rows(store, mid)[0].name == "Ana"
    assert [r.name for r in review.transcript_rows(store, mid) if r.channel == "R"] == ["Ana", "Ana"]   # a mesclada segue o alvo


def test_reconfirming_with_another_person_invalidates_the_old_vector(platform, store):
    """R2-09: "outra pessoa" depois de um erro: o vetor sai do centroide da pessoa anterior (fonte `invalidado`, nada apagado)."""
    mid, items = _processed(platform, store)
    ana = review.new_person(store, items[0].cluster_id, "Ana")
    bia = review.new_person(store, items[0].cluster_id, "Bia")
    pa, pb = store.profiles.profile_for(ana, "fake-tone-256"), store.profiles.profile_for(bia, "fake-tone-256")
    assert pa["n_samples"] == 0 and not pa["centroid"].any() and pb["n_samples"] == 1
    assert [e[2] for e in store.profiles.embeddings(pa["id"])] == ["invalidado"]           # CP3: continua gravado
    assert store._q("SELECT cluster_id FROM voice_embeddings WHERE source = 'invalidado'")[0][0] == items[0].cluster_id
    rev = store._q("SELECT entity, entity_id, field FROM revisions WHERE field = 'invalidado'")
    assert len(rev) == 1 and rev[0]["entity"] == "voice_profile" and rev[0]["entity_id"] == pa["id"]
    assert all(s["person_id"] == bia for s in store.segments.list_segments(mid) if s["cluster_id"] == items[0].cluster_id)
    review.confirm(store, items[0].cluster_id)                                           # Enter de novo na mesma pessoa: nada muda
    assert store.profiles.profile_for(bia, "fake-tone-256")["n_samples"] == 1


def _samples(store, person_id: int) -> tuple[int, list[str]]:
    """(amostras do perfil, fontes dos vetores na ordem) da pessoa, no modelo do pipeline falso."""
    prof = store.profiles.profile_for(person_id, "fake-tone-256")
    return int(prof["n_samples"]), [e[2] for e in store.profiles.embeddings(prof["id"])]


def test_ignoring_or_merging_a_confirmed_voice_into_nobody_unlearns_it(platform, store):
    """P-03 (F5.11): ignorar a voz confirmada, ou mesclá-la numa voz sem pessoa, tira o vetor do perfil como a troca de
    pessoa (R2-09): fonte `invalidado`, nada apagado (CP3), com uma revisão; mesclada na mesma pessoa, o vetor fica. Mesclada
    numa voz sem pessoa, as falas dela perdem o nome, como no "Ignorar"; `learned` diz se o perfil tem o vetor da voz."""
    from listener.store.segments import ClusterInsert

    mid, items = _processed(platform, store)
    first, second = items[0].cluster_id, items[1].cluster_id
    ana = review.new_person(store, first, "Ana")
    assert {i.cluster_id: i.learned for i in review.review_items(store, mid)} == {first: True, second: False}
    review.ignore(store, first)
    assert _samples(store, ana) == (0, ["invalidado"]) and not review.review_items(store, mid)[0].learned
    review.confirm(store, first, ana)                                                     # escolhida de novo: aprende de novo
    review.confirm(store, second, ana)
    review.merge(store, first, second)                                                    # na mesma pessoa: nada sai
    assert _samples(store, ana) == (2, ["invalidado", "confirmacao", "confirmacao"])
    job = store.segments.current_job_id(mid)
    store.segments.insert_clusters([ClusterInsert(mid, job, "R", "SPK_9", 10, None, None, ClusterStatus.UNNAMED)])
    nobody = next(i.cluster_id for i in review.review_items(store, mid) if i.label == "SPK_9")
    review.merge(store, second, nobody)                                                   # numa voz sem pessoa: sai
    assert _samples(store, ana) == (1, ["invalidado", "confirmacao", "invalidado"])
    assert all(s["person_id"] is None for s in store.segments.list_segments(mid) if s["cluster_id"] == second)   # sem o nome
    rev = store._q("SELECT after FROM revisions WHERE entity = 'voice_profile' AND field = 'invalidado' ORDER BY id")
    assert [r["after"] for r in rev] == [ClusterStatus.IGNORED, f"cluster {nobody}"]
    merged = store.segments.get_cluster(second)                                           # revisão: a voz perde a pessoa,
    assert merged["person_id"] is None and merged["status"] == ClusterStatus.UNNAMED      # como no "Ignorar"
    review.confirm(store, second, ana)                                                    # e confirmar de novo ensina de novo
    assert _samples(store, ana)[0] == 2


def test_the_voice_card_speaks_percent_and_points():
    """U-177: o cartão da voz na mesma língua da janela; a margem de 1 diz "1 ponto"."""
    item = review.ReviewItem(7, "SPK_1", "R", ClusterStatus.AMBIGUOUS, 60_000, 3, "Ana", 0.584, 0.012, None, True)
    assert item.summary() == "pela voz: Ana (similaridade 58 %, margem 1 ponto)"
    assert replace(item, similarity=-0.1, margin=None).summary() == "pela voz: Ana (similaridade 0 %)"
    assert (points(0.0), points(0.03), points(0.105)) == ("0 pontos", "3 pontos", "11 pontos")


def test_short_display_names_uses_first_name_and_disambiguates_duplicates():
    from listener.pipeline import voices

    # Nomes únicos na reunião: apenas o primeiro nome
    assert voices.short_display_names({1: "Herculano Cunha Madureira", 2: "Rodrigo Lima", 3: "Carla Dias"}) == {
        1: "Herculano",
        2: "Rodrigo",
        3: "Carla",
    }
    # Dois com o mesmo primeiro nome: acrescenta o segundo nome apenas aos homônimos
    assert voices.short_display_names({1: "Ana Silva", 2: "Ana Costa", 3: "Bruno Reis"}) == {
        1: "Ana Silva",
        2: "Ana Costa",
        3: "Bruno",
    }
    # Partículas em PT-BR (de/da/do/das/dos/e) permanecem ligadas ao sobrenome seguinte
    assert voices.short_display_names({1: "João de Souza", 2: "João da Silva Oliveira"}) == {
        1: "João de Souza",
        2: "João da Silva",
    }
    # Nomes compostos empatados nos dois primeiros termos avançam até distinguir
    assert voices.short_display_names({1: "Ana Paula Silva", 2: "Ana Paula Costa", 3: "Ana Beatriz Rocha"}) == {
        1: "Ana Paula Silva",
        2: "Ana Paula Costa",
        3: "Ana Beatriz",
    }
    # Colisão ignorando acento/caixa e pessoa com nome simples vs composto
    assert voices.short_display_names({1: "André Lima", 2: "Andre Costa", 3: "Ana", 4: "Ana Rocha"}) == {
        1: "André Lima",
        2: "Andre Costa",
        3: "Ana",
        4: "Ana Rocha",
    }
    # Nomes completos idênticos em pessoas distintas terminam sem laço infinito
    assert voices.short_display_names({1: "Ana Silva", 2: "Ana Silva"}) == {1: "Ana Silva", 2: "Ana Silva"}


def test_short_display_names_cleans_tags_and_handles_particles():
    from listener.pipeline import voices

    # Separadores (-, meia-risca, travessão, /, |, parênteses), hífen colado preservado e fallbacks sem string vazia
    assert voices.short_display_names({
        1: "Jean-Luc Picard - Frota",
        2: "Ana Silva (Acme)",
        3: "Bruno Costa | Externo",
        4: "Carla Dias/Jurídico",
        5: "Diego Lima — Financeiro",
        6: "Elena Rocha \u2013 Operações",
        7: "(Convidado)",
        8: "---",
    }) == {
        1: "Jean-Luc", 2: "Ana", 3: "Bruno", 4: "Carla",
        5: "Diego", 6: "Elena", 7: "Convidado", 8: "---",
    }
    # Partículas estrangeiras e na posição 0 ("Van Gogh", "De la Cruz") não cortam na partícula
    assert voices.short_display_names({
        1: "Van Gogh",
        2: "De la Cruz Silva",
        3: "Ludwig van der Beethoven",
        4: "Ludwig von Mises",
        5: "Maria del Carmen",
        6: "Maria di Angelo",
    }) == {
        1: "Van Gogh",
        2: "De la Cruz",
        3: "Ludwig van der Beethoven",
        4: "Ludwig von Mises",
        5: "Maria del Carmen",
        6: "Maria di Angelo",
    }


def test_short_display_names_nicknames_and_metadata_disambiguation():
    from listener.pipeline import voices
    from listener.pipeline.voices import SpeakerMeta

    # Apelido com precedência; colisão entre apelido e primeiro nome expande quem não usa apelido
    assert voices.short_display_names({
        1: SpeakerMeta("Leonardo Costa", nickname="Léo"),
        2: SpeakerMeta("Léo Oliveira"),
        3: SpeakerMeta("Eduardo Silva", nickname="Dudu"),
    }) == {1: "Léo", 2: "Léo Oliveira", 3: "Dudu"}

    # Apelido duplicado com cargo distinto usa cargo; sem metadado distintivo usa sobrenome de name (pulando já contido)
    assert voices.short_display_names({
        1: SpeakerMeta("João Silva", nickname="Jota", role="CFO"),
        2: SpeakerMeta("José Costa", nickname="Jota", role="CTO"),
    }) == {1: "Jota (CFO)", 2: "Jota (CTO)"}
    assert voices.short_display_names({
        1: SpeakerMeta("Ana Paula Silva", nickname="Paula", role="Dev"),
        2: SpeakerMeta("Maria Paula Costa", nickname="Paula", role="Dev"),
        3: SpeakerMeta("Paula Silva", role="PM"),
    }) == {1: "Paula Silva (Dev)", 2: "Paula Costa", 3: "Paula Silva (PM)"}

    # Desempate role -> company -> tag; grupo 3+ combina num único parêntese " · "; não polui quando todos têm mesmo cargo
    assert voices.short_display_names({
        1: SpeakerMeta("Ana Silva", role="CFO", company="Acme"),
        2: SpeakerMeta("Ana Silva", role="CFO", company="Beta"),
        3: SpeakerMeta("Ana Silva", role="CTO", company="Acme"),
    }) == {1: "Ana Silva (CFO · Acme)", 2: "Ana Silva (CFO · Beta)", 3: "Ana Silva (CTO)"}
    assert voices.short_display_names({
        1: SpeakerMeta("Bruno Lima (SP)", role="Dev", company="Acme"),
        2: SpeakerMeta("Bruno Lima (RJ)", role="Dev", company="Acme"),
    }) == {1: "Bruno Lima (SP)", 2: "Bruno Lima (RJ)"}
    assert voices.short_display_names({
        1: SpeakerMeta("Carlos Dias", role="Dev"),
        2: SpeakerMeta("Carlos Dias", role="Dev"),
    }) == {1: "Carlos Dias", 2: "Carlos Dias"}


def test_short_display_names_atomic_tags_partial_roles_and_particle_nicknames():
    from listener.pipeline import voices
    from listener.pipeline.voices import SpeakerMeta

    # Tags atômicas em `quals`: não duplicam `(TI · SP · TI · SP)` na volta seguinte do laço
    assert voices.short_display_names({
        1: "Ana Silva (TI) - SP",
        2: "Ana Silva (TI · SP)",
        3: "Ana Silva (RH)",
    }) == {1: "Ana Silva (TI · SP)", 2: "Ana Silva (TI · SP)", 3: "Ana Silva (RH)"}

    # 3 pessoas com apelido igual e cargos parcialmente distintos: desempata cargo e depois sobrenome só nos empatados
    assert voices.short_display_names({
        1: SpeakerMeta("Roberto Silva", nickname="Beto", role="Dev"),
        2: SpeakerMeta("Alberto Costa", nickname="Beto", role="Dev"),
        3: SpeakerMeta("Carlos Mendes", nickname="Beto", role="PM"),
    }) == {1: "Beto Silva (Dev)", 2: "Beto Costa (Dev)", 3: "Beto (PM)"}

    # Apelido contendo a palavra significativa de unidade com partícula ("da Silva") não repete "João Silva da Silva"
    assert voices.short_display_names({
        1: SpeakerMeta("João da Silva", nickname="João Silva"),
        2: SpeakerMeta("João Costa", nickname="João Silva"),
    }) == {1: "João Silva", 2: "João Silva Costa"}


def test_meeting_display_names_and_role_in_display_name():
    from listener.pipeline import voices

    people = {
        1: {"id": 1, "name": "Ana Silva", "nickname": "", "role": "CFO", "company": "Acme"},
        2: {"id": 2, "name": "Ana Silva", "nickname": None, "role": "CFO", "company": "Acme"},
        3: {"id": 3, "name": "Eduardo Costa", "nickname": "Dudu", "role": "PM", "company": "Acme"},
    }
    assert voices.meeting_display_names(people, [1, 2, 3], roles_at_time={2: "CTO"}) == {
        1: "Ana Silva (CFO)",
        2: "Ana Silva (CTO)",
        3: "Dudu",
    }
    assert voices.role_in_display_name("Ana Silva (CFO)", "CFO") is True
    assert voices.role_in_display_name("Ana Silva (Direção)", "direcao") is True
    assert voices.role_in_display_name("Ana Silva (CFO · Acme)", "cfo") is True
    assert voices.role_in_display_name("Ana Silva (Tech Lead · Web)", "Tech Lead · Web") is True
    assert voices.role_in_display_name("(CFO)", "CFO") is False
    assert voices.role_in_display_name("Ana Silva (Acme)", "CFO") is False
    assert voices.role_in_display_name("Ana Silva", "CFO") is False
    assert voices.role_in_display_name("Ana Silva (CFO)", "") is False


def test_nickname_privacy_and_revisions_in_review_person(platform, store, caplog):
    from pathlib import Path

    from listener.pipeline import review_person
    from tests import log_privacy

    canary = "ApelidoCanarioSigiloso99"
    assert log_privacy.leaks(Path("listener/pipeline/review_person.py")) == []
    assert log_privacy.leaks(Path("listener/pipeline/profile_ops.py")) == []
    mid, items = _processed(platform, store)
    with caplog.at_level(logging.INFO, logger="listener.pipeline.review"):
        pid = review_person.create_person(store, items[0].cluster_id, "Ana Souza", "CFO", nickname=canary)
        assert store.people.get_person(pid)["nickname"] == canary
        reindex = review_person.edit_person(store, pid, mid, "Ana Souza", "CFO", nickname="OutroCanario77")
        assert reindex == [] and store.people.get_person(pid)["nickname"] == "OutroCanario77"
        assert review_person.edit_person(store, pid, mid, "Ana Souza", "CFO") == []
        assert store.people.get_person(pid)["nickname"] == "OutroCanario77"                # None preserva apelido
        assert review_person.edit_person(store, pid, mid, "Ana Souza", "CFO", nickname="") == []
        assert store.people.get_person(pid)["nickname"] is None
    assert canary not in caplog.text and "OutroCanario77" not in caplog.text
    revs = store._q("SELECT before, after FROM revisions WHERE entity = 'person' AND entity_id = ? AND field = 'nickname' ORDER BY id",
                    (pid,))
    assert [tuple(r) for r in revs] == [(canary, "OutroCanario77"), ("OutroCanario77", None)]
