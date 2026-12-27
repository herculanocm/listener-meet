"""Semeia um banco fictício realista para as sondas de performance e interface (F6.3, Onda 0).

Uso:
  python scripts/ui_seed.py --db /tmp/f63_seed [--meetings 200] [--audio-min 60]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from listener.capture.audio import encode_flac  # noqa: E402
from listener.model import (ActionStatus, Attribution, ClusterStatus, JobKind, JobStatus, MeetingStatus,  # noqa: E402
                            SegmentSource, SummaryKind)
from listener.store import Store  # noqa: E402
from listener.store.actions import ActionInsert  # noqa: E402
from listener.store.segments import ClusterInsert, SegmentInsert  # noqa: E402
from listener.store.summaries import SummaryInsert  # noqa: E402

_FIRST = ("Ana", "Bruno", "Carla", "Diego", "Elena", "Fábio", "Gisele", "Heitor", "Iris", "Jorge")
_LAST = ("Silva", "Souza", "Lima", "Costa")
_ROLES = ("Engenharia", "Produto", "Design", "Dados", "Operações")
_COMPANIES = ("Empresa Alfa", "Empresa Beta", "Empresa Gama")
_TOPICS = ("Alinhamento Semanal", "Revisão de Arquitetura", "Planejamento Trimestral", "Acompanhamento de Entregas", "Retrospectiva")
_LINES = (
    "Precisamos fechar os marcos desta entrega até sexta-feira.",
    "Os testes de regressão rodaram sem falhas após o ajuste de ontem.",
    "Vou revisar o documento de requisitos e atualizar a lista de ações.",
    "Alguém tem pendências de ambiente para o próximo ciclo?",
)


def _seed_people(store: Store) -> tuple[int, list[int]]:
    me_id = store.upsert_me("Usuário Teste", "usuario@empresa.invalid", "Gerente de Produto", "Empresa Alfa")
    others: list[int] = []
    for idx in range(40):
        name = f"{_FIRST[idx % len(_FIRST)]} {_LAST[idx // len(_FIRST)]} {idx + 1:02d}"
        role = _ROLES[idx % len(_ROLES)]
        company = _COMPANIES[idx % len(_COMPANIES)]
        others.append(store.people.create_person(name, f"pessoa{idx + 1:02d}@exemplo.invalid", role, company))
    return me_id, others


def _seed_audio(store: Store, meeting_id: int, audio_min: int) -> None:
    sr = 16000
    frames = 60 * sr
    t = np.linspace(0.0, 60.0, frames, endpoint=False, dtype=np.float32)
    flac_l = encode_flac((np.sin(2.0 * np.pi * 220.0 * t) * 0.15).astype(np.float32), sr)
    flac_r = encode_flac((np.sin(2.0 * np.pi * 330.0 * t) * 0.15).astype(np.float32), sr)
    for idx in range(max(0, audio_min)):
        t_start_ms = idx * 60_000
        store.insert_chunk(meeting_id, "L", idx, t_start_ms, frames, sr, 0, flac_l)
        store.insert_chunk(meeting_id, "R", idx, t_start_ms, frames, sr, 0, flac_r)


def _seed_clusters(store: Store, mid: int, jid: int, p1: int, p2: int, *, pending_voice: bool) -> dict[str, int]:
    vec = np.ones(8, dtype=np.float32)
    c1 = ClusterInsert(mid, jid, "R", "SPEAKER_00", 120_000, vec, "fake-emb", ClusterStatus.CONFIRMED, p1, 0.88, 0.14)
    st2 = ClusterStatus.UNNAMED if pending_voice else ClusterStatus.AUTO
    c2 = ClusterInsert(mid, jid, "R", "SPEAKER_01", 90_000, vec, "fake-emb", st2, None if pending_voice else p2,
                       None if pending_voice else 0.72, None if pending_voice else 0.08)
    return store.segments.insert_clusters([c1, c2])


def _build_segments(mid: int, jid: int, count: int, me_id: int, p1: int, p2: int,
                    cids: dict[str, int], *, pending_voice: bool) -> list[SegmentInsert]:
    rows: list[SegmentInsert] = []
    for k in range(count):
        t0 = k * 5_000
        t1 = t0 + 4_200
        mod = k % 3
        text = _LINES[k % len(_LINES)]
        if mod == 0:
            rows.append(SegmentInsert(mid, jid, "L", t0, t1, text, str(Attribution.CHANNEL),
                                      str(SegmentSource.FINAL), None, None, me_id, "Gerente de Produto", None, None))
        elif mod == 1:
            rows.append(SegmentInsert(mid, jid, "R", t0, t1, text, str(Attribution.PYANNOTE),
                                      str(SegmentSource.FINAL), "SPEAKER_00", cids["SPEAKER_00"], p1, "Engenharia", 0.88, None))
        else:
            pid = None if pending_voice else p2
            rows.append(SegmentInsert(mid, jid, "R", t0, t1, text, str(Attribution.PYANNOTE),
                                      str(SegmentSource.FINAL), "SPEAKER_01", cids["SPEAKER_01"], pid,
                                      None if pid is None else "Produto", None if pid is None else 0.72, None))
    return rows


def _seed_artifacts(store: Store, mid: int, jid: int, p1: int, idx: int) -> None:
    store.summaries.insert(SummaryInsert(
        meeting_id=mid, kind=SummaryKind.PRE_SUMMARY, data_json="{}",
        text_llm=f"Resumo curto da reunião #{idx + 1} com próximos passos definidos.",
        provider="gemini", model="gemini-fake", prompt_version="pre_summary/1.0", job_id=jid, call_id=None, language="pt-BR",
    ))
    if idx % 2 == 0:
        sid = store.summaries.insert(SummaryInsert(
            meeting_id=mid, kind=SummaryKind.MINUTES, data_json="{}",
            text_llm=f"## Decisões\n- Escopo da entrega #{idx + 1} aprovado [00:15]\n\n## Ações\n- Revisar pendências.",
            provider="gemini", model="gemini-fake", prompt_version="minutes/1.0", job_id=jid, call_id=None, language="pt-BR",
        ))
        due = "2025-01-10" if idx % 6 == 0 else "2027-04-30"
        status = ActionStatus.DONE if idx % 10 == 0 else ActionStatus.OPEN
        store.actions.insert_many([ActionInsert(
            meeting_id=mid, summary_id=sid, text=f"Entregar revisão #{idx + 1}",
            owner_text="Responsável", owner_person_id=p1, due=due, t_ms=15_000,
            segment_id=None, job_id=jid, status=status,
        )])
    if idx % 5 == 0:
        store.add_marker(mid, 30_000, f"Marco principal #{idx + 1}")


def _seed_recording_meetings(store: Store, count: int) -> list[int]:
    """Insere `count` reuniões em `gravando` com 1 s de áudio FLAC para testes de queda (F6.5)."""
    ids: list[int] = []
    if count <= 0:
        return ids
    sr = 16000
    t = np.linspace(0.0, 1.0, sr, endpoint=False, dtype=np.float32)
    flac = encode_flac((np.sin(2.0 * np.pi * 240.0 * t) * 0.15).astype(np.float32), sr)
    for idx in range(count):
        mid = store.create_meeting(f"Gravação ativa #{idx + 1}", "system", None, None, language="pt-BR")
        store.insert_chunk(mid, "L", 0, 0, sr, sr, 0, flac)
        ids.append(mid)
    return ids


def _seed_change(store: Store, mids: list[int]) -> None:
    """F6.24. Duas atas da própria sonda com falas e prazos distintos."""
    from listener.store import series_changes

    series = store.series.create("Série de teste")
    first, last = mids[0], mids[2]
    for mid in (first, last):
        store.meetings.set_series(mid, series)
        segment = store.core.q("SELECT id FROM segments WHERE meeting_id=? AND t_start_ms=?", (mid, 15000))[0][0]
        store.core.execute("UPDATE action_items SET text=?, segment_id=? WHERE meeting_id=?", ("Entregar revisão", segment, mid))
    _seed_audio(store, last, 1)
    action = store.actions.list_for_meeting(last)[0]
    with store.transaction():
        sent = series_changes.candidates(store, last)
        proposal = {"candidate_id": 1, "current_index": 0, "kind": "due", "segment_id": action["segment_id"]}
        series_changes.record(store, last, sent, [proposal], {0: action["id"]})


def _seed_radar(store: Store, mids: list[int], me: int) -> None:
    """F6.25. Três atas, duas séries, doze itens e proposta de conclusão com áudio."""
    first, second = store.series.create("Projeto A"), store.series.create("Projeto B")
    initial = store.actions.list_for_meeting(mids[0])[0]["id"]
    for index, mid in enumerate(mids[::2]):
        store.meetings.set_series(mid, first if index < 2 else second)
        start = datetime.now(UTC) - timedelta(days=(2 - index) * 20)
        store.core.execute("UPDATE meetings SET started_at=? WHERE id=?", (start.isoformat(), mid))
        action = store.actions.list_for_meeting(mid)[0]
        summary = action["summary_id"]
        if not summary:
            raise ValueError("A sonda de radar precisa de três atas.")
        segment = store.core.q("SELECT id FROM segments WHERE meeting_id=? AND t_start_ms=?", (mid, 15000))[0][0]
        data: dict[str, Any] = {"decisions": [{"text": "Publicar", "segment_ids": [segment]}]}
        if index == 1:
            data["resolved_actions"] = [{"action_id": initial, "status": "feita", "reason": "Revisão entregue", "segment_ids": [segment]}]
        if index:
            _seed_audio(store, mid, 1)
        text = "- Publicar\n- Revisar\n- Agendar\n- Conferir"
        store.core.execute("UPDATE summaries SET data_json=?, text_llm=? WHERE id=?", (json.dumps(data), text, summary))
        store.core.execute("UPDATE action_items SET segment_id=?, text=?, status=?, due=? WHERE id=?",
                           (segment, "Revisar", ActionStatus.OPEN, "2020-01-10", action["id"]))
        store.actions.insert_many([ActionInsert(mid, summary, label, None, owner, None, 15000, segment, action["job_id"])
                                   for label, owner in (("Agendar", me), ("Conferir", None))])


def _seed_productivity(store: Store, mids: list[int]) -> None:
    """F6.28. Custos conhecidos e ausentes, dois modelos e uma reunião reprocessada."""
    for mid, model, cost in ((mids[0], "gemini-fake", 0.25), (mids[2], "gemini-fake", None), (mids[4], "outro", 0)):
        store.core.insert("INSERT INTO llm_calls(meeting_id,task,provider,model,cost_usd,status,created_at) VALUES(?,?,?,?,?,?,?)",
                          (mid, "minutes", "gemini", model, cost, "ok", datetime.now(UTC).isoformat()))
    mid = mids[4]
    job = store.jobs.enqueue(mid, JobKind.REPROCESS)
    store.jobs.finish(job, JobStatus.DONE)
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, '{"decisions":[]}', "Ata", "gemini", "outro", "1", job, None, "pt"))


def _seed_variants(store: Store, mids: list[int], me_id: int, *, series_change: bool, radar: bool, checks: bool, productivity: bool) -> None:
    if series_change:
        _seed_change(store, mids)
    if radar or productivity:
        _seed_radar(store, mids, me_id)
    if productivity:
        _seed_productivity(store, mids)
    if checks:
        _seed_checks(store, mids)


def seed_database(db_dir: Path, *, meetings: int = 200, audio_min: int = 60, total_segments: int = 90_000,
                  pending_jobs: int = 0, pause_queue: bool = False, recording_meetings: int = 0,
                  series_change: bool = False, radar: bool = False, checks: bool = False,
                  productivity: bool = False) -> dict[str, Any]:
    """Popula o banco em `db_dir` pelas APIs de `Store` (F6.3, Aceite; F6.4, C3; F6.5, critério 8)."""
    statuses = (MeetingStatus.PROCESSED, MeetingStatus.REVIEWED, MeetingStatus.PROCESSED, MeetingStatus.RECORDED,
                MeetingStatus.INTERRUPTED)
    pending_count = max(0, pending_jobs)
    with Store(db_dir) as store:
        me_id, others = _seed_people(store)
        base_segs = max(1, total_segments // max(1, meetings))
        extra_segs = max(0, total_segments - base_segs * max(1, meetings))
        seeded_segs = 0
        audio_meeting_id: int | None = None
        mids = []
        for idx in range(meetings):
            p1 = others[idx % len(others)]
            p2 = others[(idx + 7) % len(others)]
            title = f"{_TOPICS[idx % len(_TOPICS)]} #{idx + 1}"
            expected_json = json.dumps([me_id, p1, p2])
            mid = store.create_meeting(title, "ms-teams.exe", None, f"Pessoa {idx % 40 + 1}",
                                       expected_people_json=expected_json, language="pt-BR", goal="Alinhar entregas")
            dur_ms = audio_min * 60_000 if idx == 0 else 1_800_000
            if idx == 0:
                audio_meeting_id = mid
                _seed_audio(store, mid, audio_min)
            st = MeetingStatus.PROCESSED if idx == 0 else statuses[idx % len(statuses)]
            store.finish_meeting(mid, dur_ms, st)
            jid = store.jobs.enqueue(mid)
            if idx < meetings - pending_count:
                store.jobs.finish(jid, JobStatus.DONE)
            cids = _seed_clusters(store, mid, jid, p1, p2, pending_voice=idx % 10 == 1)
            n_segs = base_segs + (extra_segs if idx == 0 else 0)
            seeded_segs += store.segments.insert_segments(
                _build_segments(mid, jid, n_segs, me_id, p1, p2, cids, pending_voice=idx % 10 == 1),
            )
            _seed_artifacts(store, mid, jid, p1, idx)
            mids.append(mid)
        _seed_variants(store, mids, me_id, series_change=series_change, radar=radar, checks=checks, productivity=productivity)
        recording_ids = _seed_recording_meetings(store, recording_meetings)
        if pause_queue:
            store.set_setting("pipeline.paused_manual", "1")
    return {"db": str(db_dir), "people": 1 + len(others), "meetings": meetings, "segments": seeded_segs,
            "audio_meeting_id": audio_meeting_id, "audio_min": audio_min,
            "pending_jobs": min(pending_count, meetings), "queue_paused": pause_queue,
            "recording_ids": recording_ids}


def _seed_coverage(store: Store) -> None:
    """F6.26. Uma conversa anterior à medida e três retratos históricos, incluindo um SQL repetível."""
    from listener.model import ChatRole

    thread = store.chat.create_thread("Cobertura da base")
    store.chat.add(None, ChatRole.ASSISTANT, "Resposta antiga.", thread_id=thread)
    sql = {"tipo": "consulta", "sql": "SELECT COUNT(*) AS total FROM reunioes", "status": "ok", "linhas": 1}
    for mode in ("sql", "hibrida", "palavras"):
        use_sql = mode != "palavras"
        items = [sql] if use_sql else []
        if mode != "sql":
            items.append({"tipo": "busca", "status": "ok", "hibrida": mode == "hibrida"})
        steps = {
            "filtros": {"texto": "exceto reuniões 4", "reunioes": [1, 2, 3, 4], "excluidas": [4]},
            "rodadas": [{"itens": items}],
            "cobertura": {"modo": mode, "sql": use_sql, "busca_lexical": mode == "palavras", "modelo_vetores": "modelo-simulado",
                          "escopo": 3, "transcritas": 2, "indexadas": 2, "com_vetores": 1, "vetores_parciais": 0,
                          "em_fila": 1, "citadas": 1, "parcial": True},
        }
        store.chat.add(None, ChatRole.ASSISTANT, "Resposta simulada.", thread_id=thread, trace=steps,
                       citations=[{"meeting_id": 1, "alias": "R1", "t_ms": None}])


def _seed_checks(store: Store, mids: list[int]) -> None:
    """F6.27. Uma origem, dez atas com alertas e as cinco categorias na segunda reunião."""
    from listener.store import series_changes

    series = store.series.create("Revisão")
    for day, mid in enumerate(mids, 1):
        store.core.execute("UPDATE meetings SET started_at=? WHERE id=?", (f"2026-02-{day:02}T08:00:00Z", mid))
        if day <= 2:
            store.meetings.set_series(mid, series)
        job = store.segments.current_job_id(mid)
        first, _, third = store.segments.list_segments_light(mid, job)[:3]
        decision = "Publicar" if day == 1 else "Adiar"
        data = {"decisions": [{"text": decision, "segment_ids": [first["id"]]}],
                "open_points": [{"text": "Conferir", "segment_ids": [third["id"]]}],
                "next_steps": [{"text": "Telefonar", "segment_ids": []}]}
        text = f"- {decision} [00:00]\n- Conferir [00:10]\n- Telefonar _(sem evidência)_\n- Agendar"
        sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, json.dumps(data), text, "fake", "x", "1", job, None, "pt"))
        store.actions.insert_many([ActionInsert(mid, sid, "Agendar", "Equipe", None, None, 0, first["id"], job)])
        if day == 2:
            _seed_audio(store, mid, 1)
            sent = series_changes.candidates(store, mid)
            proposal = {"candidate_id": 1, "current_index": 0, "kind": "decision", "segment_id": first["id"]}
            series_changes.record(store, mid, sent, [proposal], {})


def _seed_preview(store: Store) -> None:
    """F6.29. Oito cartões sintéticos para a prévia, sem persistir capítulos antes do teste."""
    from listener.model import EventType
    from listener.screen_rec.segment import SegmentEncoder

    store.providers.update_provider("gemini", api_key="fake-preview", fast_model="gemini-2.5-flash", strong_model="gemini-2.5-pro")
    store.providers.set_active("gemini", llm=True)
    store.providers.set_price("gemini", "gemini-2.5-pro", 1, 2)
    for mid, job in store.core.q("SELECT meeting_id,id FROM processing_jobs WHERE kind=?", (JobKind.MEETING,)):
        store.add_event(mid, None, EventType.LLM_CHAINED, {"parent_job_id": job})
    encoder = SegmentEncoder(320, 180, max_side=320, fps=1)
    for i in range(8):
        frame = np.full((180, 320, 4), 30 * i, dtype=np.uint8)
        frame[:, :, 3] = 255
        encoder.add(frame, i * 6000)
    clip = encoder.close(t_end_ms=43000)
    if clip is None:
        raise ValueError("Sem vídeo para a prévia.")
    store.screen.ensure_file(2)
    store.screen.insert_chunk(2, idx=0, t_start_ms=0, t_end_ms=43000, frames=8, width=320, height=180, codec="libx264", data=clip.data)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gera banco fictício para sondas da F6.3")
    ap.add_argument("--db", required=True, help="Pasta do banco SQLite")
    ap.add_argument("--meetings", type=int, default=200, help="Número de reuniões (padrão: 200)")
    ap.add_argument("--audio-min", type=int, default=60, help="Duração em min da reunião com áudio (padrão: 60)")
    ap.add_argument("--pending-jobs", type=int, default=0, help="Número de jobs deixados pendentes (padrão: 0)")
    ap.add_argument("--pause-queue", action="store_true", help="Grava pipeline.paused_manual=1 para sondas sem worker")
    ap.add_argument("--recording-meetings", type=int, default=0, help="Número de reuniões deixadas em gravando (padrão: 0)")
    ap.add_argument("--add-recording-only", action="store_true", help="Apenas acrescenta reuniões gravando num banco existente")
    ap.add_argument("--series-change", action="store_true", help="Incluir um par de prazos para revisão (F6.24)")
    ap.add_argument("--radar", action="store_true", help="Preparar o radar de compromissos (F6.25)")
    ap.add_argument("--coverage", action="store_true", help="Preparar respostas históricas da busca (F6.26)")
    ap.add_argument("--checks", action="store_true", help="Preparar alertas da ata (F6.27)")
    ap.add_argument("--productivity", action="store_true", help="Preparar o painel de produtividade (F6.28)")
    ap.add_argument("--visual-preview", action="store_true", help="Preparar os quadros de prévia (F6.29)")
    args = ap.parse_args(argv)
    if args.visual_preview and (Path(args.db) / "listener.db").exists():
        ap.error("A prévia exige um banco sintético novo.")
    if args.visual_preview and args.meetings != 2:
        ap.error("A prévia usa duas reuniões.")
    if args.checks and args.meetings != 11:
        ap.error("A revisão de atas usa onze reuniões.")
    if (args.radar or args.productivity) and (args.meetings != 5 or args.series_change):
        ap.error("A sonda de radar usa cinco reuniões e não combina com --series-change")
    if args.series_change and args.meetings < 3:
        ap.error("A revisão exige pelo menos três reuniões")
    if args.add_recording_only:
        with Store(Path(args.db)) as store:
            rec_ids = _seed_recording_meetings(store, max(1, args.recording_meetings))
        print(json.dumps({"recording_ids": rec_ids}, ensure_ascii=False))
        return 0
    summary = seed_database(
        Path(args.db),
        meetings=args.meetings, total_segments=132 if args.checks or args.visual_preview else 90_000,
        audio_min=args.audio_min,
        pending_jobs=args.pending_jobs,
        pause_queue=args.pause_queue,
        recording_meetings=args.recording_meetings,
        series_change=args.series_change, radar=args.radar, checks=args.checks, productivity=args.productivity,
    )
    if args.visual_preview:
        with Store(Path(args.db)) as store:
            _seed_preview(store)
    if args.coverage:
        with Store(Path(args.db)) as store:
            _seed_coverage(store)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
