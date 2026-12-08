"""Operações de perfis de voz da F6 (D-120): mesclar pessoas, separar perfil com sugestão de subgrupos e apagar pessoa
escolhendo entre manter o nome nas reuniões antigas (limpa só o perfil de voz, CP3, sem migração de esquema) ou apagar tudo
(esquecimento LGPD). Toda operação invalida o cache de referências (`pipeline/profiles.py`) e nunca grava dados pessoais no
log (D-053)."""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from ..log import get_logger
from ..store import Store
from ..store.profiles import group_samples
from .profiles import invalidate_profile_cache, voice_settings

log = get_logger("pipeline.profile_ops")


def _replace_expected_person(store: Store, meeting_id: int, drop_id: int, keep_id: int) -> None:
    """Troca `drop_id` por `keep_id` em `meetings.expected_people_json`, sem duplicar."""
    rows = store._q("SELECT expected_people_json FROM meetings WHERE id = ?", (meeting_id,))
    if not rows or not rows[0]["expected_people_json"]:
        return
    try:
        ids = [int(x) for x in json.loads(str(rows[0]["expected_people_json"]))]
    except (ValueError, TypeError):
        return
    if drop_id not in ids:
        return
    merged = list(dict.fromkeys(keep_id if x == drop_id else x for x in ids))
    store._x("UPDATE meetings SET expected_people_json = ? WHERE id = ?", (json.dumps(merged), meeting_id))


def _transfer_profiles(store: Store, keep_id: int, drop_id: int) -> set[int]:
    """Transfere todos os `voice_embeddings` de `drop_id` para os perfis de mesmo modelo em `keep_id`."""
    touched: set[int] = set()
    for dp in store.profiles.list_person_profiles(drop_id):
        kp_id = store.profiles.ensure_profile(keep_id, str(dp["model"]), int(dp["dim"]))
        store._x("UPDATE voice_embeddings SET profile_id = ? WHERE profile_id = ?", (kp_id, int(dp["id"])))
        touched.add(kp_id)
    return touched


def merge_people(store: Store, keep_id: int, drop_id: int, author: str = "usuario") -> list[int]:
    """Mescla `drop_id` em `keep_id` numa transação atômica: transfere amostras de voz por modelo, atualiza falas, clusters,
    legendas, ações e participantes esperados, refaz `refresh()` dos perfis, preserva `people.max_id`, grava revisão, remove
    `drop_id` e invalida o cache. Devolve os `meeting_id`s afetados."""
    keep_id, drop_id = int(keep_id), int(drop_id)
    if keep_id == drop_id:
        raise ValueError("escolha duas pessoas diferentes para mesclar")
    ref_cos, max_refs = voice_settings(store)
    with store.transaction():
        keep, drop = store.people.get_person(keep_id), store.people.get_person(drop_id)
        if keep is None or drop is None:
            raise ValueError("pessoa não encontrada para mesclar")
        if drop.get("is_me"):
            raise ValueError("você não pode ser removido na mescla: mantenha o seu perfil")
        affected = store.people.meetings_of(drop_id)
        touched = _transfer_profiles(store, keep_id, drop_id)
        store._x("UPDATE segments SET person_id = ? WHERE person_id = ?", (keep_id, drop_id))
        store._x("UPDATE clusters SET person_id = ? WHERE person_id = ?", (keep_id, drop_id))
        store._x("UPDATE clusters SET llm_person_id = ?, llm_name = ? WHERE llm_person_id = ?",
                 (keep_id, str(keep["name"]), drop_id))
        store._x("UPDATE captions SET person_id = ? WHERE person_id = ?", (keep_id, drop_id))
        store._x("UPDATE action_items SET owner_person_id = ? WHERE owner_person_id = ?", (keep_id, drop_id))
        for mid in affected:
            _replace_expected_person(store, mid, drop_id, keep_id)
        for pid in touched:
            store.profiles.refresh(pid, ref_cos, max_refs)
        keep_nick = str(keep.get("nickname") or "").strip()
        drop_nick = str(drop.get("nickname") or "").strip()
        if store.core.main_version >= 16 and not keep_nick and drop_nick:
            store._x("UPDATE people SET nickname = ? WHERE id = ?", (drop_nick, keep_id))
        store.people.remember_max_id()
        store.add_revision("person", keep_id, "merge", drop_id, keep_id, author)
        store._x("DELETE FROM voice_profiles WHERE person_id = ?", (drop_id,))
        store._x("DELETE FROM people WHERE id = ?", (drop_id,))
    invalidate_profile_cache(store, (keep_id, drop_id))
    log.info("pessoa %s mesclada em %s (%d perfil(is), %d reunião(ões))", drop_id, keep_id, len(touched), len(affected))
    return affected


def _load_owned_samples(store: Store, person_id: int, ids: list[int]) -> list[dict[str, Any]]:
    marks = ",".join("?" * len(ids))
    rows = store._q(
        f"SELECT e.id, e.profile_id, e.cluster_id, p.model, p.dim FROM voice_embeddings e "  # noqa: S608
        f"JOIN voice_profiles p ON p.id = e.profile_id WHERE p.person_id = ? AND e.id IN ({marks})",
        (person_id, *ids),
    )
    if len(rows) != len(ids):
        raise ValueError("uma ou mais amostras não pertencem a esta pessoa")
    return [dict(r) for r in rows]


