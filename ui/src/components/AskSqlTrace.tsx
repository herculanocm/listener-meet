import { Database } from "lucide-react";
import type { ChatMessageRow } from "../api/types";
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

// Exibição do rastro SQL ("Ver dados", U-097) e aviso lexical em Perguntar à base (extraído para manter AskBasePage <= 360 L)
export function SqlTraceSection({ message, sqlResult, onInspect }: {
  message: ChatMessageRow; sqlResult: SqlResultState | null;
  onInspect: (key: string, sql: string, params?: unknown[], traceFiltros?: TraceFiltros) => void;
}) {
  const { queries, rodadas } = extractSqlQueries(message);
  const lexicalOnly = rodadas.some((r) => (r.itens || []).some((item) => item.tipo === "busca" && item.status === "ok" && item.hibrida === false));
  if (queries.length === 0 && !lexicalOnly) return null;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        {lexicalOnly && <Badge tone="warning">Busca só por palavras</Badge>}
        {queries.map(({ item, ri, ii }) => {
          const key = `${message.id}-${ri}-${ii}`;
          return (
            <Button key={key} size="sm" variant="ghost" onClick={() => onInspect(key, item.sql!, item.params, message.trace?.filtros)}>
              <Database className="h-3.5 w-3.5" /> Ver dados ({plural(item.linhas ?? 0, "linha", "linhas")})
            </Button>
          );
        })}
      </div>
      {sqlResult && sqlResult.key.startsWith(`${message.id}-`) && <SqlResultTable sqlResult={sqlResult} />}
    </div>
  );
}
