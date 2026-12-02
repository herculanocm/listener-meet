import { RefreshCw } from "lucide-react";

// Faixa U-218 (F6.5): aviso de reconexão no topo do Workspace e na ilha, sem animação CSS contínua.
export function ReconnectingBanner({ compact = false }: { compact?: boolean }) {
  const boxCls = compact
    ? "mb-2 flex items-center gap-1.5 rounded-[6px] border border-[var(--stroke-card)] bg-[var(--warning-bg)] px-2 py-1 text-xs leading-4 font-medium text-[var(--warning)]"
    : "mx-6 mt-4 flex items-center gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--warning-bg)] px-4 py-2 text-xs leading-4 font-medium text-[var(--warning)]";

  return (
    <div role="status" aria-live="polite" data-reconnecting-banner="1" className={boxCls}>
      <RefreshCw className="h-3.5 w-3.5 shrink-0" />
      <span>Reconectando ao serviço…</span>
    </div>
  );
}
