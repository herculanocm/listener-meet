// F6.23, U-247. A comparação só existe enquanto o cartão da série estiver aberto.
import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronRight, History, Play, Square } from "lucide-react";
import { api, authMediaUrl, onEvent } from "../api/client";
import type { ProjectComparison, ProjectItem, ProjectMeeting, ProjectMemory } from "../api/types";
import { applyAudioSink, getPreferredAudioSink } from "../lib/audioOutput";
import { formatDate, formatShortDate, formatStamp, plural } from "../lib/format";
import { Badge, InlineError } from "./Primitives";

function useProjectMemory(seriesId: number) {
  const [memory, setMemory] = useState<ProjectMemory>();
  const [error, setError] = useState(false);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  useEffect(() => {
    const ctrl = new AbortController();
    setError(false);
    void api.post<ProjectMemory>("/api/recording/project-memory", { series_id: seriesId },
      { signal: ctrl.signal, timeoutMs: 15000 }).then((next) => {
        if (ctrl.signal.aborted || next.series_id !== seriesId) return;
        // Um evento de outra série pode devolver o mesmo par. Preserve a reprodução em curso.
        setMemory((prev) => prev && JSON.stringify(prev) === JSON.stringify(next) ? prev : next);
      }).catch(() => { if (!ctrl.signal.aborted) { setError(true); setMemory(undefined); } });
    let timer: number | undefined;
    const schedule = () => {
      ctrl.abort();
      window.clearTimeout(timer);
      timer = window.setTimeout(reload, 120);
    };
    const off = ["meetings.changed", "series.changed", "people.changed", "resync"].map((name) => onEvent(name, schedule));
    const midnight = new Date();
    midnight.setHours(24, 0, 0, 0);
    const day = window.setTimeout(reload, Math.max(1, midnight.getTime() - Date.now()));
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
      window.clearTimeout(day);
      off.forEach((unsubscribe) => unsubscribe());
    };
  }, [seriesId, reload, version]);
  return { memory, error, reload };
}

function useEvidencePlayer() {
  const audio = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<ProjectItem>();
  const [error, setError] = useState(false);
  const stop = useCallback(() => {
    const el = audio.current;
    audio.current = null;
    if (el) {
      el.onended = el.onerror = null;
      el.pause();
      el.removeAttribute("src");
      el.load();
    }
    setPlaying(undefined);
  }, []);
  useEffect(() => {
    const off = onEvent("recording.state", (data) => { if (data.active) stop(); });
    return () => { off(); stop(); };
  }, [stop]);
  const toggle = async (item: ProjectItem) => {
    stop();
    setError(false);
    if (item === playing || item.t_ms == null) return;
    const el = new Audio();
    audio.current = el;
    setPlaying(item);
    const fail = () => { if (audio.current === el) { stop(); setError(true); } };
    try {
      const path = `/api/meetings/${item.meeting_id}/audio?t0_ms=${item.t_ms}&t1_ms=${item.t_ms + 12000}`;
      const [url] = await Promise.all([authMediaUrl(path), applyAudioSink(el, getPreferredAudioSink())]);
      if (audio.current !== el) return;
      el.onended = stop;
      el.onerror = fail;
      el.src = url;
      await el.play();
    } catch { fail(); }
  };
  return { playing, toggle, error, stop };
}

type Player = ReturnType<typeof useEvidencePlayer>;
const states = { missing: "Sem ata", pending: "Itens em revisão", outdated: "Ata anterior ao reprocessamento",
  empty: "Sem itens para comparar", selected: "Ata selecionada" };
const relations = { only_latest: "Na última ata", only_previous: "Na ata anterior", repeated: "Nas duas atas",
  possible_match: "É a mesma ação?", possible_reschedule: "O prazo mudou para a mesma ação?" };
const kinds = { action: "Ação", decision: "Decisão", point: "Pendência" };

