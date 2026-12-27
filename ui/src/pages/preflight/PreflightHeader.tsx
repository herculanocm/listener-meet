import type { PresetItem, RecordingSummary } from "../../api/types";
import { Button } from "../../components/Primitives";
import { formatSeconds } from "../../lib/format";

function LastSummaryBanner({
  summary,
  onOpenMeeting,
}: {
  summary: RecordingSummary;
  onOpenMeeting: (id: number) => void;
}) {
  return (
    <div className={`flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[var(--stroke-card)] px-4 py-3 text-sm leading-5 ${
      summary.capture_failed ? "bg-[var(--danger-bg)]" : "bg-[var(--success-bg)]"
    }`}>
      <div className="min-w-0">
        {summary.capture_failed
          ? <span className="font-semibold text-[var(--danger-text)]">Gravação interrompida · </span>
          : <span className="font-semibold text-[var(--success)]">Gravação salva · </span>}
        <span className="text-[var(--text)]">{summary.title}</span>
        <span className="ml-2 text-xs leading-4 text-[var(--text-secondary)] tabular-nums">
          ({formatSeconds(summary.duration_ms / 1000)})
        </span>
      </div>
      <Button size="sm" variant="secondary" onClick={() => onOpenMeeting(summary.meeting_id)}>
        Abrir reunião
      </Button>
    </div>
  );
}

// F6.3 (1I.3, U-210): cabeçalho do Pré-voo e faixa da última gravação sem botão primário duplicado
export function PreflightHeader({
  presets,
  lastSummary,
  onApplyPreset,
  onOpenMeeting,
}: {
  presets: PresetItem[];
  lastSummary?: RecordingSummary | null;
  onApplyPreset: (p: PresetItem) => void;
  onOpenMeeting: (id: number) => void;
}) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="type-title text-[var(--text)]">Antes de gravar</h1>
          <p className="text-xs leading-4 text-[var(--text-muted)]">
            Escolha o microfone, o app ou saída de áudio e detalhes opcionais para melhorar a transcrição e a ata.
          </p>
        </div>
        {presets.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            {presets.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => onApplyPreset(p)}
                className="rounded-full border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-3 py-1 text-xs leading-4 font-medium text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)] cursor-pointer"
              >
                {p.name}
              </button>
            ))}
          </div>
        )}
      </div>
      {lastSummary && <LastSummaryBanner summary={lastSummary} onOpenMeeting={onOpenMeeting} />}
    </div>
  );
}
