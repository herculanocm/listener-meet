import { useEffect, useState } from "react";
import { CheckSquare, ExternalLink } from "lucide-react";
import { api, onEvent } from "../api/client";
import type { ActionItemRow, PersonItem, SeriesItem } from "../api/types";
import { Badge, Button, EmptyState, InlineError, ListRow, Skeleton } from "../components/Primitives";
import { SeriesSelect } from "../components/SeriesSelect";
import { formatShortDate, formatStamp, relativeDue } from "../lib/format";
import { invalidate, useResource } from "../lib/useResource";

function useActionsEventSync(): void {
  useEffect(() => {
    const offMeetings = onEvent("meetings.changed", () => invalidate("actions:"));
    const offPeople = onEvent("people.changed", () => invalidate("actions:"));
    const offSeries = onEvent("series.changed", () => invalidate("actions:"));
    const offResync = onEvent("resync", () => invalidate("actions:"));
    return () => { offMeetings(); offPeople(); offSeries(); offResync(); };
  }, []);
}

function ActionRow({
  action,
  onDone,
  onOpen,
}: {
  action: ActionItemRow;
  onDone: (id: number) => void;
  onOpen: (meetingId: number, seekMs?: number | null) => void;
}) {
  const owner = action.owner || action.owner_text || "Sem dono";
  const stamp = action.t_ms != null ? ` · [${formatStamp(action.t_ms)}]` : "";
  const seriesPart = action.series_name ? ` · ${action.series_name}` : "";

  return (
    <ListRow
      className="last:border-b-0"
      leading={
        <input
          type="checkbox"
          checked={false}
          aria-label={`Concluir ação: ${action.text}`}
          onChange={() => onDone(action.id)}
          className="h-4 w-4 accent-[var(--accent)] cursor-pointer"
        />
      }
      title={action.text}
      subtitle={`${owner} · ${action.meeting_title}${seriesPart}${stamp}`}
      meta={
        action.overdue ? (
          <span className="text-xs font-medium text-[var(--danger-text)] tabular-nums" title={formatShortDate(action.due)}>
            {relativeDue(action.due)}
          </span>
        ) : (
          <span className="text-xs text-[var(--text-muted)] tabular-nums">{formatShortDate(action.due)}</span>
        )
      }
      trailing={
        <Button size="sm" variant="ghost" onClick={() => onOpen(action.meeting_id, action.t_ms)}>
          <ExternalLink className="h-4 w-4" /> Abrir
        </Button>
      }
    />
  );
}

interface ActionGroupProps {
  title: string;
  items: ActionItemRow[];
  tone: "danger" | "neutral";
  onDone: (id: number) => void;
  onOpen: (meetingId: number, seekMs?: number | null) => void;
}

function ActionGroup({ title, items, tone, onDone, onOpen }: ActionGroupProps) {
  if (items.length === 0) return null;
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">{title}</h2>
        <Badge tone={tone}>{items.length}</Badge>
      </div>
      <div className="overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)]">
        {items.map((a) => <ActionRow key={a.id} action={a} onDone={onDone} onOpen={onOpen} />)}
      </div>
    </div>
  );
}

function ActionsHeader({
  people, series, personId, seriesId, onChangePerson, onChangeSeries,
}: {
  people: PersonItem[]; series: SeriesItem[]; personId: string; seriesId: string;
  onChangePerson: (id: string) => void; onChangeSeries: (id: string) => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="type-title text-[var(--text)]">Ações abertas</h1>
        <p className="type-caption text-[var(--text-muted)]">
          Todas as ações pendentes extraídas das atas vigentes, com atalho direto para a evidência em áudio.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {series.length > 0 && (
          <SeriesSelect
            value={seriesId} onChange={onChangeSeries} series={series}
            emptyLabel="Todas as séries" testId="actions-series-filter" ariaLabel="Filtrar ações por série"
          />
        )}
        <select
          value={personId}
          onChange={(e) => onChangePerson(e.target.value)}
          aria-label="Filtrar ações por responsável"
          className="h-8 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-3 text-xs text-[var(--text)]"
        >
          <option value="">Todos os responsáveis</option>
          {people.map((p) => (
            <option key={p.id} value={String(p.id)}>{p.name} {p.is_me ? "(você)" : ""}</option>
          ))}
        </select>
      </div>
    </div>
  );
}

// Ações abertas com ListRow, prazo relativo em --danger-text (U-211), Skeleton e InlineError (F6.3, 1J.2, U-207, U-213, F6.11)
export function ActionsPage({
  people,
  series = [],
  onOpenMeeting,
  onChanged,
}: {
  people: PersonItem[];
  series?: SeriesItem[];
  onOpenMeeting: (meetingId: number, seekMs?: number | null) => void;
  onChanged: () => void;
}) {
  const [personId, setPersonId] = useState("");
  const [seriesId, setSeriesId] = useState("");
  const [actionError, setActionError] = useState("");
  useActionsEventSync();
  const effectiveSeriesId = seriesId && series.some((s) => String(s.id) === seriesId) ? seriesId : "";

  const actionsRes = useResource<{ actions: ActionItemRow[] }>(
    `actions:open:${personId || "all"}:${effectiveSeriesId || "all"}`,
    (signal) => {
      const qs = new URLSearchParams();
      if (personId) qs.set("person_id", personId);
      if (effectiveSeriesId) qs.set("series_id", effectiveSeriesId);
      return api.get<{ actions: ActionItemRow[] }>(`/api/actions${qs.toString() ? `?${qs.toString()}` : ""}`, { signal });
    },
  );

  const markDone = async (id: number) => {
    setActionError("");
    try {
      await api.patch(`/api/actions/${id}`, { status: "feita" });
      invalidate("actions:");
      onChanged();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Erro ao concluir ação");
    }
  };

  const actions = actionsRes.data?.actions ?? [];
  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-4 p-4">
      <ActionsHeader
        people={people} series={series} personId={personId} seriesId={effectiveSeriesId}
        onChangePerson={setPersonId} onChangeSeries={setSeriesId}
      />
      {actionsRes.error && <InlineError message={actionsRes.error.message} onRetry={actionsRes.reload} />}
      {actionError && <InlineError message={actionError} />}
      {actionsRes.loading && !actionsRes.data ? (
        <Skeleton lines={5} />
      ) : actions.length === 0 ? (
        <EmptyState icon={<CheckSquare className="h-4 w-4" />} title="Nenhuma ação aberta" description="As ações criadas nas atas das reuniões aparecem aqui para acompanhamento." />
      ) : (
        <div className="space-y-6">
          <ActionGroup title="Atrasadas" items={actions.filter((a) => a.overdue)} tone="danger" onDone={(id) => void markDone(id)} onOpen={onOpenMeeting} />
          <ActionGroup title="Em aberto" items={actions.filter((a) => !a.overdue)} tone="neutral" onDone={(id) => void markDone(id)} onOpen={onOpenMeeting} />
        </div>
      )}
    </div>
  );
}
