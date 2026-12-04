import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FolderClock, Monitor, Plus, Search, Sparkles } from "lucide-react";
import { api } from "../api/client";
import type { MeetingItem, PersonItem, SearchResponse, SeriesItem } from "../api/types";
import { Badge, Button, EmptyState, InlineError, ListRow, Skeleton } from "../components/Primitives";
import { SeriesSelect } from "../components/SeriesSelect";
import {
  dateGroup,
  formatDate,
  formatDuration,
  formatStamp,
  formatUsd,
  initials,
  plural,
  speakerColor,
  type DateGroupLabel,
} from "../lib/format";
import { invalidate, useResource } from "../lib/useResource";
import { MeetingDetailView } from "./MeetingDetailView";

const DATE_GROUP_ORDER: DateGroupLabel[] = ["Hoje", "Ontem", "Esta semana", "Este mês", "Antes"];
const PERIOD_OPTIONS = [{ id: "all", label: "Tudo" }, { id: "7d", label: "7 dias" }, { id: "30d", label: "30 dias" }, { id: "90d", label: "90 dias" }] as const;
const STATUS_TONE: Record<string, "neutral" | "info" | "warning" | "success" | "danger"> = {
  gravando: "danger", pausada: "warning", gravada: "info", processada: "neutral", revisada: "success", interrompida: "danger",
};

interface FormattedMeeting {
  item: MeetingItem;
  formattedDate: string;
  formattedDuration: string;
  formattedCost: string;
  pendingLabel: string;
  avatars: { raw: string; label: string; color: string }[];
  extraCount: number;
}

// Formata datas, durações, plurais e grupos uma vez no transform (F6.3, 1G.1, U-207, U-214)
function formatMeetingRows(items: MeetingItem[]): { label: DateGroupLabel; rows: FormattedMeeting[] }[] {
  const buckets = new Map<DateGroupLabel, FormattedMeeting[]>(DATE_GROUP_ORDER.map((l) => [l, []]));
  for (const item of items) {
    buckets.get(dateGroup(item.started_at))!.push({
      item,
      formattedDate: formatDate(item.started_at),
      formattedDuration: formatDuration(item.duration_ms),
      formattedCost: item.cost_usd > 0 ? formatUsd(item.cost_usd) : "",
      pendingLabel: item.pending_voices > 0 ? plural(item.pending_voices, "voz pendente", "vozes pendentes") : "",
      avatars: item.participants.slice(0, 4).map((p) => ({ raw: p, label: initials(p.split(" — ")[0]), color: speakerColor(p) })),
      extraCount: Math.max(0, item.participants.length - 4),
    });
  }
  return DATE_GROUP_ORDER.map((label) => ({ label, rows: buckets.get(label)! })).filter((g) => g.rows.length > 0);
}

// Linha de reunião memoizada em ListRow com metadados junto ao título (F6.3, 1G.1, U-207, U-211, U-215)
const MeetingRow = memo(function MeetingRow({ row, onSelect }: { row: FormattedMeeting; onSelect: (id: number) => void }) {
  const m = row.item;
  const trailing = row.avatars.length > 0 ? (
    <div className="hidden items-center -space-x-1.5 sm:flex">
      {row.avatars.map((a) => (
        <span key={a.raw} title={a.raw} style={{ background: a.color }}
          className="flex h-7 w-7 items-center justify-center rounded-full border-2 border-[var(--bg-surface)] text-xs font-semibold text-[var(--on-speaker)]">
          {a.label}
        </span>
      ))}
      {row.extraCount > 0 && (
        <span className="flex h-7 w-7 items-center justify-center rounded-full border-2 border-[var(--bg-surface)] bg-[var(--bg-subtle)] text-xs font-medium text-[var(--text-muted)]">+{row.extraCount}</span>
      )}
    </div>
  ) : undefined;

  return (
    <ListRow onClick={() => onSelect(m.id)} className="last:border-b-0" trailing={trailing}
      title={
        <span className="flex flex-wrap items-center gap-2">
          <span className="truncate font-semibold text-[var(--text)]">{m.title}</span>
          {m.series_name && <Badge tone="accent">{m.series_name}</Badge>}
          <Badge tone={STATUS_TONE[m.status] || "neutral"} className={m.status === "processada" ? "text-[var(--status-done)]" : ""}>{m.status}</Badge>
          {row.pendingLabel && <Badge tone="warning">{row.pendingLabel}</Badge>}
          {m.has_screen && <Badge tone="info"><Monitor className="h-4 w-4" /> Tela</Badge>}
        </span>
      }
      subtitle={
        <div className="space-y-0.5">
          {m.pre_summary && <p className="m-0 truncate text-xs text-[var(--text-secondary)]">{m.pre_summary}</p>}
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
            <span>{row.formattedDate}</span><span>·</span><span className="tabular-nums">{row.formattedDuration}</span>
            {row.formattedCost && <><span>·</span><span className="tabular-nums">{row.formattedCost}</span></>}
          </div>
        </div>
      }
    />
  );
});

