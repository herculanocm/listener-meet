import { Monitor, Sparkles, Square } from "lucide-react";
import type { SuggestStateSnapshot } from "../api/types";
import { Button } from "../components/Primitives";

const STEER_CHIPS = ["mais curta", "mais firme", "em pergunta", "com números", "em inglês"];

export interface SuggestControlsProps {
  mode: "fala" | "situar";
  onModeChange: (m: "fala" | "situar") => void;
  withScreen: boolean;
  onToggleScreen: () => void;
  sug?: SuggestStateSnapshot;
  chips: string[];
  onToggleChip: (chip: string) => void;
  nudge: string;
  onNudgeChange: (v: string) => void;
  goalDraft: string;
  onGoalChange: (v: string) => void;
  onSaveGoal: () => void;
  canAsk: boolean;
  inFlight: boolean;
  onAsk: () => void;
  onCancel: () => void;
}

function ModeAndScreenRow({ mode, onModeChange, withScreen, onToggleScreen, sug }: Pick<
  SuggestControlsProps,
  "mode" | "onModeChange" | "withScreen" | "onToggleScreen" | "sug"
>) {
  return (
    <div className="flex items-center justify-between gap-2">
      <div className="flex gap-1">
        {(["fala", "situar"] as const).map((m) => (
          <button
            key={m}
            type="button"
            onClick={() => onModeChange(m)}
            className={`rounded-full px-3 py-1 text-xs leading-4 font-medium cursor-pointer ${
              mode === m ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--bg-subtle)] text-[var(--text-secondary)]"
            }`}
          >
            {m === "fala" ? "O que falar" : "Me situar"}
          </button>
        ))}
      </div>
      {sug?.screen_visible !== false && (
        <button
          type="button"
          disabled={!sug?.screen_enabled}
          title={sug?.screen_tip || "Incluir imagem da janela/tela da reunião"}
          onClick={onToggleScreen}
          className={`flex items-center gap-1 rounded-full px-2.5 py-1 text-xs leading-4 font-medium cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${
            withScreen ? "bg-[var(--info-bg)] text-[var(--info)]" : "bg-[var(--bg-subtle)] text-[var(--text-secondary)]"
          }`}
        >
          <Monitor className="h-3 w-3" /> Com a tela
        </button>
      )}
    </div>
  );
}

export function SuggestControls(p: SuggestControlsProps) {
  return (
    <div className="space-y-2.5 border-t border-[var(--border)] pt-3">
      <div className="flex gap-2">
        <Button variant="primary" className="flex-1 justify-center" disabled={!p.canAsk} onClick={p.onAsk}>
          <Sparkles className="h-3.5 w-3.5" /> {p.inFlight ? "Gerando sugestões…" : `Nova sugestão${p.withScreen ? " com a tela" : ""}`}
        </Button>
        {p.inFlight && (
          <Button variant="secondary" size="sm" onClick={p.onCancel}>
            <Square className="h-3 w-3" /> Cancelar
          </Button>
        )}
      </div>
      <ModeAndScreenRow mode={p.mode} onModeChange={p.onModeChange} withScreen={p.withScreen} onToggleScreen={p.onToggleScreen} sug={p.sug} />
      <div className="flex flex-wrap gap-1.5">
        {STEER_CHIPS.map((chip) => (
          <button
            key={chip}
            type="button"
            onClick={() => p.onToggleChip(chip)}
            className={`rounded-full border px-2.5 py-0.5 text-xs leading-4 cursor-pointer ${
              p.chips.includes(chip) ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]" : "border-[var(--stroke-card)] text-[var(--text-muted)]"
            }`}
          >
            {chip}
          </button>
        ))}
      </div>
      <div className="grid grid-cols-1 gap-1.5">
        <input
          value={p.nudge}
          onChange={(e) => p.onNudgeChange(e.target.value)}
          placeholder="Como sugerir agora… (opcional)"
          className="h-8 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2.5 text-xs leading-4 text-[var(--text)] outline-none focus:border-[var(--stroke-focus)]"
        />
        <input
          value={p.goalDraft}
          onChange={(e) => p.onGoalChange(e.target.value)}
          onBlur={p.onSaveGoal}
          onKeyDown={(e) => e.key === "Enter" && p.onSaveGoal()}
          placeholder="Objetivo nesta reunião… (Enter salva)"
          className="h-8 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2.5 text-xs leading-4 text-[var(--text)] outline-none focus:border-[var(--stroke-focus)]"
        />
      </div>
    </div>
  );
}
