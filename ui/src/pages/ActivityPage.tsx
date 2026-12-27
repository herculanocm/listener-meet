import { lazy, Suspense, useEffect, useState } from "react";
import { Activity, DollarSign, Pause, Play, RefreshCw, RotateCcw, XCircle } from "lucide-react";
import { api, onEvent } from "../api/client";
import type { CostsSnapshot, QueueJob, QueueSnapshot } from "../api/types";
import { Badge, Button, Card, EmptyState, InlineError, Skeleton } from "../components/Primitives";
import { formatDate, formatUsd, plural } from "../lib/format";
import { invalidate, useResource } from "../lib/useResource";

interface ProgressPatch {
  step?: string;
  step_label?: string;
  progress?: number;
}

const JOB_TONE: Record<string, "neutral" | "info" | "warning" | "success" | "danger"> = {
  pendente: "neutral",
  rodando: "info",
  pausado: "warning",
  concluído: "success",
  erro: "danger",
  cancelado: "neutral",
};

const STEP_LABELS: Record<string, string> = {
  download: "baixando modelo…", waiting: "espera a gravação", diarize: "separando vozes",
  embed: "extraindo vozes", match: "casando perfis", transcribe_r: "transcrevendo a reunião",
  transcribe_l: "transcrevendo o microfone", segments: "montando as falas",
  identify: "IA: identidade por contexto", minutes: "IA: ata", executive: "IA: resumo executivo",
  pre_summary: "IA: pré-resumo", title: "IA: título", revise: "IA: transcrição revisada",
  test: "IA: teste de conexão", index_text: "índice: trechos", index_vectors: "índice: vetores",
};

function mergeQueueProgress(base: QueueSnapshot, patches: Record<number, ProgressPatch>): QueueSnapshot {
  if (Object.keys(patches).length === 0) return base;
  return {
    ...base,
    jobs: base.jobs.map((j) => {
      const patch = patches[j.id];
      if (!patch) return j;
      const step = patch.step ?? j.step;
      return { ...j, step, step_label: patch.step_label ?? STEP_LABELS[step] ?? j.step_label, progress: patch.progress ?? j.progress };
    }),
  };
}

function useActivityData(initialQueue: QueueSnapshot) {
  const [patches, setPatches] = useState<Record<number, ProgressPatch>>({});
  const queueRes = useResource<QueueSnapshot>("activity:queue", (signal) => api.get<QueueSnapshot>("/api/queue", { signal }));
  const costsRes = useResource<CostsSnapshot>("activity:costs", (signal) => api.get<CostsSnapshot>("/api/costs", { signal }));

  useEffect(() => { setPatches({}); }, [queueRes.data]);

  useEffect(() => {
    const offChanged = onEvent("queue.changed", () => invalidate("activity:"));
    const offResync = onEvent("resync", () => invalidate("activity:"));
    // Contrato 5 (1J.1): queue.progress aplica patch em memória sem disparar GET
    const offProgress = onEvent("queue.progress", (data) => {
      const list = Array.isArray(data.jobs) ? data.jobs : [];
      if (list.length === 0) return;
      setPatches((prev) => {
        const next = { ...prev };
        for (const item of list as Array<Record<string, unknown>>) {
          const id = Number(item.id);
          if (!Number.isFinite(id)) continue;
          next[id] = {
            step: typeof item.step === "string" ? item.step : undefined,
            step_label: typeof item.step_label === "string" ? item.step_label : undefined,
            progress: typeof item.progress === "number" ? item.progress : undefined,
          };
        }
        return next;
      });
    });
    return () => { offChanged(); offResync(); offProgress(); };
  }, []);

  return {
    queue: mergeQueueProgress(queueRes.data ?? initialQueue, patches),
    queueError: queueRes.error, reloadQueue: queueRes.reload,
    costs: costsRes.data ?? null, costsLoading: costsRes.loading,
    costsError: costsRes.error, reloadCosts: costsRes.reload,
  };
}

interface CostsSummaryProps {
  costs: CostsSnapshot | null;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
}

