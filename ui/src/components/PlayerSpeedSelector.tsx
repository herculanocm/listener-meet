import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";

const RATES = [1, 1.25, 1.5, 2];

function SpeedMenu({ playbackRate, onChangeRate }: { playbackRate: number; onChangeRate: (rate: number) => void }) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDocClick);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={boxRef} className="relative shrink-0">
      <button
        type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}
        className="inline-flex h-8 items-center gap-1 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs leading-4 font-medium text-[var(--text)] tabular-nums hover:bg-[var(--bg-hover)] cursor-pointer"
      >
        {String(playbackRate).replace(".", ",")}× <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" />
      </button>
      {open && (
        <div role="menu" className="absolute right-0 bottom-10 z-30 w-24 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] p-1 shadow-[var(--shadow-md)]">
          {RATES.map((r) => (
            <button
              key={r} type="button" role="menuitemradio" aria-checked={Math.abs(playbackRate - r) < 0.01}
              onClick={() => { onChangeRate(r); setOpen(false); }}
              className={`flex w-full items-center rounded-[4px] px-2 py-1.5 text-xs leading-4 font-medium tabular-nums cursor-pointer ${
                Math.abs(playbackRate - r) < 0.01 ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
              }`}
            >
              {String(r).replace(".", ",")}×
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// Seletor de velocidade do player em modo normal (botões) ou compacto (menu) (F6.3, F6.8)
export function SpeedSelector({ compact, playbackRate, onChangeRate }: { compact: boolean; playbackRate: number; onChangeRate: (rate: number) => void }) {
  if (compact) return <SpeedMenu playbackRate={playbackRate} onChangeRate={onChangeRate} />;
  return (
    <div className="flex shrink-0 items-center gap-1 rounded-[4px] border border-[var(--border)] bg-[var(--bg-app)] p-0.5">
      {RATES.map((r) => (
        <button
          key={r} type="button" onClick={() => onChangeRate(r)}
          className={`h-6 rounded-[4px] px-2 text-xs leading-4 font-medium tabular-nums transition-colors cursor-pointer ${
            Math.abs(playbackRate - r) < 0.01 ? "bg-[var(--accent)] text-[var(--on-accent)]" : "text-[var(--text-secondary)] hover:text-[var(--text)]"
          }`}
        >
          {String(r).replace(".", ",")}×
        </button>
      ))}
    </div>
  );
}
