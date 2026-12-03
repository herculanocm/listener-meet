import { AlertTriangle, RotateCcw, X } from "lucide-react";
import { dismissUiToast, useUiToasts } from "../lib/actionError";
import { Button } from "./Primitives";

// Pilha discreta de toasts de erro para ações pequenas/sem contêiner próprio (F6.7, U-220)
export function UiToastHost() {
  const items = useUiToasts();
  if (items.length === 0) return null;

  return (
    <div
      data-testid="ui-toast-host"
      className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-[376px] max-w-[calc(100vw-2rem)] flex-col gap-2"
    >
      {items.map((t) => (
        <div
          key={t.id}
          role="alert"
          data-testid="ui-toast"
          className="pointer-events-auto flex items-start justify-between gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--danger-bg)] px-3.5 py-2.5 text-xs leading-4 text-[var(--danger-text)] shadow-[var(--shadow-md)]"
        >
          <div className="flex min-w-0 items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="break-words">{t.message}</span>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {t.retry && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  dismissUiToast(t.id);
                  t.retry?.();
                }}
              >
                <RotateCcw className="h-3 w-3" /> Tentar de novo
              </Button>
            )}
            <button
              type="button"
              onClick={() => dismissUiToast(t.id)}
              title="Fechar aviso"
              className="rounded-[4px] p-1 text-[var(--danger-text)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}
