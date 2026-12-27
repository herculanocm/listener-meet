import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api } from "../api/client";
import type { ModelKey, ProductivityMeeting, ProductivityReport } from "../api/types";
import { Button, Card, InlineError, Skeleton } from "../components/Primitives";
import { formatDate, formatDuration, formatUsd, plural } from "../lib/format";

type Open = (id: number) => void;
type Filters = { from: string; to: string; series_id: string; model: string };
type Catalog = Pick<ProductivityReport, "series" | "options">;
type Origins = { byId: Map<number, ProductivityMeeting>; open: Open };
const initial: Filters = { from: "", to: "", series_id: "", model: "" };
const field = "mt-1 block h-8 w-full min-w-0 rounded border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-[var(--text)]";
const note = "type-caption text-[var(--text-muted)]";
const labels = { decided: "Com decisão", missing: "Sem ata", unavailable: "Decisões sem dados", empty: "Ata sem decisão" };
const modelKey = ({ provider, model }: ModelKey) => new URLSearchParams({ provider, model }).toString();
const number = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2 });

function useReport(filters: Filters) {
  const [catalog, setCatalog] = useState<Catalog>({ series: [], options: [] });
  const [sequence, setSequence] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: ProductivityReport; error?: string }>();
  const { model, ...rest } = filters;
  const query = new URLSearchParams(model);
  for (const [name, value] of Object.entries(rest)) if (value) query.set(name, value);
  const params = query.toString();
  const key = sequence + "?" + params;
  const invalid = Boolean(filters.from && filters.to && filters.from > filters.to);

  useEffect(() => {
    if (invalid) return;
    const controller = new AbortController();
    const { signal } = controller;
    api.get<ProductivityReport>(`/api/costs/productivity?${params}`, { signal }).then((data) => {
      if (signal.aborted) return;
      setCatalog({ series: data.series, options: data.options });
      setResult({ key, data });
    }).catch((err) => {
      if (!signal.aborted) setResult({ key, error: err instanceof Error ? err.message : "Erro ao consultar indicadores." });
    });
    return () => controller.abort();
  }, [key, params, invalid]);
  return { catalog, invalid, result: result?.key === key ? result : undefined, refresh: () => setSequence((n) => n + 1) };
}

