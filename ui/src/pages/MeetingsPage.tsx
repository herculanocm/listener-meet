import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FolderClock, Plus, Search, Sparkles, X } from "lucide-react";
import { api } from "../api/client";
import type { MeetingItem, PersonItem, SearchResponse, SeriesItem } from "../api/types";
import { ConfirmActionModal } from "../components/ConfirmActionModal";
import { Badge, Button, EmptyState, InlineError, Skeleton } from "../components/Primitives";
import { SeriesSelect } from "../components/SeriesSelect";
import { dateGroup, formatDate, formatDuration, formatStamp, formatUsd, initials, plural, speakerColor, type DateGroupLabel } from "../lib/format";
import { invalidate, useResource } from "../lib/useResource";
import { useRecording } from "../state/recording";
import { MeetingDetailView } from "./MeetingDetailView";
import { type FormattedMeeting, MeetingListRow } from "./meetings/MeetingListRow";
import { MeetingsBulkBar } from "./meetings/MeetingsBulkBar";
import { type ConfirmTarget, useMeetingsBulkActions } from "./meetings/useMeetingsBulkActions";
import { isMeetingSelectable, useMeetingsSelection } from "./meetings/useMeetingsSelection";

const DATE_GROUP_ORDER: DateGroupLabel[] = ["Hoje", "Ontem", "Esta semana", "Este mês", "Antes"];
const PERIOD_OPTIONS = [{ id: "all", label: "Tudo" }, { id: "7d", label: "7 dias" }, { id: "30d", label: "30 dias" }, { id: "90d", label: "90 dias" }] as const;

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
        <SeriesSelect value={p.seriesId} onChange={p.onSeriesChange} series={p.series}
          emptyLabel="Todas as séries" testId="meetings-series-filter" ariaLabel="Filtrar por série" />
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

