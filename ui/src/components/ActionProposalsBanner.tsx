import { useState } from "react";
import { CheckCircle2, History } from "lucide-react";
import type { ActionProposalItem } from "../api/types";
import { formatStamp } from "../lib/format";
import { Badge, Button } from "./Primitives";

export function ActionProposalsBanner({
  proposals,
  onAccept,
  onIgnore,
  onSeek,
}: {
  proposals: ActionProposalItem[];
  onAccept: (proposal: ActionProposalItem) => Promise<void>;
  onIgnore: (proposal: ActionProposalItem) => Promise<void>;
  onSeek: (ms: number) => void;
}) {
  const [busyId, setBusyId] = useState<number | null>(null);

  if (proposals.length === 0) return null;

  const run = async (id: number, fn: () => Promise<void>) => {
    setBusyId(id);
    try {
      await fn();
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="rounded-xl border border-[var(--warning)]/40 bg-[var(--warning-bg)]/40 p-4">
      <div className="mb-2.5 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--text)]">
          <History className="h-3.5 w-3.5 text-[var(--warning)]" />
          <span>Ações anteriores possivelmente concluídas</span>
        </div>
        <Badge tone="warning">{proposals.length}</Badge>
      </div>

      <div className="space-y-2">
        {proposals.map((p) => {
          const disabled = busyId === p.action_id;
          const acceptLabel = p.status === "descartada" ? "Marcar como descartada" : "Marcar como feita";
          const meta = [p.owner, p.meeting_title].filter(Boolean).join(" · ");
          return (
            <div
              key={p.action_id}
              className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2.5"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="text-sm font-medium text-[var(--text)]">
                  {p.text}
                  {meta && <span className="ml-1.5 text-xs font-normal text-[var(--text-muted)]">({meta})</span>}
                </div>
                <p className="m-0 text-xs text-[var(--text-secondary)]">{p.reason}</p>
                {p.segments && p.segments.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 pt-0.5">
                    {p.segments.map((seg) => (
                      <button
                        key={seg.segment_id}
                        type="button"
                        onClick={() => onSeek(seg.t_start_ms)}
                        className="rounded bg-[var(--accent-soft)] px-2 py-0.5 font-mono text-[11px] text-[var(--accent)] hover:underline cursor-pointer tabular-nums"
                      >
                        [{formatStamp(seg.t_start_ms)}]
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                <Button size="sm" variant="primary" disabled={disabled} onClick={() => run(p.action_id, () => onAccept(p))}>
                  <CheckCircle2 className="h-3.5 w-3.5" /> {acceptLabel}
                </Button>
                <Button size="sm" variant="ghost" disabled={disabled} onClick={() => run(p.action_id, () => onIgnore(p))}>
                  Ignorar
                </Button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