function CostsSummaryRow({ costs, loading, error, onRetry }: CostsSummaryProps) {
  if (error) return <InlineError message={error.message} onRetry={onRetry} />;
  if (loading && !costs) {
    return (
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <Card title="Custo acumulado (IA)"><Skeleton lines={2} /></Card>
        <Card title="Por provedor"><Skeleton lines={2} /></Card>
        <Card title="Últimos meses"><Skeleton lines={2} /></Card>
      </div>
    );
  }
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
      <Card title="Custo acumulado (IA)" action={<DollarSign className="h-4 w-4 text-[var(--accent)]" />}>
        <div className="type-display text-[var(--text)] tabular-nums">{formatUsd(costs?.total_usd || 0)}</div>
        <p className="type-caption mt-1 text-[var(--text-muted)]">Soma de todas as chamadas registradas no SQLite</p>
      </Card>
      <Card title="Por provedor">
        {costs && costs.by_provider.length > 0 ? (
          <div className="space-y-1.5 text-xs">
            {costs.by_provider.map((p) => (
              <div key={p.provider} className="flex items-center justify-between">
                <span className="font-medium capitalize text-[var(--text)]">{p.provider}</span>
                <span className="text-[var(--text-secondary)] tabular-nums">{formatUsd(p.cost_usd)} · {plural(p.calls, "chamada", "chamadas")}</span>
              </div>
            ))}
          </div>
        ) : <p className="text-xs text-[var(--text-muted)]">Nenhuma chamada registrada ainda.</p>}
      </Card>
      <Card title="Últimos meses">
        {costs && costs.by_month.length > 0 ? (
          <div className="space-y-1.5 text-xs">
            {costs.by_month.slice(0, 4).map((m) => (
              <div key={m.month} className="flex items-center justify-between">
                <span className="font-mono text-[var(--text)]">{m.month}</span>
                <span className="text-[var(--text-secondary)] tabular-nums">{formatUsd(m.cost_usd)} ({m.calls})</span>
              </div>
            ))}
          </div>
        ) : <p className="text-xs text-[var(--text-muted)]">Sem histórico mensal.</p>}
      </Card>
    </div>
  );
}

interface QueueJobRowProps {
  job: QueueJob;
  onOpenMeeting: (meetingId: number) => void;
  onKick: () => void;
  onCancel: (id: number) => void;
  onRetry: (id: number) => void;
}

function QueueJobRow({ job, onOpenMeeting, onKick, onCancel, onRetry }: QueueJobRowProps) {
  const pct = job.status === "concluído" ? 100 : Math.round((job.progress || 0) * 100);
  const active = job.status === "pendente" || job.status === "rodando" || job.status === "pausado";
  const cancelling = active && Boolean(job.cancel_requested);
  const canRetry = job.status === "erro" || job.status === "cancelado";

  return (
    <tr className="hover:bg-[var(--bg-hover)]" data-testid={`queue-job-row-${job.id}`}>
      <td className="py-2.5 pr-3">
        <button type="button" onClick={() => onOpenMeeting(job.meeting_id)} className="font-medium text-[var(--text)] hover:text-[var(--accent)] cursor-pointer">
          {job.meeting_title}
        </button>
        {job.error && <div className="mt-0.5 text-xs text-[var(--danger-text)]">{job.error}</div>}
      </td>
      <td className="py-2.5 pr-3 text-[var(--text-secondary)]">{job.kind_label}</td>
      <td className="py-2.5 pr-3">
        {cancelling
          ? <span data-testid={`job-cancelling-${job.id}`}><Badge tone="warning">cancelando…</Badge></span>
          : <Badge tone={JOB_TONE[job.status] || "neutral"}>{job.status}</Badge>}
      </td>
      <td className="py-2.5 pr-3 text-[var(--text-secondary)]">{job.step_label || "—"}</td>
      <td className="py-2.5 pr-3">
        <div className="flex items-center gap-2">
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--bg-subtle)]">
            <div className="h-full rounded-full bg-[var(--accent)]" style={{ width: `${pct}%` }} />
          </div>
          <span className="w-8 text-right tabular-nums text-[var(--text-muted)]">{pct}%</span>
        </div>
      </td>
      <td className="py-2.5 pr-3 text-[var(--text-muted)] tabular-nums">{formatDate(job.created_at)}</td>
      <td className="py-2.5 text-right">
        <div className="flex items-center justify-end gap-1">
          {job.status === "pendente" && !cancelling && <Button size="sm" variant="ghost" onClick={onKick}><Play className="h-4 w-4 text-[var(--accent)]" /> Iniciar</Button>}
          {active && (
            <Button size="sm" variant="ghost" disabled={cancelling} data-testid={`job-cancel-btn-${job.id}`} onClick={() => onCancel(job.id)}>
              <XCircle className="h-4 w-4 text-[var(--danger-text)]" /> {cancelling ? "Cancelando…" : "Cancelar"}
            </Button>
          )}
          {canRetry && <Button size="sm" variant="ghost" data-testid={`job-retry-btn-${job.id}`} onClick={() => onRetry(job.id)}><RotateCcw className="h-4 w-4" /> Tentar de novo</Button>}
        </div>
      </td>
    </tr>
  );
}

interface QueueCardProps {
  queue: QueueSnapshot;
  error: Error | null;
  onReload: () => void;
  onOpenMeeting: (meetingId: number) => void;
  onKick: () => void;
  onCancel: (id: number) => void;
  onRetry: (id: number) => void;
}