function FilterBar({ value, change, catalog }: { value: Filters; change: (filters: Filters) => void; catalog: Catalog }) {
  const bind = (name: keyof Filters) => ({
    className: field, value: value[name], name,
    onChange: (event: React.ChangeEvent<HTMLSelectElement | HTMLInputElement>) => change({ ...value, [name]: event.target.value }),
  });
  return (
    <div className="flex flex-wrap items-end gap-3 text-xs text-[var(--text-secondary)]">
      <label className="min-w-0 flex-[1_1_160px]">Série ou projeto
        <select {...bind("series_id")}>
          <option value="">Todas as séries</option>
          {value.series_id && !catalog.series.some((s) => String(s.id) === value.series_id) &&
            <option value={value.series_id}>Série indisponível</option>}
          {catalog.series.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
      </label>
      <label className="min-w-0 flex-[1_1_144px]">De<input type="date" {...bind("from")} /></label>
      <label className="min-w-0 flex-[1_1_144px]">Até<input type="date" {...bind("to")} /></label>
      <label className="min-w-0 flex-[1_1_200px]">Provedor e modelo
        <select {...bind("model")}>
          <option value="">Todos os modelos</option>
          {value.model && !catalog.options.some((m) => modelKey(m) === value.model) &&
            <option value={value.model}>Modelo indisponível</option>}
          {catalog.options.map((m) => <option key={modelKey(m)} value={modelKey(m)}>{m.provider} · {m.model}</option>)}
        </select>
      </label>
      <Button variant="ghost" onClick={() => change(initial)}>Limpar filtros</Button>
    </div>
  );
}

function Sources({ ids, origins }: { ids: number[]; origins: Origins }) {
  const [limit, setLimit] = useState(0);
  if (!ids.length) return null;
  return (
    <details onToggle={(e) => setLimit(e.currentTarget.open ? 30 : 0)} className="mt-1 text-xs">
      <summary className="cursor-pointer text-[var(--accent)]">{plural(ids.length, "reunião", "reuniões")}</summary>
      {ids.slice(0, limit).map((id) => {
        const m = origins.byId.get(id)!;
        return (
          <button key={id} data-origin={id} onClick={() => origins.open(id)}
            className="block w-full cursor-pointer rounded px-2 py-1.5 text-left break-words hover:bg-[var(--bg-hover)]">
            <span className="font-medium">{m.title}</span>
            <span className="block text-[var(--text-muted)]">{formatDate(m.started_at)} · {m.series_name || "Sem série"} · {labels[m.minutes]}</span>
          </button>
        );
      })}
      {limit > 0 && limit < ids.length && <Button size="sm" onClick={() => setLimit(limit + 30)}>Mostrar mais</Button>}
    </details>
  );
}

function rate(part: number, total: number) {
  return total ? `${number.format(100 * part / total)}% (${part} de ${total})` : "Sem amostra";
}

function Metric({ label, value, detail }: { label: string; value: string | number; detail: string }) {
  return (
    <div className="rounded-lg border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4">
      <div className="text-sm text-[var(--text-secondary)]">{label}</div>
      <div className="my-1 text-xl font-semibold tabular-nums">{value}</div>
      <div className={note}>{detail}</div>
    </div>
  );
}

function resolution(days: number | null) {
  if (days == null) return "Sem dados";
  if (days > 0 && days < 1 / 1440) return "Menos de 1 min";
  if (days < 1) return formatDuration(Math.round(days * 86400000));
  return days === 1 ? "1 dia" : `${number.format(days)} dias`;
}

function Overview({ data }: { data: ProductivityReport }) {
  const { meetings, actions, projects } = data;
  const count = (type: ProductivityMeeting["minutes"]) => meetings.filter((m) => m.minutes === type).length;
  const known = count("empty") + count("decided");
  const measured = projects.reduce((n, p) => n + p.measured, 0);
  const duration = projects.reduce((n, p) => n + (p.duration_ms ?? 0), 0);
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,190px),1fr))] gap-3">
      <Metric label="Tempo em reuniões" value={measured ? formatDuration(duration) : "Sem duração"}
        detail={`${measured} de ${meetings.length} com duração`} />
      <Metric label="Atas sem decisão" value={known ? `${count("empty")} de ${known}` : "Sem dados"}
        detail={`${count("missing")} sem ata · ${count("unavailable")} sem dados de decisão`} />
      <Metric label="Ações pendentes" value={actions.pending} detail={`${actions.done} concluídas nas atas vigentes`} />
      <Metric label="Resolução média" value={resolution(actions.mean_days)}
        detail={`Da criação à baixa · ${actions.measured} de ${actions.done} concluídas`} />
    </div>
  );
}

function Quality({ data }: { data: ProductivityReport }) {
  const { voices, proposals } = data;
  return (
    <Card title="Revisão de vozes e sugestões" subtitle="A amostra revisada pode não representar todas as vozes.">
      <div className="space-y-2 text-sm tabular-nums">
        <p>Vozes confirmadas · {voices.reviewed} de {voices.total}</p>
        <p>Acerto entre candidatos verificados · {rate(voices.matched, voices.verified)}</p>
        <p>Identidades sugeridas pela IA e aceitas · {rate(voices.accepted, voices.suggested)}</p>
        <p>Propostas de ação aceitas · {rate(proposals.accepted, proposals.decided)}</p>
        <p className={note}>Só entram sugestões com resposta registrada. Aceites antigos de ações podem estar ausentes.</p>
      </div>
    </Card>
  );
}