interface FiltersBarProps {
  query: string; onQueryChange: (v: string) => void;
  personId: string; onPersonChange: (v: string) => void;
  seriesId: string; onSeriesChange: (v: string) => void;
  period: string; onPeriodChange: (v: string) => void;
  people: PersonItem[];
  series: SeriesItem[];
}

function MeetingsFiltersBar(p: FiltersBarProps) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="relative min-w-56 flex-1">
        <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-[var(--text-muted)]" />
        <input value={p.query} onChange={(e) => p.onQueryChange(e.target.value)} aria-label="Buscar em todas as reuniões"
          placeholder="Buscar em todas as reuniões (palavras ou sentido)…"
          className="h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] pl-8 pr-3 text-sm text-[var(--text)]" />
      </div>
      {p.series.length > 0 && (
        <SeriesSelect
          value={p.seriesId} onChange={p.onSeriesChange} series={p.series}
          emptyLabel="Todas as séries" testId="meetings-series-filter" ariaLabel="Filtrar por série"
        />
      )}
      <select value={p.personId} onChange={(e) => p.onPersonChange(e.target.value)} aria-label="Filtrar por pessoa"
        className="h-8 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text)]">
        <option value="">Todas as pessoas</option>
        {p.people.map((person) => <option key={person.id} value={String(person.id)}>{person.name} {person.is_me ? "(você)" : ""}</option>)}
      </select>
      <div className="flex rounded-[4px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-0.5 text-xs">
        {PERIOD_OPTIONS.map((opt) => (
          <button key={opt.id} type="button" onClick={() => p.onPeriodChange(opt.id)}
            className={`whitespace-nowrap rounded-[4px] px-2.5 py-1 font-medium cursor-pointer ${p.period === opt.id ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)]"}`}>
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  );
}

function SearchGroupCard({ grp, onSelectMeeting }: { grp: SearchResponse["groups"][number]; onSelectMeeting: (id: number, seekMs?: number | null) => void }) {
  return (
    <div className="overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)]">
      <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-2.5">
        <button type="button" onClick={() => onSelectMeeting(grp.meeting_id)} className="text-sm font-semibold text-[var(--accent)] hover:underline cursor-pointer">{grp.meeting_title}</button>
        <span className="text-xs text-[var(--text-muted)]">{grp.meeting_date}</span>
      </div>
      <div className="divide-y divide-[var(--border)]">
        {grp.hits.map((h) => (
          <button key={h.chunk_id} type="button" onClick={() => onSelectMeeting(grp.meeting_id, h.t_start_ms)} className="block w-full px-3 py-2 text-left hover:bg-[var(--bg-hover)] cursor-pointer">
            <div className="mb-0.5 flex items-center gap-2 text-xs text-[var(--text-muted)]">
              <Badge tone="neutral">{h.kind_label}</Badge>
              {h.t_start_ms != null && <span className="font-mono tabular-nums">[{formatStamp(h.t_start_ms)}]</span>}
              {h.speakers && <span className="truncate">{h.speakers}</span>}
            </div>
            <p className="m-0 text-xs text-[var(--text-secondary)] line-clamp-2">{h.text}</p>
          </button>
        ))}
      </div>
    </div>
  );
}

interface SearchResultsProps {
  searchRes: SearchResponse | undefined; searching: boolean; error: Error | null;
  onRetry: () => void; onSelectMeeting: (id: number, seekMs?: number | null) => void;
}

function SearchResultsSection(p: SearchResultsProps) {
  if (p.error) return <InlineError message={p.error.message} onRetry={p.onRetry} />;
  if (p.searching && !p.searchRes) return <Skeleton lines={5} />;
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
        <Badge tone={p.searchRes?.hybrid ? "accent" : "neutral"}>{p.searching ? "Buscando…" : p.searchRes?.label || "busca"}</Badge>
        {p.searchRes && <span>{plural(p.searchRes.total_hits, "trecho encontrado", "trechos encontrados")}{p.searchRes.reason ? ` · ${p.searchRes.reason}` : ""}</span>}
      </div>
      {p.searchRes && p.searchRes.groups.length === 0 ? (
        <EmptyState icon={<Sparkles className="h-4 w-4" />} title="Nenhum trecho encontrado" description="Tente outros termos ou remova o filtro de série, pessoa e período." />
      ) : (
        p.searchRes?.groups.map((grp) => <SearchGroupCard key={grp.meeting_id} grp={grp} onSelectMeeting={p.onSelectMeeting} />)
      )}
    </div>
  );
}

