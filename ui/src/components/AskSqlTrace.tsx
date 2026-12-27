import { Database } from "lucide-react";
import type { AskCoverage, ChatMessageRow } from "../api/types";
import { plural } from "../lib/format";
import { Badge, Button } from "./Primitives";

export type TraceFiltros = NonNullable<ChatMessageRow["trace"]>["filtros"];
export interface SqlResultState { key: string; columns: string[]; rows: unknown[][]; error?: string | null; }

function extractSqlQueries(m: ChatMessageRow) {
  const rodadas = m.trace?.rodadas || [];
  const fromRodadas = rodadas.flatMap((r, ri) =>
    (r.itens || []).map((item, ii) => ({ item, ri, ii })).filter(({ item }) => item.tipo === "consulta" && item.sql && item.status === "ok"),
  );
  if (fromRodadas.length > 0) return { queries: fromRodadas, rodadas };
  const legacy = (m.trace?.rounds || []).flatMap((r, ri) =>
    (r.queries || []).map((q, qi) => ({ item: { sql: q.sql, params: q.params, linhas: q.rows }, ri, ii: qi })),
  );
  return { queries: legacy, rodadas };
}

function SqlResultTable({ sqlResult }: { sqlResult: SqlResultState }) {
  return (
    <div className="overflow-x-auto rounded-[8px] border border-[var(--border)] bg-[var(--bg-app)] p-2">
      {sqlResult.error ? (
        <p className="m-0 text-xs leading-4 text-[var(--danger-text)]">{sqlResult.error}</p>
      ) : (
        <table className="w-full text-left text-xs leading-4">
          <thead>
            <tr className="border-b border-[var(--border)] text-[var(--text-muted)]">
              {sqlResult.columns.map((col) => <th key={col} className="px-2 py-1 font-medium">{col}</th>)}
            </tr>
          </thead>
          <tbody>
            {sqlResult.rows.slice(0, 30).map((row, rIdx) => (
              <tr key={rIdx} className="border-b border-[var(--border)]">
                {row.map((cell, cIdx) => <td key={cIdx} className="px-2 py-1 text-[var(--text-secondary)]">{String(cell ?? "")}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function modeText(c: AskCoverage) {
  if (c.modo === "sem_consulta") return "Sem consulta concluída";
  const modes = [];
  if (c.sql) modes.push("SQL");
  if (c.modo === "hibrida") modes.push("Busca híbrida");
  if (c.busca_lexical) modes.push("Busca só por palavras");
  return modes.join(" · ");
}

function gapText(c: AskCoverage) {
  const gaps = [];
  if (c.transcritas < c.escopo) gaps.push(`${c.escopo - c.transcritas} sem transcrição`);
  if (c.em_fila) gaps.push(`${c.em_fila} na fila de indexação`);
  if (c.modo === "hibrida" || c.modo === "palavras") {
    if (c.indexadas < c.escopo) gaps.push(`${c.escopo - c.indexadas} sem texto indexado`);
    if (c.indexadas > c.com_vetores) gaps.push(`${c.indexadas - c.com_vetores} com texto e sem vetores`);
    if (c.vetores_parciais) gaps.push(`${c.vetores_parciais} com vetores incompletos`);
    if (c.busca_lexical) gaps.push(c.modo === "hibrida" ? "Parte das buscas usou só palavras" : "Busca por sentido indisponível");
  }
  return gaps.join(" · ");
}

function CoverageSummary({ data: c }: { data: AskCoverage }) {
  return (
    <div className="space-y-1 text-xs leading-4 text-[var(--text-secondary)]" data-testid="ask-coverage">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={c.parcial ? "warning" : "neutral"}>{c.parcial ? "Cobertura parcial" : "Cobertura"}</Badge>
        <span>{modeText(c)}</span>
      </div>
      <p className="m-0">
        {c.escopo
          ? `${plural(c.escopo, "reunião", "reuniões")} no recorte · ${c.citadas} ${c.citadas === 1 ? "citada" : "citadas"}`
          : "Nenhuma reunião no recorte da pergunta."}
      </p>
      {c.parcial && <p className="m-0">{gapText(c)}</p>}
    </div>
  );
}

function CoverageDetails({ data: c, filters }: { data: AskCoverage; filters: TraceFiltros }) {
  const counts = [
    ["No recorte", c.escopo], ["Transcritas", c.transcritas], ["Com texto indexado", c.indexadas],
    ["Com vetores", c.com_vetores], ["Na fila de indexação", c.em_fila], ["Citadas", c.citadas],
  ] as const;
  return (
    <div className="space-y-2 text-xs leading-4 text-[var(--text-secondary)]">
      <p className="m-0">Dados da época da pergunta. Uma reunião disponível pode não ter sido lida por inteiro.</p>
      {filters?.texto && <p className="m-0 break-words">Filtros da pergunta · {filters.texto}</p>}
      <dl className="m-0 grid grid-cols-2 gap-x-4 gap-y-2 rounded-[8px] bg-[var(--bg-app)] p-3 sm:grid-cols-3">
        {counts.map(([label, n]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd className="m-0 text-sm font-semibold tabular-nums text-[var(--text)]">{n}</dd>
          </div>
        ))}
      </dl>
      <p className="m-0 break-all">{c.modelo_vetores ? `Modelo de vetores · ${c.modelo_vetores}` : "Sem modelo de vetores ativo."}</p>
      <p className="m-0">Cada reunião conta uma vez por categoria. Basta um trecho com vetor. Só entram citações com destino válido.</p>
    </div>
  );
}

export function SqlTraceSection({ message, sqlResult, onInspect }: {
  message: ChatMessageRow; sqlResult: SqlResultState | null;
  onInspect: (key: string, sql: string, params?: unknown[], traceFiltros?: TraceFiltros) => void;
}) {
  const { queries, rodadas } = extractSqlQueries(message);
  const lexicalOnly = rodadas.some((r) => (r.itens || []).some((item) => item.tipo === "busca" && item.status === "ok" && item.hibrida === false));
  const data = message.trace?.cobertura;

  const replay = (
    <div className="space-y-2">
      {data && queries.length > 0 && (
        <p className="m-0 text-xs text-[var(--text-muted)]">Repetir uma consulta SQL mostra os dados atuais com os filtros da pergunta.</p>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        {!data && lexicalOnly && <Badge tone="warning">Busca só por palavras</Badge>}
        {queries.map(({ item, ri, ii }) => {
          const key = `${message.id}-${ri}-${ii}`;
          return (
            <Button key={key} size="sm" variant="ghost" onClick={() => onInspect(key, item.sql!, item.params, message.trace?.filtros)}>
              <Database className="h-3.5 w-3.5" /> {data ? "Repetir consulta" : "Ver dados"} ({plural(item.linhas ?? 0, "linha", "linhas")})
            </Button>
          );
        })}
      </div>
      {sqlResult && sqlResult.key.startsWith(`${message.id}-`) && <SqlResultTable sqlResult={sqlResult} />}
    </div>
  );

  return (
    <div className="space-y-2">
      {data ? (
        <>
          <CoverageSummary data={data} />
          <details className="space-y-2" data-testid="ask-coverage-details">
            <summary className="cursor-pointer text-xs font-medium text-[var(--accent)]">Ver dados</summary>
            <CoverageDetails data={data} filters={message.trace?.filtros} />
            {queries.length > 0 && replay}
          </details>
        </>
      ) : (
        <>
          <p className="m-0 text-xs text-[var(--text-muted)]">Cobertura não registrada para esta resposta.</p>
          {(queries.length > 0 || lexicalOnly) && replay}
        </>
      )}
    </div>
  );
}
