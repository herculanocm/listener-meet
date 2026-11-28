import { useEffect, useState } from "react";
import { Activity, DollarSign, Pause, Play, RefreshCw, RotateCcw, XCircle } from "lucide-react";
import { api } from "../api/client";
import type { CostsSnapshot, QueueSnapshot } from "../api/types";
import { Badge, Button, Card, EmptyState } from "../components/Primitives";
import { formatDate, formatUsd } from "../lib/format";

const JOB_TONE: Record<string, "neutral" | "info" | "warning" | "success" | "danger"> = {
  pendente: "neutral",
  rodando: "info",
  pausado: "warning",
  concluído: "success",
  erro: "danger",
  cancelado: "neutral",
};

export function ActivityPage({
  queue,
  onOpenMeeting,
  onRefresh,
}: {
  queue: QueueSnapshot;
  onOpenMeeting: (meetingId: number) => void;
  onRefresh: () => void;
}) {
  const [costs, setCosts] = useState<CostsSnapshot | null>(null);

  const loadCosts = () => {
    api.get<CostsSnapshot>("/api/costs").then(setCosts).catch(() => {});
  };

  useEffect(() => {
    loadCosts();
    const t = window.setInterval(() => {
      onRefresh();
    }, 3000);
    return () => window.clearInterval(t);
  }, []);

  const togglePause = async () => {
    await api.post(queue.paused_manual ? "/api/queue/resume" : "/api/queue/pause");
    onRefresh();
  };

  const kickQueue = async () => {
    await api.post("/api/queue/kick");
    onRefresh();
  };

  return (
    <div className="w-full space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text)]">Atividade, Fila & Custos</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Acompanhe o processamento local (pyannote / Whisper), tarefas de IA e gastos acumulados.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="primary" onClick={kickQueue}>
            <Play className="h-4 w-4" /> Processar fila agora
          </Button>
          <Button onClick={togglePause}>
            {queue.paused_manual ? <Play className="h-4 w-4" /> : <Pause className="h-4 w-4" />}
            {queue.paused_manual ? "Retomar fila" : "Pausar fila"}
          </Button>
          <Button
            variant="ghost"
            onClick={() => {
              onRefresh();
              loadCosts();
            }}
          >
            <RefreshCw className="h-4 w-4" /> Atualizar
          </Button>
        </div>
      </div>

      {/* Resumo de custos (U-009) */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <Card title="Custo acumulado (IA)" action={<DollarSign className="h-4 w-4 text-[var(--accent)]" />}>
          <div className="text-2xl font-semibold text-[var(--text)] tabular-nums">{formatUsd(costs?.total_usd || 0)}</div>
          <p className="mt-1 text-xs text-[var(--text-muted)]">Soma de todas as chamadas registradas no SQLite</p>
        </Card>
        <Card title="Por provedor">
          {costs && costs.by_provider.length > 0 ? (
            <div className="space-y-1.5 text-xs">
              {costs.by_provider.map((p) => (
                <div key={p.provider} className="flex items-center justify-between">
                  <span className="font-medium capitalize text-[var(--text)]">{p.provider}</span>
                  <span className="text-[var(--text-secondary)] tabular-nums">
                    {formatUsd(p.cost_usd)} · {p.calls} chamadas
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-[var(--text-muted)]">Nenhuma chamada registrada ainda.</p>
          )}
        </Card>
        <Card title="Últimos meses">
          {costs && costs.by_month.length > 0 ? (
            <div className="space-y-1.5 text-xs">
              {costs.by_month.slice(0, 4).map((m) => (
                <div key={m.month} className="flex items-center justify-between">
                  <span className="font-mono text-[var(--text)]">{m.month}</span>
                  <span className="text-[var(--text-secondary)] tabular-nums">
                    {formatUsd(m.cost_usd)} ({m.calls})
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-[var(--text-muted)]">Sem histórico mensal.</p>
          )}
        </Card>
      </div>

      {/* Fila de processamento */}
      <Card
        title="Fila de processamento"
        subtitle={
          queue.index_active_count > 0
            ? `${queue.active_count} item(ns) ativo(s) · ${queue.index_active_count} reunião(ões) indexando`
            : `${queue.active_count} item(ns) ativo(s)`
        }
      >
        {queue.jobs.length === 0 ? (
          <EmptyState
            icon={<Activity className="h-5 w-5" />}
            title="Fila vazia"
            description="Quando você encerra uma gravação ou pede uma ata, o progresso aparece aqui em tempo real."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--border)] text-[var(--text-muted)]">
                  <th className="py-2 pr-3 font-medium">Reunião</th>
                  <th className="py-2 pr-3 font-medium">Tipo</th>
                  <th className="py-2 pr-3 font-medium">Estado</th>
                  <th className="py-2 pr-3 font-medium">Etapa</th>
                  <th className="py-2 pr-3 font-medium w-36">Progresso</th>
                  <th className="py-2 pr-3 font-medium">Enviado</th>
                  <th className="py-2 text-right font-medium">Ações</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border)]">
                {queue.jobs.map((j) => {
                  const pct = Math.round((j.progress || 0) * 100);
                  const active = j.status === "pendente" || j.status === "rodando" || j.status === "pausado";
                  const canRetry = j.status === "erro" || j.status === "cancelado";
                  return (
                    <tr key={j.id} className="hover:bg-[var(--bg-hover)]">
                      <td className="py-2.5 pr-3">
                        <button
                          type="button"
                          onClick={() => onOpenMeeting(j.meeting_id)}
                          className="font-medium text-[var(--text)] hover:text-[var(--accent)] cursor-pointer"
                        >
                          {j.meeting_title}
                        </button>
                        {j.error && <div className="mt-0.5 text-[11px] text-[var(--danger)]">{j.error}</div>}
                      </td>
                      <td className="py-2.5 pr-3 text-[var(--text-secondary)]">{j.kind_label}</td>
                      <td className="py-2.5 pr-3">
                        <Badge tone={JOB_TONE[j.status] || "neutral"}>{j.status}</Badge>
                      </td>
                      <td className="py-2.5 pr-3 text-[var(--text-secondary)]">{j.step_label || "—"}</td>
                      <td className="py-2.5 pr-3">
                        <div className="flex items-center gap-2">
                          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                            <div
                              className="h-full rounded-full bg-[var(--accent)]"
                              style={{ width: `${j.status === "concluído" ? 100 : pct}%` }}
                            />
                          </div>
                          <span className="w-8 text-right tabular-nums text-[var(--text-muted)]">
                            {j.status === "concluído" ? 100 : pct}%
                          </span>
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 text-[var(--text-muted)] tabular-nums">{formatDate(j.created_at)}</td>
                      <td className="py-2.5 text-right">
                        <div className="flex items-center justify-end gap-1">
                          {j.status === "pendente" && (
                            <Button size="sm" variant="ghost" onClick={kickQueue}>
                              <Play className="h-3.5 w-3.5 text-[var(--accent)]" /> Iniciar
                            </Button>
                          )}
                          {active && (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => api.post(`/api/queue/${j.id}/cancel`).then(onRefresh)}
                            >
                              <XCircle className="h-3.5 w-3.5 text-[var(--danger)]" /> Cancelar
                            </Button>
                          )}
                          {canRetry && (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => api.post(`/api/queue/${j.id}/retry`).then(onRefresh)}
                            >
                              <RotateCcw className="h-3.5 w-3.5" /> Tentar de novo
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