def _resolve_split_dest(store: Store, person_id: int, new_name: str, target_person_id: int | None,
                        email: str, role: str, company: str, nickname: str = "") -> tuple[int, str | None]:
    if target_person_id is not None:
        dest_id = int(target_person_id)
        if dest_id == person_id:
            raise ValueError("escolha outra pessoa como destino da separação")
        dest = store.people.get_person(dest_id)
        if dest is None:
            raise ValueError(f"pessoa {dest_id} não existe")
        return dest_id, str(dest.get("role") or "") or None
    clean = new_name.strip()
    if not clean:
        raise ValueError("informe o nome da nova pessoa")
    dest_id = store.people.create_person(clean, email=email.strip(), role=role.strip(), company=company.strip(),
                                         nickname=nickname.strip())
    return dest_id, role.strip() or None


def split_profile(store: Store, person_id: int, sample_ids: list[int], new_name: str, *, target_person_id: int | None = None,
                  email: str = "", role: str = "", company: str = "", nickname: str = "",
                  author: str = "usuario") -> tuple[int, list[int]]:
    """Separa amostras selecionadas (`voice_embeddings.id`) de `person_id` para uma nova pessoa ou `target_person_id`,
    atualiza clusters e segmentos ligados aos `cluster_id`s movidos, refaz `refresh()` em ambos os perfis e invalida o cache.
    Devolve `(dest_person_id, affected_meeting_ids)`."""
    ids = sorted({int(s) for s in sample_ids})
    if not ids:
        raise ValueError("selecione ao menos uma amostra para separar")
    person_id = int(person_id)
    ref_cos, max_refs = voice_settings(store)
    affected: set[int] = set()
    touched: set[int] = set()
    with store.transaction():
        if store.people.get_person(person_id) is None:
            raise ValueError(f"pessoa {person_id} não existe")
        rows = _load_owned_samples(store, person_id, ids)
        dest_id, dest_role = _resolve_split_dest(store, person_id, new_name, target_person_id, email, role, company, nickname)
        by_src: dict[tuple[int, str, int], list[int]] = defaultdict(list)
        for r in rows:
            by_src[(int(r["profile_id"]), str(r["model"]), int(r["dim"]))].append(int(r["id"]))
        for (src_pid, model, dim), eids in by_src.items():
            dst_pid = store.profiles.ensure_profile(dest_id, model, dim)
            marks = ",".join("?" * len(eids))
            store._x(f"UPDATE voice_embeddings SET profile_id = ? WHERE id IN ({marks})", (dst_pid, *eids))  # noqa: S608
            touched.update((src_pid, dst_pid))
        for cid in sorted({int(r["cluster_id"]) for r in rows if r.get("cluster_id") is not None}):
            c = store.segments.get_cluster(cid)
            if c is not None and c.get("person_id") == person_id:
                mid = int(c["meeting_id"])
                store.segments.update_cluster(cid, person_id=dest_id)
                store.segments.set_segments_person(mid, cid, dest_id, dest_role)
                affected.add(mid)
        for pid in touched:
            store.profiles.refresh(pid, ref_cos, max_refs)
        store.add_revision("person", person_id, "split", f"samples:{len(ids)}", dest_id, author)
    invalidate_profile_cache(store, (person_id, dest_id))
    out = sorted(affected)
    log.info("perfil da pessoa %s separado -> pessoa %s (%d amostra(s), %d reunião(ões))", person_id, dest_id, len(ids), len(out))
    return dest_id, out


def suggest_split_groups(store: Store, person_id: int, *, ref_cos: float | None = None) -> list[list[int]]:
    """Agrupa amostras ativas da pessoa via `group_samples` para sugerir subgrupos quando um perfil juntou duas vozes."""
    rc = float(ref_cos) if ref_cos is not None else voice_settings(store)[0]
    groups: list[list[int]] = []
    for p in store.profiles.list_person_profiles(int(person_id)):
        found = store.profiles.active_samples(str(p["model"]), profile_id=int(p["id"]))
        if not found or not len(found[0].vectors):
            continue
        ps = found[0]
        labels = group_samples(ps.vectors, rc, max_refs=None)
        buckets: dict[int, list[int]] = defaultdict(list)
        for eid, lab in zip(ps.ids, labels.tolist(), strict=True):
            buckets[int(lab)].append(int(eid))
        groups.extend(buckets[lab] for lab in sorted(buckets))
    return groups


def delete_person(store: Store, person_id: int, *, keep_names: bool) -> list[int]:
    """Apaga a pessoa com escolha (CP3, D-120): `keep_names=True` remove só o perfil de voz (mantém nome nas reuniões
    antigas); `keep_names=False` faz esquecimento LGPD (`PeopleRepo.forget`). Sempre invalida o cache."""
    person_id = int(person_id)
    if store.people.get_person(person_id) is None:
        return []
    if keep_names:
        n = store.profiles.clear_person(person_id)
        invalidate_profile_cache(store, (person_id,))
        log.info("pessoa %s: voz removida mantendo nomes (%d amostra(s))", person_id, n)
        return []
    meetings = store.people.forget(person_id)
    store.people.scrub_orphans()
    invalidate_profile_cache(store, (person_id,))
    log.info("pessoa %s apagada por completo (%d reunião(ões) afetada(s))", person_id, len(meetings))
    return meetings


__all__ = ["delete_person", "merge_people", "split_profile", "suggest_split_groups"]