interface MeetingsListProps {
  loading: boolean; error: Error | null; onRetry: () => void;
  groups: { label: DateGroupLabel; rows: FormattedMeeting[] }[];
  hasFilter: boolean; onClearFilters: () => void; onNewRecording: () => void; onSelect: (id: number) => void;
}

function MeetingsListSection(p: MeetingsListProps) {
  if (p.error) return <InlineError message={p.error.message} onRetry={p.onRetry} />;
  if (p.loading && p.groups.length === 0) return <Skeleton lines={6} />;
  if (p.groups.length === 0) {
    return p.hasFilter ? (
      <EmptyState icon={<FolderClock className="h-4 w-4" />} title="Nenhuma reunião encontrada"
        description="Nenhuma reunião corresponde ao filtro de série, pessoa ou período selecionado."
        action={<Button variant="secondary" onClick={p.onClearFilters}>Limpar filtros</Button>} />
    ) : (
      <EmptyState icon={<FolderClock className="h-4 w-4" />} title="Nenhuma reunião gravada ainda"
        description="Clique em Nova gravação para escolher o microfone e o app da sua chamada. Tudo fica guardado localmente no SQLite."
        action={<Button variant="primary" onClick={p.onNewRecording}><Plus className="h-4 w-4" /> Começar primeira gravação</Button>} />
    );
  }
  return (
    <div className="space-y-4">
      {p.groups.map((group) => (
        <section key={group.label} aria-label={group.label} className="space-y-1.5">
          <div className="flex items-center justify-between px-1">
            <h2 className="m-0 text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--text-muted)]">{group.label}</h2>
            <span className="text-xs text-[var(--text-muted)]">{plural(group.rows.length, "reunião", "reuniões")}</span>
          </div>
          <div className="overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)]">
            {group.rows.map((row) => <MeetingRow key={row.item.id} row={row} onSelect={p.onSelect} />)}
          </div>
        </section>
      ))}
    </div>
  );
}

// Busca e filtragem com AbortController via useResource (F6.3, 1G.1, 1G.3, F6.11)
function useMeetingsQueries(query: string, personId: string, seriesId: string, period: string) {
  const [debouncedQuery, setDebouncedQuery] = useState("");
  useEffect(() => {
    const clean = query.trim();
    if (!clean) { setDebouncedQuery(""); return; }
    const timer = window.setTimeout(() => setDebouncedQuery(clean), 260);
    return () => window.clearTimeout(timer);
  }, [query]);

  const hasQuery = Boolean(debouncedQuery);
  const hasFilter = Boolean(personId || seriesId || period !== "all");

  const searchRes = useResource<SearchResponse>(
    hasQuery ? `meetings:search:${debouncedQuery}:${personId}:${seriesId}:${period}` : null,
    (signal) => {
      const qs = new URLSearchParams({ q: debouncedQuery, period });
      if (personId) qs.set("person_id", personId);
      if (seriesId) qs.set("series_id", seriesId);
      return api.get<SearchResponse>(`/api/search?${qs.toString()}`, { signal });
    },
  );

  const filteredRes = useResource<{ meetings: MeetingItem[] }>(
    !hasQuery && hasFilter ? `meetings:list:${personId}:${seriesId}:${period}` : null,
    (signal) => {
      const qs = new URLSearchParams();
      if (personId) qs.set("person_id", personId);
      if (seriesId) qs.set("series_id", seriesId);
      if (period !== "all") qs.set("period", period);
      return api.get<{ meetings: MeetingItem[] }>(`/api/meetings${qs.toString() ? `?${qs.toString()}` : ""}`, { signal });
    },
  );

  return { hasQuery, hasFilter, searchRes, filteredRes };
}

