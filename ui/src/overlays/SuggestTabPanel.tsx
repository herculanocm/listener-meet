import { useEffect, useState } from "react";
import { Check, Lightbulb, Monitor, Sparkles, Square, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { api } from "../api/client";
import type { LiveSuggestionItem, RecordingState, SuggestOptionItem } from "../api/types";
import { Badge, Button } from "../components/Primitives";
import { formatStamp } from "../lib/format";

const STEER_CHIPS = ["mais curta", "mais firme", "em pergunta", "com números", "em inglês"];
const BAD_REASONS = ["longa demais", "tom errado", "fora do assunto", "já foi dito", "genérica", "errou os fatos"];

export interface ScreenPreviewState {
  app: string;
  status: string;
  note?: string;
  thumb_b64?: string | null;
}

export function SuggestTabPanel({
  rec,
  streamOpts,
  streamScreen,
  onRefresh,
}: {
  rec: RecordingState;
  streamOpts: SuggestOptionItem[];
  streamScreen: ScreenPreviewState | null;
  onRefresh: () => void;
}) {
  const [mode, setMode] = useState<"fala" | "situar">("fala");
  const [withScreen, setWithScreen] = useState(false);
  const [chips, setChips] = useState<string[]>([]);
  const [nudge, setNudge] = useState("");
  const [goalDraft, setGoalDraft] = useState(rec.goal || "");
  const [consentProvider, setConsentProvider] = useState<string | null>(null);
  const [reasonOpenFor, setReasonOpenFor] = useState<number | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    setGoalDraft(rec.goal || "");
  }, [rec.goal]);

  const sug = rec.suggest;
  const liveReady = ["starting", "restarting", "live", "degraded", "skipping"].includes(rec.live_status || "");
  const inFlight = Boolean(sug?.in_flight);
  const canAsk = Boolean(rec.active && sug?.active && sug?.enabled && liveReady && !sug?.budget_stopped && !inFlight);

  const toggleChip = (chip: string) =>
    setChips((prev) => (prev.includes(chip) ? prev.filter((c) => c !== chip) : [...prev, chip]));

  const sendSuggest = async (confirmScreen = false, forceScreen?: boolean) => {
    setErr("");
    setConsentProvider(null);
    const useScreen = forceScreen ?? withScreen;
    try {
      const res = await api.post<{ ok: boolean; needs_consent?: boolean; provider?: string }>("/api/recording/suggest", {
        mode,
        screen: useScreen,
        confirm_screen: confirmScreen,
        chips,
        nudge,
      });
      if (res.needs_consent) {
        setConsentProvider(res.provider || "provedor ativo");
      } else {
        onRefresh();
      }
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Não foi possível pedir sugestão");
    }
  };

  const saveGoal = () => {
    if (!rec.active) return;
    api.post("/api/recording/goal", { goal: goalDraft }).then(onRefresh).catch(() => {});
  };

  const rateOption = async (optionId: number, payload: { rating?: number | null; reason?: string | null; used?: boolean }) => {
    await api.post("/api/recording/suggest/rate", { option_id: optionId, ...payload }).catch(() => {});
    setReasonOpenFor(null);
    onRefresh();
  };

  const renderOption = (opt: SuggestOptionItem, key: string) => {
    const oid = opt.id;
    const isGood = opt.rating === 1;
    const isBad = opt.rating === 0;
    const isUsed = Boolean(opt.used);
    return (
      <div key={key} className="space-y-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-2.5 text-xs">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <Badge tone="accent">{opt.kind}</Badge>
            {opt.screen && <Badge tone="info">tela</Badge>}
            {opt.evidence === "sem_evidencia" && <Badge tone="warning">sem citação</Badge>}
          </div>
          {opt.facts?.length > 0 && (
            <span className="font-mono text-[10px] text-[var(--text-muted)]">
              {opt.facts.map((f) => `[${formatStamp(f.t_ms)}]`).join(" ")}
            </span>
          )}
        </div>
        <p className="leading-relaxed text-[var(--text)]">{opt.text}</p>
        {oid != null && (
          <div className="space-y-1.5 pt-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => rateOption(oid, { rating: isGood ? null : 1 })}
                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] cursor-pointer ${
                  isGood ? "border-[var(--success)] bg-[var(--success-bg)] text-[var(--success)]" : "border-[var(--border)] text-[var(--text-muted)]"
                }`}
              >
                <ThumbsUp className="h-3 w-3" /> Boa
              </button>
              <button
                type="button"
                onClick={() => {
                  if (isBad) rateOption(oid, { rating: null });
                  else {
                    rateOption(oid, { rating: 0 });
                    setReasonOpenFor(oid);
                  }
                }}
                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] cursor-pointer ${
                  isBad ? "border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)]" : "border-[var(--border)] text-[var(--text-muted)]"
                }`}
              >
                <ThumbsDown className="h-3 w-3" /> Ruim{opt.reason ? ` · ${opt.reason}` : ""}
              </button>
              <button
                type="button"
                onClick={() => rateOption(oid, { used: !isUsed })}
                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] cursor-pointer ${
                  isUsed ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]" : "border-[var(--border)] text-[var(--text-muted)]"
                }`}
              >
                <Check className="h-3 w-3" /> Usei
              </button>
            </div>
            {reasonOpenFor === oid && (
              <div className="flex flex-wrap gap-1 pt-0.5">
                {BAD_REASONS.map((r) => (
                  <button
                    key={r}
                    type="button"
                    onClick={() => rateOption(oid, { rating: 0, reason: r })}
                    className="rounded-full border border-[var(--border)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] cursor-pointer"
                  >
                    {r}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  const items: LiveSuggestionItem[] = [...(sug?.items || [])].reverse();

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex gap-1">
          {(["fala", "situar"] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setMode(m)}
              className={`rounded-full px-3 py-1 text-xs font-medium cursor-pointer ${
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
            onClick={() => setWithScreen((v) => !v)}
            className={`flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${
              withScreen ? "bg-[var(--info-bg)] text-[var(--info)]" : "bg-[var(--bg-subtle)] text-[var(--text-secondary)]"
            }`}
          >
            <Monitor className="h-3 w-3" /> Com a tela
          </button>
        )}
      </div>

      <div className="flex flex-wrap gap-1.5">
        {STEER_CHIPS.map((chip) => (
          <button
            key={chip}
            type="button"
            onClick={() => toggleChip(chip)}
            className={`rounded-full border px-2.5 py-0.5 text-[11px] cursor-pointer ${
              chips.includes(chip) ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]" : "border-[var(--border)] text-[var(--text-muted)]"
            }`}
          >
            {chip}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-1.5">
        <input
          value={nudge}
          onChange={(e) => setNudge(e.target.value)}
          placeholder="Como sugerir agora… (opcional)"
          className="h-8 rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text)] outline-none focus:border-[var(--accent)]"
        />
        <input
          value={goalDraft}
          onChange={(e) => setGoalDraft(e.target.value)}
          onBlur={saveGoal}
          onKeyDown={(e) => e.key === "Enter" && saveGoal()}
          placeholder="Objetivo nesta reunião… (Enter salva)"
          className="h-8 rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text)] outline-none focus:border-[var(--accent)]"
        />
      </div>

      {consentProvider && (
        <div className="space-y-2 rounded-xl border border-[var(--info)]/40 bg-[var(--info-bg)] p-2.5 text-xs text-[var(--text)]">
          <p>Enviar captura da tela desta reunião para <strong>{consentProvider}</strong>?</p>
          <div className="flex gap-2">
            <Button size="sm" variant="primary" onClick={() => sendSuggest(true, true)}>Mandar</Button>
            <Button size="sm" variant="secondary" onClick={() => { setWithScreen(false); sendSuggest(false, false); }}>Agora não</Button>
          </div>
        </div>
      )}

      {sug?.budget_stopped && (
        <div className="rounded-lg border border-[var(--warning)]/40 bg-[var(--warning-bg)] px-2.5 py-2 text-xs text-[var(--warning)]">
          {sug.budget_stopped}
        </div>
      )}
      {err && <div className="rounded-lg bg-[var(--danger-bg)] px-2.5 py-1.5 text-xs text-[var(--danger)]">{err}</div>}

      <div className="flex gap-2">
        <Button variant="primary" className="flex-1 justify-center" disabled={!canAsk} onClick={() => sendSuggest(false)}>
          <Sparkles className="h-3.5 w-3.5" /> {inFlight ? "Gerando sugestões…" : `Nova sugestão${withScreen ? " com a tela" : ""}`}
        </Button>
        {inFlight && (
          <Button variant="secondary" size="sm" onClick={() => api.post("/api/recording/suggest/cancel").then(onRefresh)}>
            <Square className="h-3 w-3" /> Cancelar
          </Button>
        )}
      </div>

      {streamScreen?.thumb_b64 && inFlight && (
        <div className="flex items-center gap-2 rounded-lg border border-[var(--border)] p-1.5 text-[11px] text-[var(--text-secondary)]">
          <img src={`data:image/jpeg;base64,${streamScreen.thumb_b64}`} alt="Tela enviada" className="h-10 w-16 rounded object-cover" />
          <span className="truncate">{streamScreen.app} · {streamScreen.status}</span>
        </div>
      )}

      {streamOpts.length > 0 && (
        <div className="space-y-2">{streamOpts.map((o, i) => renderOption(o, `stream-${i}`))}</div>
      )}

      {items.length === 0 && streamOpts.length === 0 && (
        <div className="rounded-xl border border-dashed border-[var(--border-strong)] p-4 text-center text-xs text-[var(--text-muted)]">
          <Lightbulb className="mx-auto mb-1.5 h-4 w-4 text-[var(--accent)]" />
          Peça uma sugestão com <kbd className="font-mono">Ctrl+Alt+Shift+D</kbd> ou pelo botão acima.
        </div>
      )}

      {items.map((item) => (
        <div key={item.id} className="space-y-2 border-t border-[var(--border)] pt-2.5">
          <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
            <span>{item.mode === "situar" ? "Me situar" : "O que falar"} · {formatStamp(item.t_ms)}</span>
            {item.error && <span className="flex items-center gap-1 text-[var(--danger)]"><X className="h-3 w-3" />{item.error}</span>}
          </div>
          {item.screen?.thumb_b64 && (
            <div className="flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
              <img src={`data:image/jpeg;base64,${item.screen.thumb_b64}`} alt="Tela" className="h-9 w-16 rounded object-cover" />
              <span className="truncate">{item.screen.app} · {item.screen.status}</span>
            </div>
          )}
          {item.options.map((opt, idx) => renderOption(opt, `${item.id}-${opt.id ?? idx}`))}
        </div>
      ))}
    </div>
  );
}
