import { memo } from "react";
import { Monitor, Trash2 } from "lucide-react";
import type { MeetingItem } from "../../api/types";
import { Badge } from "../../components/Primitives";

export const STATUS_TONE: Record<string, "neutral" | "info" | "warning" | "success" | "danger"> = {
  gravando: "danger", pausada: "warning", gravada: "info", processada: "neutral", revisada: "success", interrompida: "danger",
};

export interface FormattedMeeting {
  item: MeetingItem;
  formattedDate: string;
  formattedDuration: string;
  formattedCost: string;
  pendingLabel: string;
  avatars: { raw: string; label: string; color: string }[];
  extraCount: number;
}

interface MeetingListRowProps {
  row: FormattedMeeting;
  selectable: boolean;
  selected: boolean;
  hasAnySelection: boolean;
  busy: boolean;
  onOpen: (id: number) => void;
  onToggleSelect: (id: number, shiftKey: boolean) => void;
  onRequestDelete: (m: MeetingItem) => void;
}

function MeetingRowAvatars({ avatars, extraCount }: Pick<FormattedMeeting, "avatars" | "extraCount">) {
  if (avatars.length === 0) return null;
  return (
    <div className="hidden shrink-0 items-center -space-x-1.5 sm:flex">
      {avatars.map((a) => (
        <span key={a.raw} title={a.raw} style={{ background: a.color }}
          className="flex h-7 w-7 items-center justify-center rounded-full border-2 border-[var(--bg-surface)] text-xs font-semibold text-[var(--on-speaker)]">
          {a.label}
        </span>
      ))}
      {extraCount > 0 && (
        <span className="flex h-7 w-7 items-center justify-center rounded-full border-2 border-[var(--bg-surface)] bg-[var(--bg-subtle)] text-xs font-medium text-[var(--text-muted)]">
          +{extraCount}
        </span>
      )}
    </div>
  );
}

function MeetingRowOpenButton({ row, onOpen }: { row: FormattedMeeting; onOpen: (id: number) => void }) {
  const m = row.item;
  return (
    <button type="button" onClick={() => onOpen(m.id)} className="flex min-w-0 flex-1 items-center justify-between gap-3 text-left cursor-pointer">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2 text-sm leading-5 font-medium text-[var(--text)]">
          <span className="truncate font-semibold text-[var(--text)]">{m.title}</span>
          {m.series_name && <Badge tone="accent">{m.series_name}</Badge>}
          <Badge tone={STATUS_TONE[m.status] || "neutral"} className={m.status === "processada" ? "text-[var(--status-done)]" : ""}>
            {m.status}
          </Badge>
          {row.pendingLabel && <Badge tone="warning">{row.pendingLabel}</Badge>}
          {m.has_screen && <Badge tone="info"><Monitor className="h-4 w-4" /> Tela</Badge>}
        </div>
        <div className="mt-0.5 space-y-0.5">
          {m.pre_summary && <p className="m-0 truncate text-xs text-[var(--text-secondary)]">{m.pre_summary}</p>}
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
            <span>{row.formattedDate}</span><span>·</span><span className="tabular-nums">{row.formattedDuration}</span>
            {row.formattedCost && <><span>·</span><span className="tabular-nums">{row.formattedCost}</span></>}
          </div>
        </div>
      </div>
      <MeetingRowAvatars avatars={row.avatars} extraCount={row.extraCount} />
    </button>
  );
}

// Linha de reunião com irmãos separados (checkbox | botão abrir | botão lixeira) para HTML válido (F6.15, U-207, U-231)
export const MeetingListRow = memo(function MeetingListRow({
  row, selectable, selected, hasAnySelection, busy, onOpen, onToggleSelect, onRequestDelete,
}: MeetingListRowProps) {
  const m = row.item;
  const trashVis = !selectable
    ? "opacity-30 cursor-not-allowed"
    : hasAnySelection ? "opacity-75 hover:opacity-100"
      : "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100";

  return (
    <div data-meeting-row={m.id} data-selected={selected ? "true" : "false"}
      className={`group flex w-full items-center gap-2 border-b border-[var(--border)] px-3 py-2.5 transition-colors last:border-b-0 ${
        selected ? "bg-[var(--bg-selected)]" : "bg-transparent hover:bg-[var(--bg-hover)]"
      }`}>
      <label className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[4px] hover:bg-[var(--bg-subtle)] cursor-pointer">
        <input type="checkbox" checked={selected} disabled={!selectable || busy}
          aria-label={`Selecionar ${m.title}`} title={selectable ? `Selecionar ${m.title}` : "Pare a gravação antes de selecionar"}
          onChange={() => {}} onClick={(e) => { e.stopPropagation(); onToggleSelect(m.id, e.shiftKey); }}
          className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:cursor-not-allowed" />
      </label>
      <MeetingRowOpenButton row={row} onOpen={onOpen} />
      <button type="button" data-testid={`delete-meeting-${m.id}`} disabled={!selectable || busy}
        title={selectable ? "Excluir reunião" : "Pare a gravação antes de excluir"} aria-label={`Excluir ${m.title}`}
        onClick={(e) => { e.stopPropagation(); onRequestDelete(m); }}
        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-[4px] text-[var(--text-muted)] transition-opacity hover:bg-[var(--danger-bg)] hover:text-[var(--danger-text)] cursor-pointer ${trashVis}`}>
        <Trash2 className="h-4 w-4" />
      </button>
    </div>
  );
});
