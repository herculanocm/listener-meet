// F6.25, U-249. Cada grupo aparece uma vez e mantém o acesso às suas origens.
import { useState } from "react";
import { CheckSquare, ExternalLink } from "lucide-react";
import type { ActionRadar, PersonItem, RadarGroup, RadarOrigin, RadarSource, RadarTag, SeriesItem } from "../api/types";
import { Badge, Button, EmptyState, InlineError, Skeleton } from "../components/Primitives";
import { SeriesSelect } from "../components/SeriesSelect";
import { formatShortDate, formatStamp, plural, relativeDue } from "../lib/format";
import { type RadarCommand, useRadar } from "./actions/useRadar";

type Filter = "all" | RadarTag;
type OpenMeeting = (meetingId: number, seekMs?: number | null) => void;
interface Controls {
  open: OpenMeeting;
  run: (origin: RadarOrigin, command: RadarCommand) => void;
  busy: boolean;
}

const categories: Record<Filter, string> = {
  all: "Todos", mine: "Minhas ações", waiting: "Aguardando", others: "De terceiros",
  unassigned: "Sem dono confirmado", decisions: "Decisões sem dono",
  overdue: "Atrasadas", repeated: "Recorrentes", renegotiated: "Prazos renegociados", proposals: "Propostas",
};
const selectCss = "h-8 max-w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text)]";

function RadarFilters({ counts, selected, select }: {
  counts: ActionRadar["counts"]; selected: Filter; select: (tag: Filter) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filtrar compromissos">
      {(Object.keys(categories) as Filter[]).map((tag) => (
        <Button key={tag} variant={tag === selected ? "primary" : "secondary"}
          data-testid={`radar-${tag}`} aria-pressed={selected === tag} onClick={() => select(tag)}>
          {categories[tag]}
          <span className="font-semibold tabular-nums">{counts[tag]}</span>
        </Button>
      ))}
    </div>
  );
}

function SourceLink({ source, open }: { source: RadarSource; open: OpenMeeting }) {
  return (
    <Button size="sm" variant="ghost" onClick={() => open(source.meeting_id, source.t_ms)}
      title={source.meeting_title} data-meeting-id={source.meeting_id}>
      <ExternalLink className="h-3.5 w-3.5" />
      {source.t_ms == null ? "Abrir reunião" : `Abrir fala · ${formatStamp(source.t_ms)}`}
    </Button>
  );
}

function Proposals({ item, controls }: { item: RadarOrigin; controls: Controls }) {
  return item.proposals.map((p) => (
    <div key={p.version} className="flex flex-wrap items-center gap-2 rounded-md bg-[var(--warning-bg)] p-2.5 text-xs leading-5">
      <div className="min-w-0 flex-1 basis-48 break-words">
        <strong>{p.status === "feita" ? "Proposta de conclusão" : "Proposta de descarte"}</strong>
        <p>{p.reason}</p>
        <span className="text-[var(--text-secondary)]">{p.meeting_title} · {formatShortDate(p.started_at)}</span>
      </div>
      <SourceLink source={p} open={controls.open} />
      <Button size="sm" variant="secondary" disabled={controls.busy} data-testid="radar-accept" onClick={() => controls.run(item, p)}>
        {p.status === "feita" ? "Confirmar conclusão" : "Confirmar descarte"}
      </Button>
    </div>
  ));
}

function Origin({ item, controls, overdue }: {
  item: RadarOrigin; controls: Controls; overdue: boolean;
}) {
  const owner = item.is_me ? "Você" : item.owner_person_id ? item.owner : item.owner ? `${item.owner} (sem vínculo)` : "Sem dono";
  return (
    <div className="space-y-2" data-origin={item.key}>
      <div className="flex flex-wrap items-center gap-2.5">
        {item.id != null && (
          <input type="checkbox" checked={false} disabled={controls.busy} aria-label={`Concluir ação: ${item.text} · ${item.meeting_title}`}
            onChange={() => controls.run(item, "done")} className="h-4 w-4 cursor-pointer accent-[var(--accent)]" />
        )}
        <div className="min-w-0 flex-1 basis-52 break-words">
          <p className="text-sm font-medium leading-5">{item.text}</p>
          <p className="mt-0.5 text-xs leading-4 text-[var(--text-secondary)]">
            {[item.id == null ? "Decisão sem dono" : owner, item.meeting_title, item.series_name, formatShortDate(item.started_at)].filter(Boolean).join(" · ")}
          </p>
        </div>
        {item.id != null && (
          <span className={`text-xs tabular-nums ${overdue ? "text-[var(--danger-text)]" : "text-[var(--text-secondary)]"}`}>
            {item.uncertain ? "Prazo incerto" : formatShortDate(item.due)}
            {overdue && <> · atrasada <span>{relativeDue(item.due)}</span></>}
          </span>
        )}
        {item.owner_person_id != null && !item.is_me && (
          <Button size="sm" variant={item.awaiting ? "secondary" : "ghost"} aria-pressed={item.awaiting}
            data-testid="radar-wait" disabled={controls.busy} onClick={() => controls.run(item, "wait")}>
            {item.awaiting ? "Deixar de aguardar" : "Aguardar entrega"}
          </Button>
        )}
        <SourceLink source={item} open={controls.open} />
      </div>
      <Proposals item={item} controls={controls} />
    </div>
  );
}