interface MeetingsPageProps {
  meetings: MeetingItem[];
  people: PersonItem[];
  series?: SeriesItem[];
  selectedId: number | null;
  initialSeekMs: number | null;
  playbackRate: number;
  onChangeRate: (r: number) => void;
  onSelectMeeting: (id: number | null, seekMs?: number | null) => void;
  onNewRecording: () => void;
  onRefresh: () => void;
}

// Página de listagem e busca de reuniões (F6.3, 1G.1, 1G.2, 1G.3, F6.11)
export function MeetingsPage({
  meetings, people, series = [], selectedId, initialSeekMs, playbackRate, onChangeRate, onSelectMeeting, onNewRecording, onRefresh,
}: MeetingsPageProps) {
  const [query, setQuery] = useState("");
  const [personId, setPersonId] = useState("");
  const [seriesId, setSeriesId] = useState("");
  const [period, setPeriod] = useState("all");
  const effectiveSeriesId = seriesId && series.some((s) => String(s.id) === seriesId) ? seriesId : "";
  const { hasQuery, hasFilter, searchRes, filteredRes } = useMeetingsQueries(query, personId, effectiveSeriesId, period);

  const onSelectRef = useRef(onSelectMeeting);
  onSelectRef.current = onSelectMeeting;
  const handleSelect = useCallback((id: number) => onSelectRef.current(id), []);

  const visibleMeetings = hasFilter ? (filteredRes.data?.meetings ?? []) : meetings;
  const groups = useMemo(() => formatMeetingRows(visibleMeetings), [visibleMeetings]);

  if (selectedId !== null) {
    return (
      <MeetingDetailView
        meetingId={selectedId} people={people} series={series} playbackRate={playbackRate} onChangeRate={onChangeRate} initialSeekMs={initialSeekMs}
        onBack={() => { onSelectMeeting(null); invalidate("meetings:"); onRefresh(); }}
        onDeleted={() => { onSelectMeeting(null); invalidate("meetings:"); onRefresh(); }}
      />
    );
  }

  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="type-title m-0 text-[var(--text)]">Reuniões</h1>
          <p className="m-0 text-xs text-[var(--text-muted)]">
            {hasFilter ? `${plural(visibleMeetings.length, "reunião encontrada", "reuniões encontradas")} com os filtros` : `${plural(visibleMeetings.length, "reunião guardada", "reuniões guardadas")} no banco local`}
          </p>
        </div>
        <Button variant="secondary" onClick={onNewRecording}><Plus className="h-4 w-4" /> Nova gravação</Button>
      </div>
      <MeetingsFiltersBar
        query={query} onQueryChange={setQuery} personId={personId} onPersonChange={setPersonId}
        seriesId={effectiveSeriesId} onSeriesChange={setSeriesId} period={period} onPeriodChange={setPeriod}
        people={people} series={series}
      />
      {hasQuery ? (
        <SearchResultsSection searchRes={searchRes.data} searching={searchRes.loading} error={searchRes.error} onRetry={searchRes.reload} onSelectMeeting={onSelectMeeting} />
      ) : (
        <MeetingsListSection
          loading={hasFilter ? filteredRes.loading : false} error={hasFilter ? filteredRes.error : null} onRetry={filteredRes.reload}
          groups={groups} hasFilter={hasFilter} onClearFilters={() => { setPersonId(""); setSeriesId(""); setPeriod("all"); }} onNewRecording={onNewRecording} onSelect={handleSelect}
        />
      )}
    </div>
  );
}
