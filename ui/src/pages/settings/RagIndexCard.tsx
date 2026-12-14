import { useEffect, useState } from "react";
import { Database, RefreshCw, Sparkles } from "lucide-react";
import { api, onEvent } from "../../api/client";
import type { RagIndexStatus } from "../../api/types";
import { Badge, Button, Card, InlineError, Skeleton } from "../../components/Primitives";
import { formatActionError } from "../../lib/actionError";
import { plural } from "../../lib/format";
import { invalidate, useResource } from "../../lib/useResource";

function RagMetricsGrid({ status }: { status: RagIndexStatus }) {
  const activeJobs = status.jobs.pending + status.jobs.running;
  const queueLabel = activeJobs > 0
    ? `${plural(activeJobs, "job na fila", "jobs na fila")}`
    : "Em dia";
  return (
    <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
      <div className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)] p-3">
        <div className="text-[var(--text-muted)]">Reuniões indexadas</div>
        <div className="mt-1 text-sm font-semibold tabular-nums text-[var(--text)]" data-testid="rag-indexed-count">
          {status.indexed_meetings} de {status.eligible_meetings}
        </div>
      </div>
      <div className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)] p-3">
        <div className="text-[var(--text-muted)]">Trechos &amp; vetores</div>
        <div className="mt-1 text-sm font-semibold tabular-nums text-[var(--text)]">
          {status.chunks} trechos · {status.vectors} vetores
        </div>
      </div>
      <div className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)] p-3">
        <div className="text-[var(--text-muted)]">Fila de indexação</div>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-sm font-semibold text-[var(--text)]">
          <span>{queueLabel}</span>
          {status.deferred_meetings > 0 && <Badge tone="warning">{status.deferred_meetings} adiada(s)</Badge>}
          {status.jobs.errors > 0 && <Badge tone="danger">{status.jobs.errors} erro(s)</Badge>}
        </div>
      </div>
    </div>
  );
}

function useRagIndexActions(onFlash: (msg: string) => void) {
  const res = useResource<RagIndexStatus>(
    "settings:rag:status",
    (signal) => api.get<RagIndexStatus>("/api/rag/status", { signal }),
  );
  const [busy, setBusy] = useState<"" | "complete" | "reindex">("");
  const [err, setErr] = useState("");

  useEffect(() => {
    const offQ = onEvent("queue.changed", () => invalidate("settings:rag:status"));
    const offS = onEvent("settings.changed", () => invalidate("settings:rag:status"));
    const offM = onEvent("models.prepare", (d) => { if (!d.running) invalidate("settings:rag:status"); });
    const offR = onEvent("resync", () => invalidate("settings:rag:status"));
    return () => { offQ(); offS(); offM(); offR(); };
  }, []);

  const runAction = async (kind: "complete" | "reindex") => {
    setBusy(kind); setErr("");
    try {
      const out = await api.post<{ enqueued: number; status: RagIndexStatus }>(`/api/rag/${kind}`, {});
      invalidate("settings:rag:status");
      res.reload();
      const prefix = kind === "complete" ? "Completar índice" : "Reindexar tudo";
      onFlash(`${prefix}: ${plural(out.enqueued, "reunião enfileirada", "reuniões enfileiradas")}`);
    } catch (e) {
      setErr(formatActionError(kind === "complete" ? "completar o índice" : "reindexar a base", e));
    } finally {
      setBusy("");
    }
  };

  return { res, busy, err, runAction };
}

export function RagIndexCard({ onFlash }: { onFlash: (msg: string) => void }) {
  const { res, busy, err, runAction } = useRagIndexActions(onFlash);
  const st = res.data;
  const badge = st
    ? (st.ready
        ? <Badge tone="success">{st.model_key || "Vetores ativos"}</Badge>
        : <Badge tone="warning">Somente texto (FTS5)</Badge>)
    : null;

  return (
    <div data-testid="rag-index-card">
      <Card
        title="Índice da busca"
        subtitle="Cobertura textual (FTS5) e vetorial semântica nas reuniões processadas"
        action={<div className="flex items-center gap-2">{badge}<Database className="h-4 w-4 text-[var(--accent)]" /></div>}
      >
        {res.error && <InlineError message={res.error.message} onRetry={res.reload} className="mb-3" />}
        {err && <InlineError message={err} className="mb-3" />}
        {!st ? <Skeleton lines={3} /> : (
          <div className="space-y-3">
            <RagMetricsGrid status={st} />
            <div data-testid="rag-index-estimate" className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2 text-xs leading-4 text-[var(--text-secondary)]">
              {st.estimate.text}{!st.ready && st.reason ? ` · ${st.reason}` : ""}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="primary" disabled={busy !== ""} data-testid="rag-complete-btn" onClick={() => void runAction("complete")}>
                <Sparkles className="h-3.5 w-3.5" /> {busy === "complete" ? "Enfileirando…" : "Completar índice"}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy !== ""} data-testid="rag-reindex-btn" onClick={() => void runAction("reindex")}>
                <RefreshCw className="h-3.5 w-3.5" /> {busy === "reindex" ? "Reindexando…" : "Reindexar tudo"}
              </Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