function SearchResultsSection(p: {
  searchRes: SearchResponse | undefined; searching: boolean; error: Error | null;
  onRetry: () => void; onSelectMeeting: (id: number, seekMs?: number | null) => void;
}) {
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
  hasFilter: boolean; activeRecordingId: number | null;
  selectedIds: Set<number>; busy: boolean;
  onClearFilters: () => void; onNewRecording: () => void; onSelect: (id: number) => void;
  onToggleSelect: (id: number, shiftKey: boolean) => void; onRequestDelete: (m: MeetingItem) => void;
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
  const hasAny = p.selectedIds.size > 0;
  return (
    <div className="space-y-4">
      {p.groups.map((group) => (
        <section key={group.label} aria-label={group.label} className="space-y-1.5">
          <div className="flex items-center justify-between px-1">
            <h2 className="m-0 text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--text-muted)]">{group.label}</h2>
            <span className="text-xs text-[var(--text-muted)]">{plural(group.rows.length, "reunião", "reuniões")}</span>
          </div>
          <div className="overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)]">
            {group.rows.map((row) => (
              <MeetingListRow
                key={row.item.id} row={row}
                selectable={isMeetingSelectable(row.item, p.activeRecordingId)}
                selected={p.selectedIds.has(row.item.id)} hasAnySelection={hasAny} busy={p.busy}
                onOpen={p.onSelect} onToggleSelect={p.onToggleSelect} onRequestDelete={p.onRequestDelete}
              />
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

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

function buildConfirmCopy(target: ConfirmTarget | null) {
  if (!target) return { title: "", description: "", note: "", confirmLabel: "", items: [] as string[] };
  const n = target.meetings.length;
  const items = target.meetings.map((m) => m.title);
  if (target.kind === "delete_screen") {
    return {
      title: `Apagar gravação de tela de ${plural(n, "reunião", "reuniões")}?`,
      description: "Esta ação remove permanentemente os quadros de tela gravados das reuniões selecionadas.",
      note: "Áudio, transcrição, ata, ações e perfis de voz permanecem intactos.",
      confirmLabel: n === 1 ? "Apagar tela" : `Apagar tela (${n})`,
      items,
    };
  }
  return {
    title: n === 1 ? "Excluir reunião permanentemente?" : `Excluir ${n} reuniões permanentemente?`,
    description: n === 1
      ? `“${target.meetings[0].title}” será removida definitivamente (áudio, tela, falas, atas, ações e índice).`
      : `As ${n} reuniões selecionadas serão removidas definitivamente (áudio, tela, falas, atas, ações e índice).`,
    note: "Perfis de voz e histórico de custos serão mantidos.",
    confirmLabel: n === 1 ? "Excluir reunião" : `Excluir (${n})`,
    items: n === 1 ? [] : items,
  };
}

interface MeetingsBodyProps {
  hasQuery: boolean; hasFilter: boolean; series: SeriesItem[];
  searchRes: ReturnType<typeof useMeetingsQueries>["searchRes"];
  filteredRes: ReturnType<typeof useMeetingsQueries>["filteredRes"];
  groups: { label: DateGroupLabel; rows: FormattedMeeting[] }[];
  activeRecordingId: number | null; sel: ReturnType<typeof useMeetingsSelection>;
  actions: ReturnType<typeof useMeetingsBulkActions>;
  onSelectMeeting: (id: number | null, seekMs?: number | null) => void;
  onSelectRow: (id: number) => void; onRequestDeleteRow: (m: MeetingItem) => void;
  onClearFilters: () => void; onNewRecording: () => void;
}

function MeetingsPageContent(p: MeetingsBodyProps) {
  return (
    <>
      {p.actions.actionError && <InlineError message={p.actions.actionError.message} onRetry={p.actions.actionError.retry} />}
      {p.actions.notice && (
        <div role="status" className={`flex items-center justify-between gap-2 rounded-[8px] border border-[var(--stroke-card)] px-3 py-2 text-xs ${p.actions.notice.tone === "warning" ? "bg-[var(--warning-bg)] text-[var(--warning)]" : "bg-[var(--info-bg)] text-[var(--info)]"}`}>
          <span>{p.actions.notice.message}</span>
          <button type="button" onClick={() => p.actions.setNotice(null)} aria-label="Fechar aviso" className="rounded-[4px] p-1 hover:bg-[var(--bg-hover)] cursor-pointer"><X className="h-3.5 w-3.5" /></button>
        </div>
      )}
      {!p.hasQuery && (
        <MeetingsBulkBar
          selectedCount={p.sel.selectedMeetings.length} selectableCount={p.sel.selectableCount}
          allSelected={p.sel.allSelected} partiallySelected={p.sel.partiallySelected}
          screenCount={p.sel.selectedMeetings.filter((m) => m.has_screen).length}
          anyHasSeries={p.sel.selectedMeetings.some((m) => m.series_id != null)}
          series={p.series} busy={p.actions.busy}
          onToggleSelectAll={p.sel.toggleSelectAll} onClear={p.sel.clearSelection}
          onSetSeries={(sid) => void p.actions.executeBulk("set_series", p.sel.selectedMeetings, sid)}
          onReprocess={() => void p.actions.executeBulk("reprocess", p.sel.selectedMeetings)}
          onDeleteScreen={() => p.actions.openDeleteScreenConfirm(p.sel.selectedMeetings)}
          onRequestDelete={() => p.actions.openDeleteConfirm(p.sel.selectedMeetings, false)}
        />
      )}
      {p.hasQuery ? (
        <SearchResultsSection searchRes={p.searchRes.data} searching={p.searchRes.loading} error={p.searchRes.error} onRetry={p.searchRes.reload} onSelectMeeting={p.onSelectMeeting} />
      ) : (
        <MeetingsListSection
          loading={p.hasFilter ? p.filteredRes.loading : false} error={p.hasFilter ? p.filteredRes.error : null} onRetry={p.filteredRes.reload}
          groups={p.groups} hasFilter={p.hasFilter} activeRecordingId={p.activeRecordingId} selectedIds={p.sel.selectedIds} busy={p.actions.busy}
          onClearFilters={p.onClearFilters} onNewRecording={p.onNewRecording}
          onSelect={p.onSelectRow} onToggleSelect={p.sel.toggleOne} onRequestDelete={p.onRequestDeleteRow}
        />
      )}
    </>
  );
}

function MeetingsHeaderBar({
  hasFilter, count, onNewRecording,
}: {
  hasFilter: boolean; count: number; onNewRecording: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="type-title m-0 text-[var(--text)]">Reuniões</h1>
        <p className="m-0 text-xs text-[var(--text-muted)]">
          {hasFilter ? `${plural(count, "reunião encontrada", "reuniões encontradas")} com os filtros` : `${plural(count, "reunião guardada", "reuniões guardadas")} no banco local`}
        </p>
      </div>
      <Button variant="secondary" onClick={onNewRecording}><Plus className="h-4 w-4" /> Nova gravação</Button>
    </div>
  );
}

interface MeetingsPageProps {
  meetings: MeetingItem[]; people: PersonItem[]; series?: SeriesItem[];
  selectedId: number | null; initialSeekMs: number | null; playbackRate: number;
  onChangeRate: (r: number) => void; onSelectMeeting: (id: number | null, seekMs?: number | null) => void;
  onNewRecording: () => void; onRefresh: () => void;
}

function useMeetingsPageState(
  meetings: MeetingItem[],
  series: SeriesItem[],
  onSelectMeeting: (id: number | null, seekMs?: number | null) => void,
  onRefresh: () => void,
) {
  const [query, setQuery] = useState("");
  const [personId, setPersonId] = useState("");
  const [seriesId, setSeriesId] = useState("");
  const [period, setPeriod] = useState("all");
  const activeRecordingId = useRecording((s) => (s.active ? (s.meeting_id ?? null) : null));
  const effectiveSeriesId = seriesId && series.some((s) => String(s.id) === seriesId) ? seriesId : "";
  const { hasQuery, hasFilter, searchRes, filteredRes } = useMeetingsQueries(query, personId, effectiveSeriesId, period);
  const visibleMeetings = hasFilter ? (filteredRes.data?.meetings ?? []) : meetings;
  const groups = useMemo(() => formatMeetingRows(visibleMeetings), [visibleMeetings]);
  const onSelectRef = useRef(onSelectMeeting);
  onSelectRef.current = onSelectMeeting;
  const handleSelect = useCallback((id: number) => onSelectRef.current(id), []);
  const deleteTriggerRef = useRef<() => void>(() => {});
  const [modalOpenFlag, setModalOpenFlag] = useState(false);
  const sel = useMeetingsSelection(visibleMeetings, activeRecordingId, hasQuery, modalOpenFlag, () => deleteTriggerRef.current());
  const actions = useMeetingsBulkActions(onRefresh, sel.clearSelection, sel.retainFailedIds);
  deleteTriggerRef.current = () => actions.openDeleteConfirm(sel.selectedMeetings, false);
  useEffect(() => { setModalOpenFlag(Boolean(actions.confirmTarget)); }, [actions.confirmTarget]);
  const requestDeleteRow = useCallback((m: MeetingItem) => actions.openDeleteConfirm([m], true), [actions.openDeleteConfirm]);
  const clearFilters = useCallback(() => { setPersonId(""); setSeriesId(""); setPeriod("all"); }, []);
  return {
    query, setQuery, personId, setPersonId, effectiveSeriesId, setSeriesId, period, setPeriod,
    activeRecordingId, hasQuery, hasFilter, searchRes, filteredRes, visibleMeetings, groups,
    handleSelect, sel, actions, requestDeleteRow, clearFilters,
  };
}

// Página de listagem, busca, exclusão rápida e ações em massa de reuniões (F6.3, F6.11, F6.15, U-231, U-232)
export function MeetingsPage({
  meetings, people, series = [], selectedId, initialSeekMs, playbackRate, onChangeRate, onSelectMeeting, onNewRecording, onRefresh,
}: MeetingsPageProps) {
  const st = useMeetingsPageState(meetings, series, onSelectMeeting, onRefresh);

  if (selectedId !== null) {
    return (
      <MeetingDetailView
        meetingId={selectedId} people={people} series={series} playbackRate={playbackRate} onChangeRate={onChangeRate} initialSeekMs={initialSeekMs}
        onBack={() => { onSelectMeeting(null); invalidate("meetings:"); onRefresh(); }}
        onDeleted={() => { onSelectMeeting(null); invalidate("meetings:"); onRefresh(); }}
      />
    );
  }

  const copy = buildConfirmCopy(st.actions.confirmTarget);
  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-4 p-4">
      <MeetingsHeaderBar hasFilter={st.hasFilter} count={st.visibleMeetings.length} onNewRecording={onNewRecording} />
      <MeetingsFiltersBar
        query={st.query} onQueryChange={st.setQuery} personId={st.personId} onPersonChange={st.setPersonId}
        seriesId={st.effectiveSeriesId} onSeriesChange={st.setSeriesId} period={st.period} onPeriodChange={st.setPeriod}
        people={people} series={series}
      />
      <MeetingsPageContent
        hasQuery={st.hasQuery} hasFilter={st.hasFilter} series={series} searchRes={st.searchRes} filteredRes={st.filteredRes}
        groups={st.groups} activeRecordingId={st.activeRecordingId} sel={st.sel} actions={st.actions}
        onSelectMeeting={onSelectMeeting} onSelectRow={st.handleSelect} onRequestDeleteRow={st.requestDeleteRow}
        onClearFilters={st.clearFilters} onNewRecording={onNewRecording}
      />
      <ConfirmActionModal
        open={Boolean(st.actions.confirmTarget)} title={copy.title} description={copy.description} note={copy.note}
        items={copy.items} confirmLabel={copy.confirmLabel} busy={st.actions.busy} error={st.actions.modalError}
        onConfirm={st.actions.confirmModal} onCancel={st.actions.closeConfirm}
      />
    </div>
  );
}
