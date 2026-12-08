"""U-035 (F5.4 L4), F5.5 e F6.14: nomes de falantes na reunião — a voz sem pessoa como "Voz 1", "Voz 2"… por reunião,
na ordem da primeira fala, e o motor único de nomes curtos consistentes (`short_display_names`, `meeting_display_names`,
`role_in_display_name`) com apelidos, limpeza de tags, partículas PT/estrangeiras e desempate automático.

O rótulo gravado (`segments.cluster`, `speaker_clusters.cluster`), os eventos, o log e a identidade por contexto
(`Context.identify_lines`, A-14) seguem com o rótulo interno. Sem Qt (A-12).

A numeração é por voz: os clusters do job vigente, menos o canal L do usuário (como a revisão); a mescla da revisão ("é a
mesma que…") leva o número do alvo; a ordem é a da primeira fala de cada voz (a do grupo, na mescla) e a voz ainda sem
fala (o Whisper roda) vem depois, pelo id. Confirmar uma voz não renumera as outras: o número segue a voz, nomeada ou não
(a revisão mostra o número de todas; a transcrição, só das que seguem sem pessoa). Sem job vigente, nenhuma (A-05)."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..store.segments import resolve_person
from .runner import USER_CLUSTER

if TYPE_CHECKING:
    from ..store import Store
    from ..store.segments import ClusterRow

VOICE_PREFIX = "Voz "            # a voz sem pessoa: "Voz 2" pela numeração, "Voz <rótulo>" fora dela
UNKNOWN = "Desconhecido"         # a fala sem cluster nem rótulo
_NAME_PARTICLES = frozenset({
    "da", "de", "do", "das", "dos", "e", "del", "di", "van", "von", "la", "le", "du", "den", "der", "della", "y",
})
_PAREN_RE = re.compile(r"\(([^()]+)\)")
_SEP_RE = re.compile(r"(?:\s+[-\u2013—]\s+|\s*[|/]\s*)")


@dataclass(frozen=True, slots=True)
class SpeakerMeta:
    """Metadados de uma pessoa para o motor único de exibição curta (F6.14)."""
    name: str
    nickname: str = ""
    role: str = ""
    company: str = ""


@dataclass(slots=True)
class _NameState:
    units: list[str]
    take: int
    nick_surnames: list[str]
    role: str
    company: str
    tags: list[str]
    quals: list[str]
    fallback: str

    def base(self) -> str:
        return " ".join(self.units[:self.take]) if self.units else self.fallback

    def label(self) -> str:
        b = self.base()
        return f"{b} ({' · '.join(self.quals)})" if self.quals else b

    def meta_value(self, kind: str) -> list[str]:
        existing = {_norm_name(q) for q in self.quals}
        if kind == "tag":
            return [t for t in self.tags if _norm_name(t) not in existing]
        val = self.role if kind == "role" else self.company
        return [val] if val and _norm_name(val) not in existing else []


def _norm_name(text: str) -> str:
    """Chave de comparação sem acentos nem caixa para detectar homônimos na mesma reunião."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(plain.casefold().split())


