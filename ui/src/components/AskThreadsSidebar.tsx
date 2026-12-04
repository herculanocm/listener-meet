import { MessageSquarePlus } from "lucide-react";
import { formatDate } from "../lib/format";
import { Button, InlineError, Skeleton } from "./Primitives";

export interface AskThreadSummary {
  id: number;
  title: string | null;
  created_at: string;
  messages: number;
}

// Barra lateral de conversas de Perguntar à base (extraída para manter AskBasePage <= 360 L, F6.11)
export function AskThreadsSidebar({
  threads,
  activeId,
  loading,
  error,
  onSelect,
  onNew,
  onRetry,
}: {
  threads: AskThreadSummary[];
  activeId: number | null;
  loading: boolean;
  error: string;
  onSelect: (id: number) => void;
  onNew: () => void;
  onRetry: () => void;
}) {
  return (
    <aside className="flex max-h-44 flex-col border-b border-[var(--border)] bg-[var(--bg-layer-alt)] md:col-span-4 md:max-h-none md:border-r md:border-b-0 lg:col-span-3">
      <div className="flex items-center justify-between border-b border-[var(--border)] p-3">
        <span className="text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--text-muted)]">Conversas</span>
        <Button size="sm" onClick={onNew}><MessageSquarePlus className="h-3.5 w-3.5" /> Nova</Button>
      </div>
      <div className="flex-1 space-y-1 overflow-y-auto p-2">
        {error && <InlineError message={error} onRetry={onRetry} />}
        {loading && threads.length === 0 && <Skeleton lines={4} className="p-2" />}
        {threads.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => onSelect(t.id)}
            className={`block w-full rounded-[4px] px-3 py-2 text-left transition-colors cursor-pointer ${
              activeId === t.id ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            <div className="truncate text-sm leading-5 font-medium">{t.title || `Conversa #${t.id}`}</div>
            <div className="text-xs leading-4 text-[var(--text-muted)]">{formatDate(t.created_at)}</div>
          </button>
        ))}
      </div>
    </aside>
  );
}
