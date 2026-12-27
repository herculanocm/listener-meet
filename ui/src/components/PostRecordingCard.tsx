import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ExternalLink, Sparkles, X } from "lucide-react";
import { api } from "../api/client";
import type { RecordingSummary } from "../api/types";
import { formatActionError } from "../lib/actionError";
import { formatSeconds, plural } from "../lib/format";
import { Badge, Button } from "./Primitives";

function PostRecordingHeader({ summary, onDismiss }: { summary: RecordingSummary; onDismiss: () => void }) {
  return (
    <div className="flex items-start justify-between gap-2">
      <div className="flex min-w-0 items-start gap-2.5">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] bg-[var(--success-bg)] text-[var(--success)]">
          <CheckCircle2 className="h-4 w-4" />
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--success)]">Gravação salva</span>
            {summary.markers > 0 && <Badge tone="warning">{plural(summary.markers, "marcador", "marcadores")}</Badge>}
          </div>
          <div className="truncate text-sm leading-5 font-semibold text-[var(--text)]">{summary.title}</div>
          <div className="text-xs leading-4 text-[var(--text-muted)] tabular-nums">
            Duração: {formatSeconds(summary.duration_ms / 1000)}
          </div>
        </div>
      </div>
      <button type="button" onClick={onDismiss} title="Fechar" className="rounded-[4px] p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer">
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}

function PostRecordingBody({ summary, feedback, error }: { summary: RecordingSummary; feedback: string; error: string }) {
  return (
    <>
      {summary.warnings.length > 0 && (
        <div className="mt-2 rounded-[4px] bg-[var(--warning-bg)] px-2.5 py-1.5 text-xs leading-4 text-[var(--warning)]">
          {summary.warnings[0]}
        </div>
      )}
      {summary.has_llm_key === false && (
        <p className="mt-2 mb-0 text-xs leading-4 text-[var(--text-muted)]">
          Configure uma chave de IA em Configurações para gerar a ata automaticamente.
        </p>
      )}
      {summary.has_llm_key !== false && (
        <p className="mt-2 mb-0 text-xs text-[var(--text-secondary)]">Para incluir telas, abra a reunião e confira a prévia em Resumo &amp; Ata.</p>
      )}
      {error && <p role="alert" className="mt-2 mb-0 text-xs leading-4 font-medium text-[var(--danger-text)]">{error}</p>}
      {feedback && <p className="mt-2 mb-0 text-xs leading-4 font-medium text-[var(--accent)]">{feedback}</p>}
    </>
  );
}

export function PostRecordingCard({ summary, onOpen, onDismiss, compact = false }: {
  summary: RecordingSummary;
  onOpen: (meetingId: number) => void;
  onDismiss: () => void;
  compact?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState("");
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    setBusy(false); setFeedback(""); setError("");
    return () => { if (timerRef.current != null) window.clearTimeout(timerRef.current); };
  }, [summary.meeting_id]);

  const requestMinutes = async () => {
    setBusy(true); setFeedback(""); setError("");
    try {
      const res = await api.post<{ outcome: string; refused?: string }>(`/api/meetings/${summary.meeting_id}/generate`,
        { species: "minutes", mode: "names", include_screen: false });
      if (res.refused) { setError(res.refused); setBusy(false); return; }
      setFeedback("Ata sem telas agendada para quando as vozes tiverem nome.");
      timerRef.current = window.setTimeout(onDismiss, 1600);
    } catch (e) { setError(formatActionError("agendar a ata", e)); setBusy(false); }
  };

  const shellClass = compact
    ? "rounded-[8px] border border-[var(--stroke-card)] bg-[var(--overlay-bg)] p-3.5 shadow-[var(--shadow-overlay)]"
    : "rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-sm)]";

  return (
    <div className={shellClass}>
      <PostRecordingHeader summary={summary} onDismiss={onDismiss} />
      <PostRecordingBody summary={summary} feedback={feedback} error={error} />
      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        <Button size="sm" variant="primary" disabled={busy || summary.has_llm_key === false} onClick={() => void requestMinutes()}>
          <Sparkles className="h-3.5 w-3.5" /> Agendar ata sem telas
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onDismiss}>Só transcrever</Button>
        <Button size="sm" variant="secondary" onClick={() => onOpen(summary.meeting_id)}>
          <ExternalLink className="h-3.5 w-3.5" /> Abrir
        </Button>
      </div>
    </div>
  );
}
