import { useEffect, useRef, useState } from "react";
import { ChevronDown, FolderInput, MonitorOff, RefreshCw, Trash2 } from "lucide-react";
import type { SeriesItem } from "../../api/types";
import { Button } from "../../components/Primitives";
import { plural } from "../../lib/format";

interface MeetingsBulkBarProps {
  selectedCount: number;
  selectableCount: number;
  allSelected: boolean;
  partiallySelected: boolean;
  screenCount: number;
  anyHasSeries: boolean;
  series: SeriesItem[];
  busy: boolean;
  onToggleSelectAll: () => void;
  onClear: () => void;
  onSetSeries: (seriesId: number | null) => void;
  onReprocess: () => void;
  onDeleteScreen: () => void;
  onRequestDelete: () => void;
}

function useMenuDismiss(
  open: boolean,
  boxRef: React.RefObject<HTMLDivElement | null>,
  onClose: () => void,
): void {
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [boxRef, onClose, open]);
}

function BulkActionsDropdown({
  series,
  anyHasSeries,
  screenCount,
  busy,
  onSetSeries,
  onReprocess,
  onDeleteScreen,
  onRequestDelete,
}: Pick<
  MeetingsBulkBarProps,
  "series" | "anyHasSeries" | "screenCount" | "busy" | "onSetSeries" | "onReprocess" | "onDeleteScreen" | "onRequestDelete"
>) {
  const [open, setOpen] = useState(false);
  const [showSeries, setShowSeries] = useState(false);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const closeAll = () => { setOpen(false); setShowSeries(false); };
  useMenuDismiss(open, boxRef, closeAll);

  const canSeries = series.length > 0 || anyHasSeries;
  const itemCls = "flex w-full items-center gap-2 rounded-[4px] px-2.5 py-2 text-left text-xs leading-4 text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer";

  return (
    <div ref={boxRef} className="relative">
      <Button
        size="sm"
        variant="secondary"
        disabled={busy}
        data-testid="bulk-actions-trigger"
        aria-expanded={open}
        onClick={() => { setOpen((v) => !v); setShowSeries(false); }}
      >
        Ações em massa <ChevronDown className="h-3.5 w-3.5" />
      </Button>
      {open && (
        <div className="absolute right-0 top-8 z-30 w-60 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] p-1 shadow-[var(--shadow-md)]">
          {canSeries && (
            <div>
              <button type="button" className={itemCls} onClick={() => setShowSeries((v) => !v)}>
                <FolderInput className="h-4 w-4 shrink-0" />
                <span className="flex-1">Mover para série…</span>
                <ChevronDown className={`h-3.5 w-3.5 transition-transform ${showSeries ? "rotate-180" : ""}`} />
              </button>
              {showSeries && (
                <div className="my-1 max-h-40 space-y-0.5 overflow-y-auto border-y border-[var(--border)] bg-[var(--bg-app)] py-1 pl-3 pr-1">
                  {anyHasSeries && (
                    <button type="button" className={itemCls} onClick={() => { closeAll(); onSetSeries(null); }}>
                      Remover da série
                    </button>
                  )}
                  {series.map((s) => (
                    <button key={s.id} type="button" className={itemCls} onClick={() => { closeAll(); onSetSeries(s.id); }}>
                      <span className="truncate">{s.name}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          <button type="button" className={itemCls} onClick={() => { closeAll(); onReprocess(); }}>
            <RefreshCw className="h-4 w-4 shrink-0" /> Reprocessar selecionadas
          </button>
          {screenCount > 0 && (
            <button type="button" className={itemCls} onClick={() => { closeAll(); onDeleteScreen(); }}>
              <MonitorOff className="h-4 w-4 shrink-0" /> Apagar gravação de tela ({screenCount})…
            </button>
          )}
          <div className="my-1 border-t border-[var(--border)]" />
          <button
            type="button"
            className="flex w-full items-center gap-2 rounded-[4px] px-2.5 py-2 text-left text-xs leading-4 text-[var(--danger-text)] hover:bg-[var(--danger-bg)] cursor-pointer"
            onClick={() => { closeAll(); onRequestDelete(); }}
          >
            <Trash2 className="h-4 w-4 shrink-0" /> Excluir reuniões…
          </button>
        </div>
      )}
    </div>
  );
}

// Barra contextual de seleção múltipla com combo "Ações em massa" e exclusão rápida (F6.15, U-231)
export function MeetingsBulkBar(p: MeetingsBulkBarProps) {
  const masterRef = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (masterRef.current) masterRef.current.indeterminate = p.partiallySelected;
  }, [p.partiallySelected]);

  if (p.selectedCount === 0) return null;

  return (
    <div data-testid="meetings-bulk-bar"
      className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--accent-soft)] px-3 py-2 text-xs text-[var(--text)]">
      <div className="flex flex-wrap items-center gap-2.5">
        <label className="flex items-center gap-2 font-medium cursor-pointer">
          <input ref={masterRef} type="checkbox" checked={p.allSelected} disabled={p.busy || p.selectableCount === 0}
            onChange={p.onToggleSelectAll} aria-label={p.allSelected ? "Desmarcar todas" : `Selecionar todas (${p.selectableCount})`}
            className="h-4 w-4 accent-[var(--accent)] cursor-pointer" />
          <span>{p.allSelected ? "Todas selecionadas" : `Selecionar todas (${p.selectableCount})`}</span>
        </label>
        <span className="text-[var(--text-muted)]">·</span>
        <span className="font-semibold">{plural(p.selectedCount, "reunião selecionada", "reuniões selecionadas")}</span>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <BulkActionsDropdown
          series={p.series} anyHasSeries={p.anyHasSeries} screenCount={p.screenCount} busy={p.busy}
          onSetSeries={p.onSetSeries} onReprocess={p.onReprocess} onDeleteScreen={p.onDeleteScreen} onRequestDelete={p.onRequestDelete} />
        <Button size="sm" variant="danger" disabled={p.busy} data-testid="bulk-delete-btn" onClick={p.onRequestDelete}>
          <Trash2 className="h-3.5 w-3.5" /> {p.busy ? "Executando…" : `Excluir (${p.selectedCount})`}
        </Button>
        <Button size="sm" variant="ghost" disabled={p.busy} onClick={p.onClear}>Limpar</Button>
      </div>
    </div>
  );
}
