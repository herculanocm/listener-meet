import { useState } from "react";
import { CheckCircle2, History } from "lucide-react";
import type { ActionProposalItem } from "../api/types";
import { formatActionError } from "../lib/actionError";
import { formatStamp } from "../lib/format";
import { Badge, Button, InlineError } from "./Primitives";

interface ProposalRowProps {
  proposal: ActionProposalItem;
  disabled: boolean;
  onAccept: () => void;
  onIgnore: () => void;
  onSeek: (ms: number) => void;
}

function ProposalRow({ proposal: p, disabled, onAccept, onIgnore, onSeek }: ProposalRowProps) {
  const acceptLabel = p.status === "descartada" ? "Marcar como descartada" : "Marcar como feita";
  const meta = [p.owner, p.meeting_title].filter(Boolean).join(" · ");
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 px-3 py-2.5">
      <div className="min-w-0 flex-1 space-y-1">
        <div className="text-sm font-medium text-[var(--text)]">
          {p.text}
          {meta && <span className="ml-1.5 text-xs font-normal text-[var(--text-muted)]">({meta})</span>}
        </div>
        <p className="m-0 text-xs text-[var(--text-secondary)]">{p.reason}</p>
        {!p.segments?.length && <p className="text-xs text-[var(--warning)]">Sem evidência válida. A confirmação será manual.</p>}
        {p.segments && p.segments.length > 0 && (
          <div className="flex flex-wrap gap-1.5 pt-0.5">
            {p.segments.map((seg) => (
              <button key={seg.segment_id} type="button" onClick={() => onSeek(seg.t_start_ms)}
                className="rounded-[4px] bg-[var(--accent-soft)] px-2 py-0.5 font-mono text-xs text-[var(--accent)] hover:underline cursor-pointer tabular-nums">
                [{formatStamp(seg.t_start_ms)}]
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        <Button size="sm" variant="primary" disabled={disabled} onClick={onAccept}>
          <CheckCircle2 className="h-4 w-4" /> {acceptLabel}
        </Button>
        <Button size="sm" variant="ghost" disabled={disabled} onClick={onIgnore}>Ignorar</Button>
      </div>
    </div>
  );
}

interface ActionProposalsBannerProps {
  proposals: ActionProposalItem[];
  onAccept: (proposal: ActionProposalItem) => Promise<void>;
  onIgnore: (proposal: ActionProposalItem) => Promise<void>;
  onSeek: (ms: number) => void;
}

// Faixa de propostas de reconciliação de ações com linhas divisórias e sem classes proibidas (F6.3, 1G, U-207)
export function ActionProposalsBanner({ proposals, onAccept, onIgnore, onSeek }: ActionProposalsBannerProps) {
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState("");
  if (proposals.length === 0) return null;

  const run = async (id: number, fn: () => Promise<void>) => {
    setBusyId(id);
    setError("");
    try { await fn(); }
    catch (e) { setError(formatActionError("atualizar a ação", e)); }
    finally { setBusyId(null); }
  };

  return (
    <div className="space-y-2.5 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--warning-bg)] p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--warning)]">
          <History className="h-4 w-4" />
          <span>Ações anteriores possivelmente concluídas</span>
        </div>
        <Badge tone="warning">{proposals.length}</Badge>
      </div>
      {error && <InlineError message={error} />}
      <div className="divide-y divide-[var(--border)] overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)]">
        {proposals.map((p) => (
          <ProposalRow key={p.action_id} proposal={p} disabled={busyId === p.action_id}
            onAccept={() => void run(p.action_id, () => onAccept(p))}
            onIgnore={() => void run(p.action_id, () => onIgnore(p))}
            onSeek={onSeek} />
        ))}
      </div>
    </div>
  );
}
