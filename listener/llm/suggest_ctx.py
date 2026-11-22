"""F5.20 (C8), dividido da `llm/suggest_task.py` no L0 da F5.21 (A-27: o módulo passava de 400 linhas), sem mudar nada: os
tipos da sugestão ao vivo (o desfecho, a opção, o resultado, a janela), os textos e os limites, e a montagem do pedido.

- A janela (`window`): na primeira sugestão e a cada 20 min de reunião, os últimos 15 min de legendas (reancorada); nas
  outras, desde o fim da anterior, com ao menos 3 min e no máximo `suggest.window_min`.
- O pedido (`suggest_ctx`): quem pede (a ficha "Você"), o cabeçalho com os marcadores e os falantes da janela, o dossiê, o
  memorando, o objetivo, o parcial atual, o fio da sugestão anterior, as avaliações desta reunião e "Como sugerir agora".
- `estimate_usd` (o custo pelos caracteres, sem chamar o provedor) e `bounded` (os tetos do esquema cortados antes da
  validação, R-02 da revisão do L1 da F5.20).
- F5.21: `ScreenShot`, a tela de um pedido já preparada pela interface (A-17: o preparo fica em `ui/screen_grab.py`), e
  `ScreenSent`, o aviso ao host para a miniatura entrar no chat (A-33).
Nenhum Qt aqui."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from ..config.defaults import SPECS
from ..model import Evidence, ScreenSource, ScreenStatus, SuggestMode, SummaryKind
from . import partial_task
from .costs import CHARS_PER_TOKEN, IMAGE_TOKENS_EST, fmt_usd, price_for
from .jobconfig import LlmJobConfig
from .prompts.common import Marker, Person
from .prompts.suggest import MAX_FACTS, MAX_OPTIONS, SCREEN_SUMMARY_LIMIT, SUMMARY_LIMIT, TEXT_LIMIT, RatedOption, SuggestCtx
from .suggest_compact import PARTICIPANT, Compacted
from .types import ImagePart

if TYPE_CHECKING:
    from ..store import Store
    from ..store.people import PersonRow
    from ..store.suggestions import OptionRow

TIMEOUT_S = 30.0
POLL_S = 0.2
MIN_WINDOW_MS = 3 * 60_000
ANCHOR_WINDOW_MS = 15 * 60_000
REANCHOR_EVERY_MS = 20 * 60_000
MAX_INPUT_CHARS = 8_000
MAX_ANCHOR_CHARS = 12_000
ORIENT_MAX_CHARS = 14_000
ORIENT_HEAD_SHARE = 0.20
ORIENT_TAIL_SHARE = 0.50
RATINGS_IN_PROMPT = 10
ORIENT_OPTIONS = 3
ME_FALLBACK = "Usuário"
NO_PROVIDER = "sem provedor de IA com chave: as sugestões ficam de fora (Configurações, Chaves de acesso)"
BUDGET_TEXT = "sugestões paradas nesta reunião: o custo da IA chegou a {spent}, metade do alerta de {alert}; o resto fica para a ata"
NO_OPTIONS = "a IA não devolveu nenhuma opção válida"
TIMED_OUT = f"prazo de {TIMEOUT_S:.0f} s esgotado"
CANCELLED = "cancelado"

type OnOption = Callable[[SuggestOption], None]


class Outcome(StrEnum):
    DONE = "done"                  # sugestão gravada com opções (no memorando: refeito, ou nada a refazer)
    NO_PROVIDER = "no_provider"    # sem provedor ativo com chave
    BUDGET = "budget"              # o custo da reunião já na metade do alerta (o teto do parcial)
    ERROR = "error"                # rede, provedor, prazo, resposta fora do esquema ou sem opção
    CANCELLED = "cancelled"
    GONE = "gone"                  # a reunião não existe mais (Cancelar)


@dataclass(frozen=True, slots=True)
class SuggestOption:
    idx: int
    kind: str
    text: str
    facts: tuple[tuple[int, int], ...]     # (caption_id, t_ms) das legendas citadas que estão no pedido
    evidence: Evidence
    screen: bool = False                   # F5.21: a fala se apoia na tela ("[tela]" no cartão)


@dataclass(frozen=True, slots=True)
class SuggestResult:
    outcome: Outcome
    meeting_id: int
    suggestion_id: int | None = None
    call_id: int | None = None
    options: tuple[SuggestOption, ...] = ()
    option_ids: tuple[int, ...] = ()       # os ids de `suggestion_options`, na ordem de `options` (o cartão avalia por eles)
    thread_summary: str | None = None
    cost_usd: float | None = None
    cost_estimated: bool = False
    first_ms: int | None = None
    total_ms: int | None = None
    raw_chars: int = 0
    input_chars: int = 0
    until_caption_id: int = 0
    t_until_ms: int = 0
    spent_usd: float = 0.0
    limit_usd: float = 0.0
    error: str | None = None
    with_screen: bool = False              # F5.21: a imagem da tela foi no pedido (a recusa oferece "Tentar sem a tela")


@dataclass(frozen=True, slots=True)
class ScreenShot:
    """F5.21: a tela de um pedido, preparada fora da thread da interface: a imagem a enviar (nula se vazia ou se falhou), a
    miniatura (sempre que houve print), a cópia de 960 px (com `suggest.screen_keep`), de onde saiu e quantas janelas por
    cima saíram pretas. `app` é o rótulo ("janela do Teams", "monitor 2"), nunca o título da janela (A-06). `note`: o que o
    cartão diz além do estado (o monitor fixo que sumiu, A-30; a reunião coberta por outras janelas; R-04 e R-08 da revisão)."""
    status: ScreenStatus
    source: ScreenSource
    app: str
    image: ImagePart | None = None
    thumb: bytes | None = None
    copy: bytes | None = None
    covered: int = 0
    note: str = ""


@dataclass(frozen=True, slots=True)
class ScreenSent:
    """F5.21 (A-33): o aviso da tarefa ao host, depois das saídas cedo do pedido, para a miniatura entrar no chat no tempo do
    pedido."""
    t_ms: int
    shot: ScreenShot


@dataclass(frozen=True, slots=True)
class Window:
    t_from_ms: int
    anchored: bool
    max_chars: int


# ---------------------------------------------------------------- o pedido
def budget_text(spent: float, limit: float) -> str:
    return BUDGET_TEXT.format(spent=fmt_usd(spent), alert=fmt_usd(limit / partial_task.PARTIAL_BUDGET_SHARE))


def _orient_window(store: Store, meeting_id: int, t_ms: int, win_ms: int, prev: Mapping[str, Any] | None,
                   reanchor: bool, base: Window) -> Window:
    """F6.1: no "Me situar", fecha o buraco inicial quando não há parcial (ou quando o parcial terminou antes da janela)."""
    partial_row = store.summaries.current(meeting_id, SummaryKind.PARTIAL)
    _pdata, last_id = partial_task.partial_state(store, meeting_id)
    partial_until = int(partial_row.get("t_until_ms") or 0) if partial_row else 0
    has_partial = bool(last_id or partial_until)
    if not has_partial:
        prev_covers = (not reanchor and prev is not None and int(prev.get("t_until_ms") or 0) >= max(0, t_ms - win_ms))
        if not prev_covers and t_ms > min(win_ms, ANCHOR_WINDOW_MS):
            return Window(0, True, ORIENT_MAX_CHARS)
        return base
    if partial_until > 0 and base.t_from_ms > partial_until:
        return Window(partial_until, True, ORIENT_MAX_CHARS)
    return base


def window(store: Store, meeting_id: int, t_ms: int, window_min: int, *, mode: SuggestMode = SuggestMode.SPEAK) -> Window:
    """A janela de legendas do pedido feito em `t_ms`: reancorada (15 min, teto maior) na primeira e a cada 20 min; senão desde o
    fim da sugestão anterior, com ao menos 3 min e no máximo `window_min`. F6.1: no "Me situar" (`ORIENT`), amplia desde `0`
    (ou do fim do último parcial) quando haveria buraco."""
    prev = store.suggestions.last_ok(meeting_id)
    anchor_t = store.suggestions.last_anchored_t_ms(meeting_id)
    win_ms = window_min * 60_000
    if prev is None or anchor_t is None or t_ms - anchor_t >= REANCHOR_EVERY_MS:
        reanchor = True
        base = Window(max(0, t_ms - ANCHOR_WINDOW_MS), True, MAX_ANCHOR_CHARS)
    else:
        reanchor = False
        since = min(int(prev.get("t_until_ms") or 0), t_ms - MIN_WINDOW_MS)
        base = Window(max(0, t_ms - win_ms, since), False, MAX_INPUT_CHARS)
    if mode != SuggestMode.ORIENT:
        return base
    return _orient_window(store, meeting_id, t_ms, win_ms, prev, reanchor, base)


def _sample_mid(lines: tuple[Any, ...], lo: int, hi: int, rem: int) -> list[int]:
    """Seleciona índices distribuídos no meio `[lo, hi)` por ponto médio em largura dentro do orçamento `rem`."""
    mid: list[int] = []
    if lo >= hi or rem <= 0:
        return mid
    intervals: deque[tuple[int, int]] = deque([(lo, hi)])
    while intervals and rem > 0:
        a, b = intervals.popleft()
        m = (a + b) // 2
        cost = len(lines[m].text)
        if cost <= rem:
            mid.append(m)
            rem -= cost
        if m > a:
            intervals.append((a, m))
        if m + 1 < b:
            intervals.append((m + 1, b))
    return mid


def orient_sample(c: Compacted, max_chars: int) -> Compacted:
    """F6.1: amostragem distribuída para o "Me situar" quando as legendas desde `t=0` excedem o orçamento; mantém início
    (~20 %), fatias distribuídas do meio e falas recentes finais (~50 %) em ordem cronológica."""
    if c.input_chars <= max_chars or len(c.lines) <= 1:
        return c
    n = len(c.lines)
    tail_budget = max(len(c.lines[-1].text), int(max_chars * ORIENT_TAIL_SHARE))
    tail: list[int] = [n - 1]
    tail_chars = len(c.lines[-1].text)
    for i in range(n - 2, -1, -1):
        cost = len(c.lines[i].text)
        if tail_chars + cost > tail_budget:
            break
        tail.append(i)
        tail_chars += cost
    tail.reverse()
    hi = tail[0]
    head_budget = min(int(max_chars * ORIENT_HEAD_SHARE), max(0, max_chars - tail_chars))
    head: list[int] = []
    head_chars = 0
    for i in range(hi):
        cost = len(c.lines[i].text)
        if (head and head_chars + cost > head_budget) or (not head and head_chars + cost > max_chars - tail_chars):
            break
        head.append(i)
        head_chars += cost
        if head_chars >= head_budget:
            break
    mid = _sample_mid(c.lines, len(head), hi, max(0, max_chars - head_chars - tail_chars))
    chosen = sorted((*head, *mid, *tail))
    lines = tuple(c.lines[i] for i in chosen)
    groups = tuple(c.line_ids[i] for i in chosen)
    return replace(c, lines=lines, ids=frozenset(i for g in groups for i in g),
                   input_chars=sum(len(ln.text) for ln in lines), line_ids=groups,
                   raw_chars=sum(raw for t, raw in c.raws if t >= lines[0].t_start_ms))


def me_label(me: PersonRow | None) -> str:
    """O rótulo de quem pede nas legendas sem nome do canal L ("Nome — Cargo")."""
    if me is None:
        return ME_FALLBACK
    role = str(me.get("role") or "").strip()
    return f"{me['name']} — {role}" if role else str(me["name"])


def _asker(me: PersonRow | None) -> Person:
    if me is None:
        return Person(0, ME_FALLBACK)
    return Person(int(me["id"]), str(me["name"]), str(me.get("role") or ""), str(me.get("company") or ""))


def _speakers(store: Store, rows: list[Mapping[str, Any]], in_room: bool = False) -> tuple[Person, ...]:
    """Os falantes do R na janela (e os do L na sala presencial, R-06), com o cargo do rótulo e a empresa da ficha (o e-mail
    nunca)."""
    out: dict[str, Person] = {}
    for row in rows:
        label = str(row.get("label") or "").strip()
        if (row.get("channel") != "R" and not in_room) or not label or label == PARTICIPANT or label in out:
            continue
        name, _sep, role = label.partition(" — ")
        person = store.people.find_by_name(name.strip())
        out[label] = Person(int(person["id"]) if person else 0, name.strip(), role.strip(), str((person or {}).get("company") or ""))
    return tuple(out.values())


def rated(rows: list[OptionRow]) -> tuple[RatedOption, ...]:
    return tuple(RatedOption(str(r["kind"]), str(r["text"]), r.get("rating"), r.get("reason"), bool(r.get("used"))) for r in rows)


def suggest_ctx(store: Store, meeting: Mapping[str, Any], me: PersonRow | None, mode: SuggestMode, options_n: int, dossier: str | None,
                nudge: str | None, c: Compacted, rows: list[Mapping[str, Any]], *, memory: str | None = None) -> SuggestCtx:
    """O contexto do pedido (C4): o cabeçalho com os marcadores e os falantes da janela, quem pede, os blocos opcionais."""
    mid = int(meeting["id"])
    markers = tuple(Marker(int(m["id"]), int(m["t_ms"]), str(m.get("note") or "")) for m in store.list_markers(mid))
    head = replace(partial_task.meeting_ctx(store, meeting), markers=markers,
                   speakers=_speakers(store, rows, bool(meeting.get("is_in_room"))))
    previous, _last = partial_task.partial_state(store, mid)
    prev = store.suggestions.last_ok(mid)
    memo = str(store.get(SPECS["suggest.memo"])).strip() or None
    goal = str(meeting.get("goal") or "").strip() or None
    return SuggestCtx(head, _asker(me), mode, ORIENT_OPTIONS if mode == SuggestMode.ORIENT else options_n, goal, dossier or None, memo,
                      partial_task.prompt_json(previous), (prev or {}).get("thread_summary") or None, c.lines,
                      rated(store.suggestions.rated_for_meeting(mid, RATINGS_IN_PROMPT)), (nudge or "").strip() or None,
                      memory=memory or None)


def estimate_usd(store: Store, cfg: LlmJobConfig, chars_in: int, chars_out: int, images: int = 0) -> float | None:
    """O custo pelos caracteres (÷ 3,5 por token, o contrato), sem chamar o provedor: a dica do botão e a sugestão cancelada;
    F5.21 (A-13): cada imagem conta `IMAGE_TOKENS_EST` tokens de entrada."""
    price = price_for(store.providers.list_prices(cfg.provider_kind or None), cfg.provider_kind, cfg.fast_model)
    if price is None:
        return None
    tokens_in = chars_in / CHARS_PER_TOKEN + images * IMAGE_TOKENS_EST
    return round((tokens_in * price.input_usd_m + chars_out / CHARS_PER_TOKEN * price.output_usd_m) / 1e6, 6)


def bounded(obj: Any) -> Any:
    """R-02: a OpenAI e a Anthropic não recebem os tetos do esquema (`maxItems`, `maxLength`): as listas e os textos acima
    deles são cortados antes da validação, como a margem do texto e do fio, em vez de reprovar a sugestão inteira."""
    if not isinstance(obj, dict):
        return obj
    out = dict(obj)
    if isinstance(out.get("facts"), list):
        out["facts"] = out["facts"][:MAX_FACTS]
    if isinstance(out.get("text"), str):
        out["text"] = out["text"][:TEXT_LIMIT]
    if isinstance(out.get("options"), list):
        out["options"] = [bounded(o) for o in out["options"][:MAX_OPTIONS]]
    if isinstance(out.get("thread_summary"), str):
        out["thread_summary"] = out["thread_summary"][:SUMMARY_LIMIT]
    if isinstance(out.get("screen_summary"), str):                                  # F5.21
        out["screen_summary"] = out["screen_summary"][:SCREEN_SUMMARY_LIMIT]
    return out


__all__ = ["ANCHOR_WINDOW_MS", "CANCELLED", "MAX_ANCHOR_CHARS", "MAX_INPUT_CHARS", "MIN_WINDOW_MS", "NO_OPTIONS", "NO_PROVIDER",
           "ORIENT_MAX_CHARS", "POLL_S", "REANCHOR_EVERY_MS", "TIMED_OUT", "TIMEOUT_S", "OnOption", "Outcome", "ScreenSent", "ScreenShot",
           "SuggestOption", "SuggestResult", "Window", "bounded",
           "budget_text", "estimate_usd", "me_label", "orient_sample", "rated", "suggest_ctx", "window"]
