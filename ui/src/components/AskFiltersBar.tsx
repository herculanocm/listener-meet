import type { PersonItem, SeriesItem } from "../api/types";
import { Button } from "./Primitives";
import { SeriesSelect } from "./SeriesSelect";

// Barra compacta de filtros de Série e Pessoa em Perguntar à base (F6.11, U-225; extraída para manter AskBasePage <= 360 L)
export function AskFiltersBar({
  series,
  people,
  seriesId,
  personId,
  onChangeSeries,
  onChangePerson,
}: {
  series: SeriesItem[];
  people: PersonItem[];
  seriesId: string;
  personId: string;
  onChangeSeries: (v: string) => void;
  onChangePerson: (v: string) => void;
}) {
  if (series.length === 0 && people.length === 0) return null;
  const hasFilter = Boolean(seriesId || personId);

  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-[var(--border)] bg-[var(--bg-surface)] px-4 py-2">
      <span className="text-xs font-medium text-[var(--text-muted)]">Escopo:</span>
      {series.length > 0 && (
        <SeriesSelect
          value={seriesId} onChange={onChangeSeries} series={series}
          emptyLabel="Todas as séries" testId="ask-series-filter" ariaLabel="Filtrar perguntas por série"
          className="h-7 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2 text-xs text-[var(--text)]"
        />
      )}
      {people.length > 0 && (
        <select
          value={personId} onChange={(e) => onChangePerson(e.target.value)}
          data-testid="ask-person-filter" aria-label="Filtrar perguntas por pessoa"
          className="h-7 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2 text-xs text-[var(--text)]"
        >
          <option value="">Todas as pessoas</option>
          {people.map((p) => (
            <option key={p.id} value={String(p.id)}>{p.name} {p.is_me ? "(você)" : ""}</option>
          ))}
        </select>
      )}
      {hasFilter && (
        <Button size="sm" variant="ghost" onClick={() => { onChangeSeries(""); onChangePerson(""); }}>
          Limpar
        </Button>
      )}
    </div>
  );
}