function Commitment({ group, controls }: { group: RadarGroup; controls: Controls }) {
  const [current, ...past] = group.origins;
  return (
    <article className="space-y-2 border-b border-[var(--border)] px-4 py-3 last:border-0" data-testid="radar-group">
      <div className="flex flex-wrap gap-1.5">
        <Badge tone={group.tags[0] === "waiting" || group.tags[0] === "mine" ? "accent" : "neutral"}>{categories[group.tags[0]]}</Badge>
        {group.meetings > 1 && <Badge>{plural(group.meetings, "reunião", "reuniões")}</Badge>}
        {group.tags.includes("renegotiated") && <Badge tone="info">Prazo renegociado</Badge>}
      </div>
      <Origin item={current} controls={controls} overdue={group.tags.includes("overdue")} />
      {past.length > 0 && (
        <div className="space-y-3 border-l-2 border-[var(--border)] pl-3">
          <p className="text-xs font-medium text-[var(--text-muted)]">Origens anteriores</p>
          {past.map((item) => <Origin key={item.key} item={item} controls={controls} overdue={false} />)}
        </div>
      )}
    </article>
  );
}

function RadarResults({ query, open, onChanged, selected, select }: {
  query: string; open: OpenMeeting; onChanged: () => void; selected: Filter; select: (tag: Filter) => void;
}) {
  const { data, busy, run, error, retry } = useRadar(query, onChanged);
  const groups = data?.groups.filter((g) => selected === "all" || g.tags.includes(selected)) ?? [];
  return (
    <>
      {error && <InlineError message={error} onRetry={retry} />}
      {!data && !error && <Skeleton lines={5} />}
      {data && <RadarFilters counts={data.counts} selected={selected} select={select} />}
      {data && !groups.length && (
        <EmptyState icon={<CheckSquare className="h-4 w-4" />} title={data.counts.all ? "Nenhum compromisso neste filtro" : "Nenhuma ação aberta"}
          description="Altere os filtros para consultar outros compromissos." />
      )}
      {groups.length > 0 && (
        <div className="overflow-hidden rounded-lg border border-[var(--stroke-card)] bg-[var(--bg-surface)]">
          {groups.map((g) => <Commitment key={g.origins[0].key} group={g} controls={{ open, run, busy }} />)}
        </div>
      )}
    </>
  );
}

export function ActionsPage({ people, series = [], onOpenMeeting, onChanged }: {
  people: PersonItem[]; series?: SeriesItem[]; onOpenMeeting: OpenMeeting; onChanged: () => void;
}) {
  const [person, setPerson] = useState("");
  const [project, setProject] = useState("");
  const [period, setPeriod] = useState("all");
  const [selected, select] = useState<Filter>("all");
  const personId = people.some((p) => String(p.id) === person) ? person : "";
  const seriesId = series.some((s) => String(s.id) === project) ? project : "";
  const params = new URLSearchParams({ period });
  if (personId) params.set("person_id", personId);
  if (seriesId) params.set("series_id", seriesId);
  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-4 p-4">
      <div>
        <h1 className="type-title text-[var(--text)]">Radar de compromissos</h1>
        <p className="type-caption text-[var(--text-muted)]">Para acompanhar uma ação de outra pessoa, selecione “Aguardar entrega”.</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {series.length > 0 && (
          <SeriesSelect value={seriesId} onChange={setProject} series={series} className={selectCss}
            emptyLabel="Todas as séries" testId="actions-series-filter" ariaLabel="Filtrar ações por série" />
        )}
        <select value={personId} onChange={(e) => setPerson(e.target.value)} className={selectCss} aria-label="Filtrar ações por responsável">
          <option value="">Todos os responsáveis</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.name} {p.is_me ? "(você)" : ""}</option>)}
        </select>
        <select value={period} onChange={(e) => setPeriod(e.target.value)} className={selectCss} aria-label="Período das reuniões">
          <option value="all">Todas as datas</option>
          {[7, 30, 90].map((n) => <option key={n} value={`${n}d`}>Reuniões dos últimos {n} dias</option>)}
        </select>
      </div>
      <RadarResults key={params.toString()} query={params.toString()} selected={selected} select={select} open={onOpenMeeting} onChanged={onChanged} />
    </div>
  );
}