def _has_alnum(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


def _clean_tokens(text: str) -> list[str]:
    return [tok for tok in text.split() if _has_alnum(tok)]


def _group_units(tokens: list[str]) -> list[str]:
    """Agrupa partículas ligando-as ao termo seguinte (inclusive na posição 0: 'Van Gogh', 'De la Cruz')."""
    units: list[str] = []
    pending: list[str] = []
    for tok in tokens:
        if tok.casefold() in _NAME_PARTICLES:
            pending.append(tok)
            continue
        units.append(" ".join([*pending, tok]))
        pending.clear()
    if pending:
        tail = " ".join(pending)
        if units:
            units[-1] = f"{units[-1]} {tail}"
        else:
            units.append(tail)
    return units


def _parse_name(full_name: str) -> tuple[list[str], list[str]]:
    """Separa o nome-base das tags (`(...)` e separadores `-`/meia-risca/`—`/`|`/`/`), preservando hífen colado ('Jean-Luc')."""
    raw = full_name.strip()
    if not raw:
        return [], []
    paren_tags = [m.strip() for m in _PAREN_RE.findall(raw) if _has_alnum(m)]
    rest = _PAREN_RE.sub(" ", raw).strip()
    parts = [p.strip() for p in _SEP_RE.split(rest) if p.strip()]
    base_tokens = _clean_tokens(parts[0]) if parts else []
    sep_tags = [p for p in parts[1:] if _has_alnum(p)]
    seen: set[str] = set()
    tags: list[str] = []
    for tag in (*paren_tags, *sep_tags):
        key = _norm_name(tag)
        if key and key not in seen:
            seen.add(key)
            tags.append(tag)
    if not base_tokens and tags:
        base_tokens = _clean_tokens(tags[0])
        tags = tags[1:]
    if not base_tokens:
        return [raw], []
    return _group_units(base_tokens), tags


def _unit_in_label(unit: str, label: str) -> bool:
    """True se a unidade aparece contígua no rótulo ou se todas as suas palavras significativas já constam nele."""
    u_words = _norm_name(unit).split()
    l_words = _norm_name(label).split()
    if not u_words or not l_words:
        return False
    n = len(u_words)
    if n <= len(l_words) and any(l_words[i : i + n] == u_words for i in range(len(l_words) - n + 1)):
        return True
    sig = [w for w in u_words if w not in _NAME_PARTICLES]
    return bool(sig) and set(sig).issubset(l_words)


def _build_state(raw: str | SpeakerMeta) -> _NameState:
    meta = SpeakerMeta(name=raw) if isinstance(raw, str) else raw
    name_units, tags = _parse_name(meta.name)
    nick = meta.nickname.strip()
    units = [nick] if nick else name_units
    nick_surnames = name_units[1:] if nick else []
    return _NameState(
        units=units,
        take=1,
        nick_surnames=nick_surnames,
        role=meta.role.strip(),
        company=meta.company.strip(),
        tags=tags,
        quals=[],
        fallback=nick or meta.name.strip(),
    )


def _group_by_label(states: dict[int, _NameState]) -> dict[str, list[int]]:
    groups: dict[str, list[int]] = {}
    for pid, st in states.items():
        groups.setdefault(_norm_name(st.label()), []).append(pid)
    return groups


def _expand_units(states: dict[int, _NameState]) -> bool:
    """Avança unidades de nome dos grupos empatados até ninguém mais poder crescer."""
    any_grew = False
    while True:
        grew = False
        for pids in _group_by_label(states).values():
            if len(pids) <= 1:
                continue
            for pid in pids:
                if states[pid].take < len(states[pid].units):
                    states[pid].take += 1
                    grew = True
                    any_grew = True
        if not grew:
            return any_grew


def _candidate_label(st: _NameState, vals: list[str]) -> str:
    if not vals:
        return st.label()
    quals = [*st.quals, *vals]
    return f"{st.base()} ({' · '.join(quals)})"


def _disambiguate_by_meta(states: dict[int, _NameState]) -> bool:
    """Tenta `role -> company -> tag` em cada grupo empatado, só aplicando quando produz > 1 rótulo distinto."""
    changed = False
    for kind in ("role", "company", "tag"):
        for pids in _group_by_label(states).values():
            if len(pids) <= 1:
                continue
            vals = {pid: states[pid].meta_value(kind) for pid in pids}
            cands = {_norm_name(_candidate_label(states[pid], vals[pid])) for pid in pids}
            if len(cands) <= 1:
                continue
            for pid in pids:
                if vals[pid]:
                    states[pid].quals.extend(vals[pid])
            changed = True
    return changed


def _unlock_nick_surnames(states: dict[int, _NameState]) -> bool:
    """Para apelidos empatados sem metadado distintivo, agrega a próxima unidade de sobrenome de `name` ainda ausente."""
    changed = False
    for pids in _group_by_label(states).values():
        if len(pids) <= 1:
            continue
        for pid in pids:
            st = states[pid]
            while st.nick_surnames:
                unit = st.nick_surnames.pop(0)
                if not _unit_in_label(unit, st.base()):
                    st.units.append(unit)
                    st.take = len(st.units)
                    changed = True
                    break
    return changed


def short_display_names(people: Mapping[int, str | SpeakerMeta]) -> dict[int, str]:
    """Nome curto por pessoa na reunião (apelido ou primeiro nome), com desempate consistente e sem loop (F6.14)."""
    states = {pid: _build_state(raw) for pid, raw in people.items()}
    while True:
        _expand_units(states)
        if _disambiguate_by_meta(states):
            continue
        if _unlock_nick_surnames(states):
            continue
        break
    return {pid: st.label() for pid, st in states.items()}


def meeting_display_names(
    people: Mapping[int, Mapping[str, Any]],
    person_ids: Iterable[int],
    *,
    roles_at_time: Mapping[int, str] | None = None,
) -> dict[int, str]:
    """Constrói `SpeakerMeta` a partir do mapa de pessoas e devolve nomes curtos desambiguados para os `person_ids`."""
    meta: dict[int, SpeakerMeta] = {}
    for raw_pid in person_ids:
        pid = int(raw_pid)
        if pid in meta:
            continue
        person = people.get(pid)
        if person is None:
            continue
        role_override = roles_at_time.get(pid, "") if roles_at_time is not None else ""
        role = role_override.strip() if role_override and role_override.strip() else str(person.get("role") or "")
        meta[pid] = SpeakerMeta(
            name=str(person.get("name") or ""),
            nickname=str(person.get("nickname") or ""),
            role=role,
            company=str(person.get("company") or ""),
        )
    return short_display_names(meta)


def role_in_display_name(display_name: str, role: str) -> bool:
    """True se o cargo normalizado já aparece no sufixo entre parênteses do nome curto (evita duplicar `· Cargo`)."""
    norm_role = _norm_name(role)
    if not norm_role:
        return False
    text = display_name.strip()
    if not text.endswith(")"):
        return False
    open_idx = text.rfind("(")
    if open_idx <= 0:
        return False
    inner = text[open_idx + 1 : -1]
    parts = [p.strip() for p in inner.split("·")]
    return norm_role == _norm_name(inner) or any(_norm_name(p) == norm_role for p in parts)


def voice_title(number: int) -> str:
    return f"{VOICE_PREFIX}{number}"


def voice_label(label: object) -> str:
    """O nome interno da voz sem pessoa, "Voz <rótulo>" (o da revisão e da assinatura v1, A-13); sem rótulo, "Desconhecido"."""
    return f"{VOICE_PREFIX}{label}" if label else UNKNOWN


@dataclass(frozen=True, slots=True)
class VoiceNames:
    """Os números das vozes de uma reunião, por cluster: casar sempre pelo cluster, nunca pelo rótulo (A-12, A-15)."""
    by_cluster: Mapping[int, int] = field(default_factory=dict)

    def title(self, cluster_id: int | None, fallback: str) -> str:
        """"Voz 2" da voz `cluster_id`; sem número (o L do usuário, cluster de outro job), o `fallback`."""
        number = self.by_cluster.get(int(cluster_id)) if cluster_id is not None else None
        return voice_title(number) if number is not None else fallback


NO_NAMES = VoiceNames()


def speaker_of(s: Mapping[str, Any], clusters: dict[int, ClusterRow], people: Mapping[int, Mapping[str, Any]],
               names: VoiceNames = NO_NAMES) -> tuple[Mapping[str, Any] | None, str]:
    """(pessoa, nome) de uma fala (A-02, A-15): a pessoa do segmento, senão a do cluster (na mescla, a do alvo, se decidida);
    sem pessoa, "Voz N" pelo número da voz em `names` (a mesclada leva o do alvo); fora da numeração (o L do usuário sem
    pessoa, cluster de outro job, fala sem cluster), "Voz <rótulo>"; sem rótulo, "Desconhecido". Pura: sem banco."""
    pid = s.get("person_id")
    cid = s.get("cluster_id")
    if pid is None and cid is not None and int(cid) in clusters:
        pid = resolve_person(clusters[int(cid)], clusters)
    person = people.get(int(pid)) if pid is not None else None
    if person is not None:
        return person, str(person["name"])
    return None, names.title(cid, voice_label(s.get("cluster")))


def _root(cluster_id: int, by_id: Mapping[int, Mapping[str, Any]]) -> int:
    """O cluster do fim da cadeia de mesclas (`merged_into`), com guarda contra ciclo; fora da reunião, para no último."""
    seen = {cluster_id}
    current = cluster_id
    while True:
        nxt = by_id[current].get("merged_into")
        if nxt is None or int(nxt) not in by_id or int(nxt) in seen:
            return current
        current = int(nxt)
        seen.add(current)


def first_speech(rows: Iterable[Mapping[str, Any]], key: str = "t_start_ms") -> dict[int, int]:
    """A primeira fala (ms) de cada cluster: das falas já lidas (`t_start_ms`) ou de `segments.speakers()` (`first`)."""
    first: dict[int, int] = {}
    for r in rows:
        cid = r.get("cluster_id")
        if cid is not None:
            t = int(r[key])
            first[int(cid)] = min(first.get(int(cid), t), t)
    return first


def number_voices(clusters: Iterable[Mapping[str, Any]], first_ms: Mapping[int, int]) -> VoiceNames:
    """Os números a partir dos clusters (id, canal, rótulo, mescla) e da primeira fala de cada um (ms; sem fala, ausente)."""
    by_id = {int(c["id"]): c for c in clusters if not (str(c["channel"]) == "L" and str(c["cluster"]) == USER_CLUSTER)}
    roots = {cid: _root(cid, by_id) for cid in by_id}
    start: dict[int, tuple[bool, int, int]] = {}                     # o grupo: (sem fala, primeira fala, menor id)
    for cid, root in roots.items():
        key = (cid not in first_ms, first_ms.get(cid, 0), cid)
        start[root] = min(start.get(root, key), key)
    order = sorted(start, key=start.__getitem__)
    number = {root: i + 1 for i, root in enumerate(order)}
    return VoiceNames({cid: number[root] for cid, root in roots.items()})


def numbering(clusters: Iterable[Mapping[str, Any]], job_id: int | None, rows: Iterable[Mapping[str, Any]],
              key: str = "t_start_ms") -> VoiceNames:
    """Os números das vozes do job `job_id` pelos clusters dele e pelas falas já lidas (A-17: nenhuma consulta a mais); sem
    job vigente, nenhum (A-05: a leitura lê então os clusters de todos os jobs, e o número de um não vale para o outro)."""
    return number_voices(clusters, first_speech(rows, key)) if job_id is not None else NO_NAMES


def voice_names(store: Store, meeting_id: int) -> VoiceNames:
    """Os números das vozes do job vigente da reunião (duas leituras curtas, sem ler as falas): a revisão."""
    job_id = store.segments.current_job_id(meeting_id)
    if job_id is None:
        return NO_NAMES
    first = first_speech(store.segments.speakers(meeting_id, job_id), "first")
    return number_voices(store.segments.list_clusters(meeting_id, job_id), first)


__all__ = ["NO_NAMES", "UNKNOWN", "VOICE_PREFIX", "SpeakerMeta", "VoiceNames", "first_speech", "meeting_display_names",
           "number_voices", "numbering", "role_in_display_name", "short_display_names", "speaker_of", "voice_label",
           "voice_names", "voice_title"]
