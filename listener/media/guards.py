"""Guardas de exportação e seleção de falas/cores para áudio e vídeo (F5.19 / F5.26, 100 % sem Qt)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..pipeline import review, voices
from ..pipeline.reprocess import active_jobs
from .audio_source import audio_path_missing
from .cues import Speech

if TYPE_CHECKING:
    from ..store import Store

SPEAKER_PALETTE_SIZE = 8


def _root(cluster_id: int, merged: dict[int, int | None]) -> int:
    seen = {cluster_id}
    while (nxt := merged.get(cluster_id)) is not None and nxt in merged and nxt not in seen:
        cluster_id = nxt
        seen.add(nxt)
    return cluster_id


def blocking_voices(store: Store, meeting_id: int) -> int:
    """Quantas vozes pendentes do processamento vigente falam na leitura; 0 libera o vídeo."""
    items = review.review_items(store, meeting_id)
    waiting = {i.cluster_id for i in review.pending(items)}
    if not waiting:
        return 0
    merged = {i.cluster_id: i.merged_into for i in items}
    speaking: set[int] = set()
    for s in store.segments.list_segments_light(meeting_id, store.segments.current_job_id(meeting_id)):
        cid = s.get("cluster_id")
        if cid is not None and str(s.get("text") or s.get("text_llm") or "").strip():
            root = _root(int(cid), merged)
            if root in waiting:
                speaking.add(root)
    return len(speaking)


def blocked_text(n: int) -> str:
    if n == 1:
        return "1 voz sem nome fala no vídeo. Decida quem é ela para salvar."
    return f"{n} vozes sem nome falam no vídeo. Decida quem é cada uma para salvar."


def reprocessing(store: Store, meeting_id: int) -> bool:
    return bool(active_jobs(store, meeting_id))


def missing_audio(store: Store, meeting_id: int) -> str | None:
    m = store.get_meeting(meeting_id)
    missing = audio_path_missing(store, m) if m is not None else None
    return None if missing is None else f"Sem o arquivo de áudio desta reunião na pasta do banco ({missing})."


def speeches_for(store: Store, meeting_id: int, prefer_llm: bool) -> list[Speech]:
    """Falas na ordem da transcrição com nome curto/apelido e índice de cor estável (dono `me` no 0)."""
    rows = review.transcript_rows(store, meeting_id, prefer_llm)
    people = {int(p["id"]): dict(p) for p in store.people.list_people()}
    roles_at_time: dict[int, str] = {}
    pids: list[int] = []
    for row in rows:
        if row.person_id is not None:
            pids.append(row.person_id)
            if row.role and row.person_id not in roles_at_time:
                roles_at_time[row.person_id] = row.role
    short_names = voices.meeting_display_names(people, dict.fromkeys(pids), roles_at_time=roles_at_time)
    me = store.get_me()
    me_id = int(me["id"]) if me else None
    colors: dict[tuple[str, int | None], int] = {}
    if me_id is not None:
        colors[("me", me_id)] = 0
    next_idx = 1 if me_id is not None else 0
    out: list[Speech] = []
    for row in rows:
        text = " ".join((row.text_llm if prefer_llm and row.text_llm else row.text).split())
        if not text:
            continue
        key = ("me", me_id) if (me_id is not None and row.person_id == me_id) else (row.name, row.person_id)
        if key not in colors:
            colors[key] = next_idx % SPEAKER_PALETTE_SIZE
            next_idx += 1
        display_name = short_names.get(row.person_id, row.name) if row.person_id is not None else row.name
        role = "" if voices.role_in_display_name(display_name, row.role) else row.role
        out.append(Speech(row.t_start_ms, row.t_end_ms, display_name, role, text, colors[key]))
    return out


__all__ = ["blocked_text", "blocking_voices", "missing_audio", "reprocessing", "speeches_for"]