function Models({ data, origins }: { data: ProductivityReport; origins: Origins }) {
  return (
    <Card title="Custos e edições por modelo" subtitle="Chamadas com preço conhecido e resumos vigentes com edição humana.">
      {!data.models.length && <p className={note}>Sem chamadas ou resumos neste período.</p>}
      <div className="divide-y divide-[var(--border)] text-sm">
        {data.models.map((m) => (
          <div key={modelKey(m)} className="py-2 break-words">
            <div className="flex flex-wrap justify-between gap-2 font-semibold">
              <span>{m.provider || "Provedor desconhecido"} · {m.model || "Sem modelo"}</span>
              <span>{m.cost_usd == null ? "Sem custo medido" : formatUsd(m.cost_usd)}</span>
            </div>
            <p>{m.calls} chamadas · {m.unpriced} sem preço · {m.unlinked} sem reunião</p>
            <p>Resumos editados · {m.edited} de {m.summaries}</p>
            <Sources ids={m.meetings} origins={origins} />
          </div>
        ))}
      </div>
    </Card>
  );
}

function Results({ data, open }: { data: ProductivityReport; open: Open }) {
  const origins = { byId: new Map(data.meetings.map((m) => [m.id, m])), open };
  if (!data.meetings.length && !data.models.length) return <p role="status">Nenhuma reunião ou chamada com esses filtros.</p>;
  return (
    <div className="space-y-3" data-testid="productivity-results">
      {data.meetings.length ? <Overview data={data} /> : <p>Nenhuma reunião. Há chamadas sem vínculo neste período.</p>}
      <div className="grid gap-3 lg:grid-cols-2">
        <Card title="Tempo por projeto" subtitle="Abra a contagem para consultar as reuniões de origem.">
          {data.projects.map((p) => (
            <div key={p.meetings[0]} className="mb-3 text-sm break-words">
              <strong>{p.series_name || "Sem série"}</strong> · {p.duration_ms == null ? "Sem duração" : formatDuration(p.duration_ms)}
              <span className={note}> · {p.measured} de {p.meetings.length} com duração</span>
              <Sources ids={p.meetings} origins={origins} />
            </div>
          ))}
        </Card>
        <Models data={data} origins={origins} />
        <Card title="Temas recorrentes" subtitle="Decisões, pontos em aberto e próximos passos com texto repetido na mesma série.">
          {!data.topics.length && <p className={note}>Nenhum texto repetido entre reuniões.</p>}
          {data.topics.map((topic, i) => (
            <div key={i} className="mb-3 text-sm break-words">
              <strong>{topic.series_name}</strong> · {topic.text}
              <Sources ids={topic.meetings} origins={origins} />
            </div>
          ))}
        </Card>
        <Quality data={data} />
      </div>
    </div>
  );
}

export default function ProductivityPanel({ open }: { open: Open }) {
  const [filters, setFilters] = useState(initial);
  const { result, catalog, refresh, invalid } = useReport(filters);
  return (
    <section className="space-y-3 text-[var(--text)]" aria-label="Produtividade">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="type-title">Produtividade e qualidade</h1>
        <Button onClick={refresh}><RefreshCw className="h-4 w-4" /> Atualizar</Button>
      </div>
      <FilterBar value={filters} change={(next) => { setFilters(next); refresh(); }} catalog={catalog} />
      <p className={note}>
        Datas locais de início, inclusive. Chamadas sem reunião entram pela data da chamada só com “Todas as séries”.
        O modelo seleciona reuniões com chamadas ou resumos atuais dele e filtra os custos e as edições.
      </p>
      {invalid ? <InlineError message="A data inicial deve ser anterior ou igual à final." />
        : result?.error ? <InlineError message={result.error} onRetry={refresh} />
        : result?.data ? <Results key={result.key} data={result.data} open={open} />
        : <div role="status" aria-label="Calculando indicadores"><Skeleton lines={4} /></div>}
    </section>
  );
}