function Evidence({ item, label, player }: { item: ProjectItem; label: string; player: Player }) {
  const active = item === player.playing;
  const Icon = active ? Square : Play;
  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className="text-[var(--text-muted)]">{label}</span>
      {item.kind === "action" && <>
        <span>{item.owner || "Sem responsável"} · <time dateTime={item.due ?? undefined}>{formatShortDate(item.due)}</time></span>
        <Badge tone={item.overdue ? "danger" : "neutral"}>{item.overdue ? "Vencida" : item.status === "feita" ? "Concluída" : "Aberta"}</Badge>
      </>}
      {item.t_ms == null ? <span className="text-[var(--text-muted)]">Sem fala vinculada</span> : (
        <button type="button" onClick={() => void player.toggle(item)} data-meeting-id={item.meeting_id}
          aria-label={`${active ? "Parar" : "Ouvir"} · ${label} · ${formatStamp(item.t_ms)} · ${item.text}`}
          className="inline-flex items-center gap-1 rounded bg-[var(--accent-soft)] px-2 py-1 font-medium tabular-nums text-[var(--accent)]">
          <Icon className="h-3 w-3" />{active ? "Parar" : formatStamp(item.t_ms)}
        </button>
      )}
      {item.kind === "action" && item.due_history.map((edit, i) => (
        <p key={i} className="w-full text-[var(--text-secondary)]">
          Prazo confirmado em {formatDate(edit.at)} · {formatShortDate(edit.before)} → {formatShortDate(edit.after)}
        </p>
      ))}
    </div>
  );
}

function Comparison({ row, player }: { row: ProjectComparison; player: Player }) {
  const item = row.after ?? row.before;
  if (!item) return null;
  return (
    <li className="space-y-1 border-t border-[var(--border)] py-2" data-relation={row.relation}>
      <div className="text-[var(--text-secondary)]">{kinds[item.kind]} · {relations[row.relation]}</div>
      <p className="break-words font-medium">{item.text}</p>
      {row.before && <Evidence item={row.before} label="Anterior" player={player} />}
      {row.after && <Evidence item={row.after} label="Última" player={player} />}
    </li>
  );
}

function MemoryHistory({ history }: { history: ProjectMeeting[] }) {
  const pair = history.filter((m) => m.state === "selected");
  const gaps = history.length - pair.length;
  return (
    <div className="space-y-1">
      {pair.length < 2 && <p>São necessárias duas atas com itens válidos. {pair.length === 1 ? "Há uma disponível." : "Ainda não há nenhuma."}</p>}
      {gaps > 0 && <p className="font-medium">{plural(gaps, "reunião fora da comparação", "reuniões fora da comparação")}</p>}
      {[...history].reverse().map((m) => (
        <div key={m.meeting_id} className="break-words">
          <strong>{m.state === "selected" && pair.length === 2
            ? (m === pair[0] ? "Última" : "Anterior") : states[m.state]}</strong> · {formatDate(m.started_at)} · {m.title}
        </div>
      ))}
    </div>
  );
}

function ComparisonList({ rows }: { rows: ProjectComparison[] }) {
  const player = useEvidencePlayer();
  const { stop } = player;
  useEffect(() => () => stop(), [rows, stop]);
  const changes = rows.filter((r) => r.relation !== "repeated");
  const repeated = rows.filter((r) => r.relation === "repeated");
  return (
    <>
      {player.error && <p role="alert">Não foi possível reproduzir o trecho.</p>}
      {changes.length > 0 && <ul>{changes.map((row, i) => <Comparison key={i} row={row} player={player} />)}</ul>}
      {repeated.length > 0 && <details open={!changes.length} onToggle={(e) => {
        if (!e.currentTarget.open && repeated.some((r) => r.before === player.playing || r.after === player.playing)) stop();
      }}>
        <summary className="cursor-pointer">{plural(repeated.length, "item repetido", "itens repetidos")}</summary>
        <ul>{repeated.map((row, i) => <Comparison key={i} row={row} player={player} />)}</ul>
      </details>}
    </>
  );
}

function MemoryDetails({ seriesId }: { seriesId: number }) {
  const { memory, error, reload } = useProjectMemory(seriesId);
  if (error) return <InlineError message="Não foi possível consultar a série." onRetry={reload} />;
  if (!memory) return <p role="status" className="p-3">Consultando atas…</p>;
  return (
    <div className="max-h-80 space-y-2 overflow-auto border-t border-[var(--border)] px-3 py-2">
      <MemoryHistory history={memory.history} />
      <ComparisonList key={memory.history.map((m) => m.summary_id).join("-")} rows={memory.comparisons} />
    </div>
  );
}

export function ProjectMemoryCard({ seriesId }: { seriesId: number }) {
  const [open, setOpen] = useState(false);
  const Icon = open ? ChevronDown : ChevronRight;
  return (
    <section className="rounded-lg border border-[var(--stroke-card)] bg-[var(--bg-layer-alt)] text-xs leading-4" data-testid="project-memory">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2 rounded-lg px-3 py-2 font-medium hover:bg-[var(--bg-hover)]">
        <History className="h-4 w-4 text-[var(--accent)]" /> Memória do projeto
        <Icon className="ml-auto h-4 w-4" />
      </button>
      {open && <MemoryDetails seriesId={seriesId} />}
    </section>
  );
}
