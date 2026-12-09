import { useCallback, useEffect, useId, useRef } from "react";
import { AlertTriangle, X } from "lucide-react";
import { plural } from "../lib/format";
import { useDialogA11y } from "../lib/keyboard";
import { Button, InlineError } from "./Primitives";

interface ConfirmActionModalProps {
  open: boolean;
  title: string;
  description: string;
  note?: string;
  items?: string[];
  confirmLabel: string;
  cancelLabel?: string;
  variant?: "danger" | "primary";
  busy?: boolean;
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}

function ConfirmPreviewList({ items }: { items: string[] }) {
  if (items.length === 0) return null;
  const preview = items.slice(0, 5);
  const extraCount = Math.max(0, items.length - preview.length);
  return (
    <ul className="m-0 max-h-40 list-disc space-y-1 overflow-y-auto rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)] py-2 pl-6 pr-3 text-xs text-[var(--text)]">
      {preview.map((item, idx) => (
        <li key={`${idx}-${item}`} className="truncate">{item}</li>
      ))}
      {extraCount > 0 && (
        <li className="-ml-3 list-none pt-0.5 font-medium text-[var(--text-muted)]">
          + {plural(extraCount, "outra reunião", "outras reuniões")}
        </li>
      )}
    </ul>
  );
}

function ConfirmHeader({
  titleId, descId, title, description, busy, onClose,
}: {
  titleId: string; descId: string; title: string; description: string; busy: boolean; onClose: () => void;
}) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[6px] bg-[var(--danger-bg)] text-[var(--danger-text)]">
          <AlertTriangle className="h-4 w-4" aria-hidden="true" />
        </span>
        <div>
          <h2 id={titleId} className="type-subtitle m-0 text-[var(--text)]">{title}</h2>
          <p id={descId} className="mt-1 mb-0 text-xs leading-4 text-[var(--text-secondary)]">{description}</p>
        </div>
      </div>
      <Button size="icon" variant="ghost" disabled={busy} onClick={onClose} title="Fechar" aria-label="Fechar">
        <X className="h-4 w-4" />
      </Button>
    </div>
  );
}

function ConfirmDialogInner({
  title, description, note, items = [], confirmLabel, cancelLabel = "Cancelar",
  variant = "danger", busy = false, error = null, onConfirm, onCancel,
}: Omit<ConfirmActionModalProps, "open">) {
  const titleId = useId();
  const descId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const handleClose = useCallback(() => { if (!busyRef.current) onCancel(); }, [onCancel]);

  useDialogA11y(dialogRef, handleClose);
  useEffect(() => {
    dialogRef.current?.querySelector<HTMLButtonElement>("[data-confirm-cancel]")?.focus();
  }, []);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-4 backdrop-blur-xs"
      onMouseDown={(e) => { if (e.target === e.currentTarget && !busy) onCancel(); }}>
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={descId} tabIndex={-1}
        data-testid="confirm-action-modal"
        className="w-full max-w-md space-y-4 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-float)]">
        <ConfirmHeader titleId={titleId} descId={descId} title={title} description={description} busy={busy} onClose={handleClose} />
        <ConfirmPreviewList items={items} />
        {note && <p className="m-0 text-xs leading-4 text-[var(--text-muted)]">{note}</p>}
        {error && <InlineError message={error} />}
        <div className="flex flex-wrap justify-end gap-2 pt-1">
          <Button variant="secondary" disabled={busy} data-confirm-cancel="true" onClick={onCancel}>{cancelLabel}</Button>
          <Button variant={variant} disabled={busy} data-confirm-accept="true" onClick={onConfirm}>
            {busy ? "Executando…" : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}

// Modal acessível de confirmação montado apenas quando aberto, com foco inicial seguro em "Cancelar" (F6.15, D-076, U-093, U-232)
export function ConfirmActionModal({ open, ...rest }: ConfirmActionModalProps) {
  if (!open) return null;
  return <ConfirmDialogInner {...rest} />;
}