function QueueCard({ queue, error, onReload, onOpenMeeting, onKick, onCancel, onRetry }: QueueCardProps) {
  const activeText = plural(queue.active_count, "item ativo", "itens ativos");
  const subtitle = queue.index_active_count > 0
    ? `${activeText} · ${plural(queue.index_active_count, "reunião indexando", "reuniões indexando")}`
    : activeText;

  return (
    <Card title="Fila de processamento" subtitle={subtitle}>
      {error && <InlineError message={error.message} onRetry={onReload} className="mb-3" />}
      {queue.jobs.length === 0 ? (
        <EmptyState icon={<Activity className="h-4 w-4" />} title="Fila vazia" description="Quando você encerra uma gravação ou pede uma ata, o progresso aparece aqui em tempo real." />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-[var(--border)] text-[var(--text-muted)]">
                <th className="py-2 pr-3 font-medium">Reunião</th>
                <th className="py-2 pr-3 font-medium">Tipo</th>
                <th className="py-2 pr-3 font-medium">Estado</th>
                <th className="py-2 pr-3 font-medium">Etapa</th>
                <th className="w-36 py-2 pr-3 font-medium">Progresso</th>
                <th className="py-2 pr-3 font-medium">Enviado</th>
                <th className="py-2 text-right font-medium">Ações</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border)]">
              {queue.jobs.map((j) => <QueueJobRow key={j.id} job={j} onOpenMeeting={onOpenMeeting} onKick={onKick} onCancel={onCancel} onRetry={onRetry} />)}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function ActivityHeader({
  pausedManual,
  onKick,
  onTogglePause,
  onRefresh,
}: {
  pausedManual: boolean;
  onKick: () => void;
  onTogglePause: () => void;
  onRefresh: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="type-title text-[var(--text)]">Atividade, Fila &amp; Custos</h1>
        <p className="type-caption text-[var(--text-muted)]">
          Acompanhe o processamento local das gravações, tarefas de IA e gastos acumulados.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" onClick={onKick}><Play className="h-4 w-4" /> Processar fila agora</Button>
        <Button onClick={onTogglePause}>
          {pausedManual ? <Play className="h-4 w-4" /> : <Pause className="h-4 w-4" />}
          {pausedManual ? "Retomar fila" : "Pausar fila"}
        </Button>
        <Button variant="ghost" onClick={onRefresh}><RefreshCw className="h-4 w-4" /> Atualizar</Button>
      </div>
    </div>
  );
}

async function execQueueOp(
  fn: () => Promise<unknown>,
  fallback: string,
  onRefresh: () => void,
  setError: (msg: string) => void,
): Promise<void> {
  setError("");
  try {
    await fn();
    invalidate("activity:");
    onRefresh();
  } catch (e) {
    setError(e instanceof Error ? e.message : fallback);
  }
}

// Atividade, Fila & Custos sem polling de 3 s, reagindo a queue.changed e queue.progress em memória (F6.3, 1J.1, U-213, U-214)
interface ActivityProps {
  queue: QueueSnapshot;
  onOpenMeeting: (meetingId: number) => void;
  onRefresh: () => void;
}

const ProductivityPanel = lazy(() => import("./ProductivityPanel"));

export function ActivityPage(props: ActivityProps) {
  const [personal, setPersonal] = useState(false);
  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-4 p-4">
      <div className="flex flex-wrap gap-2" role="group" aria-label="Atividade">
        <Button variant={personal ? "secondary" : "primary"} aria-pressed={!personal} onClick={() => setPersonal(false)}>
          Fila e custos
        </Button>
        <Button variant={personal ? "primary" : "secondary"} aria-pressed={personal} onClick={() => setPersonal(true)}>
          Produtividade
        </Button>
      </div>
      {personal ? (
        <Suspense fallback={<Skeleton lines={4} />}><ProductivityPanel open={props.onOpenMeeting} /></Suspense>
      ) : <QueueView {...props} />}
    </div>
  );
}

function QueueView({ queue, onOpenMeeting, onRefresh }: ActivityProps) {
  const [actionError, setActionError] = useState("");
  const st = useActivityData(queue);
  const op = (fn: () => Promise<unknown>, msg: string) => void execQueueOp(fn, msg, onRefresh, setActionError);

  return (
    <div className="space-y-4">
      <ActivityHeader
        pausedManual={st.queue.paused_manual}
        onKick={() => op(() => api.post("/api/queue/kick"), "Erro ao iniciar fila")}
        onTogglePause={() => op(() => api.post(st.queue.paused_manual ? "/api/queue/resume" : "/api/queue/pause"), "Erro ao alterar fila")}
        onRefresh={() => { invalidate("activity:"); onRefresh(); }}
      />
      {actionError && <InlineError message={actionError} />}
      <CostsSummaryRow costs={st.costs} loading={st.costsLoading} error={st.costsError} onRetry={st.reloadCosts} />
      <QueueCard
        queue={st.queue}
        error={st.queueError}
        onReload={st.reloadQueue}
        onOpenMeeting={onOpenMeeting}
        onKick={() => op(() => api.post("/api/queue/kick"), "Erro ao iniciar tarefa")}
        onCancel={(id) => op(() => api.post(`/api/queue/${id}/cancel`), "Erro ao cancelar tarefa")}
        onRetry={(id) => op(() => api.post(`/api/queue/${id}/retry`), "Erro ao reenviar tarefa")}
      />
      <details className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-muted)]">
        <summary className="cursor-pointer font-medium text-[var(--text-secondary)]">Avançado</summary>
        <p className="mt-1.5 mb-0 leading-4">
          O processamento local usa diarização pyannote e transcrição Whisper no serviço em segundo plano, com atualização via eventos em tempo real.
        </p>
      </details>
    </div>
  );
}
