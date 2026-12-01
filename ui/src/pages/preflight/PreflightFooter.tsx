import { Disc3 } from "lucide-react";
import { Button } from "../../components/Primitives";

// F6.3 (1I.3, U-210): barra de ação fixa no rodapé com único CTA primário de 40 px
export function PreflightFooter({
  sourceLabel,
  liveEnabled,
  recordScreen,
  busy,
  onStart,
}: {
  sourceLabel: string;
  liveEnabled: boolean;
  recordScreen: boolean;
  busy: boolean;
  onStart: () => void;
}) {
  const summaryParts = [
    sourceLabel || "Sistema inteiro",
    liveEnabled ? "Com legenda ao vivo" : "Sem legenda ao vivo",
    recordScreen ? "Gravando tela" : null,
  ].filter(Boolean);

  return (
    <footer className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--stroke-card)] bg-[var(--bg-layer)] px-4 py-3 sm:px-6">
      <p className="m-0 min-w-0 flex-1 truncate text-xs leading-4 text-[var(--text-muted)]">
        {summaryParts.join(" · ")}
      </p>
      <Button variant="primary" size="lg" disabled={busy} onClick={onStart}>
        <Disc3 className="h-4 w-4" /> {busy ? "Iniciando…" : "Iniciar gravação"}
      </Button>
    </footer>
  );
}
