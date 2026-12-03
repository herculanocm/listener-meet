import { useEffect, useState } from "react";
import { Check, Lightbulb, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { LiveSuggestionItem, RecordingState, SuggestOptionItem } from "../api/types";
import { Badge, Button } from "../components/Primitives";
import { formatActionError } from "../lib/actionError";
import { formatStamp } from "../lib/format";
import { SuggestControls } from "./SuggestControls";

const BAD_REASONS = ["longa demais", "tom errado", "fora do assunto", "já foi dito", "genérica", "errou os fatos"];

export interface ScreenPreviewState {
  app: string;
  status: string;
  note?: string;
  thumb_url?: string | null;
  thumb_b64?: string | null;
}

type RateHandler = (optionId: number, payload: { rating?: number | null; reason?: string | null; used?: boolean }) => void;

// Carrega miniatura por URL autenticada (contrato 14) mantendo fallback thumb_b64 para suggest.screen (F6.3, 1H.4)
function SuggestionThumb({ thumbUrl, thumbB64, alt, className }: {
  thumbUrl?: string | null;
  thumbB64?: string | null;
  alt: string;
  className: string;
}) {
  const [resolvedUrl, setResolvedUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!thumbUrl) { setResolvedUrl(null); return; }
    let cancelled = false;
    void authMediaUrl(thumbUrl)
      .then((url) => { if (!cancelled) setResolvedUrl(url); })
      .catch(() => { if (!cancelled) setResolvedUrl(null); });
    return () => { cancelled = true; };
  }, [thumbUrl]);

  const src = resolvedUrl || (thumbB64 ? `data:image/jpeg;base64,${thumbB64}` : null);
  return src ? <img src={src} alt={alt} className={className} /> : null;
}

function OptionRatingBar({ opt, reasonOpen, onOpenReason, onRate }: {
  opt: SuggestOptionItem;
  reasonOpen: boolean;
  onOpenReason: () => void;
  onRate: RateHandler;
}) {
  const oid = opt.id;
  if (oid == null) return null;
  const isGood = opt.rating === 1;
  const isBad = opt.rating === 0;
  const isUsed = Boolean(opt.used);
  const pill = "inline-flex items-center gap-1 rounded-[4px] border px-2 py-0.5 text-xs leading-4 cursor-pointer";
  const goodCls = isGood ? "border-[var(--success)] bg-[var(--success-bg)] text-[var(--success)]" : "border-[var(--stroke-card)] text-[var(--text-muted)]";
  const badCls = isBad ? "border-[var(--danger-text)] bg-[var(--danger-bg)] text-[var(--danger-text)]" : "border-[var(--stroke-card)] text-[var(--text-muted)]";
  const usedCls = isUsed ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]" : "border-[var(--stroke-card)] text-[var(--text-muted)]";

  return (
    <div className="space-y-1.5 pt-1">
      <div className="flex flex-wrap items-center gap-1.5">
        <button type="button" onClick={() => onRate(oid, { rating: isGood ? null : 1 })} className={`${pill} ${goodCls}`}>
          <ThumbsUp className="h-3 w-3" /> Boa
        </button>
        <button type="button" onClick={() => (isBad ? onRate(oid, { rating: null }) : (onRate(oid, { rating: 0 }), onOpenReason()))} className={`${pill} ${badCls}`}>
          <ThumbsDown className="h-3 w-3" /> Ruim{opt.reason ? ` · ${opt.reason}` : ""}
        </button>
        <button type="button" onClick={() => onRate(oid, { used: !isUsed })} className={`${pill} ${usedCls}`}>
          <Check className="h-3 w-3" /> Usei
        </button>
      </div>
      {reasonOpen && (
        <div className="flex flex-wrap gap-1 pt-0.5">
          {BAD_REASONS.map((r) => (
            <button key={r} type="button" onClick={() => onRate(oid, { rating: 0, reason: r })} className="rounded-full border border-[var(--stroke-card)] px-2 py-0.5 text-xs leading-4 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] cursor-pointer">
              {r}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function SuggestionOptionCard({ opt, reasonOpenFor, onOpenReason, onRate }: {
  opt: SuggestOptionItem;
  reasonOpenFor: number | null;
  onOpenReason: (oid: number) => void;
  onRate: RateHandler;
}) {
  return (
    <div className="space-y-1.5 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-2.5 text-xs leading-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <Badge tone="accent">{opt.kind}</Badge>
          {opt.screen && <Badge tone="info">tela</Badge>}
          {opt.evidence === "sem_evidencia" && <Badge tone="warning">sem citação</Badge>}
        </div>
        {opt.facts?.length > 0 && (
          <span className="font-mono text-xs leading-4 text-[var(--text-muted)] tabular-nums">
            {opt.facts.map((f) => `[${formatStamp(f.t_ms)}]`).join(" ")}
          </span>
        )}
      </div>
      <p className="text-sm leading-5 text-[var(--text)]">{opt.text}</p>
      <OptionRatingBar opt={opt} reasonOpen={opt.id != null && reasonOpenFor === opt.id} onOpenReason={() => opt.id != null && onOpenReason(opt.id)} onRate={onRate} />
    </div>
  );
}

function SuggestionHistoryItem({ item, reasonOpenFor, onOpenReason, onRate }: {
  item: LiveSuggestionItem;
  reasonOpenFor: number | null;
  onOpenReason: (oid: number) => void;
  onRate: RateHandler;
}) {
  return (
    <div className="space-y-2 border-t border-[var(--border)] pt-2.5">
      <div className="flex items-center justify-between text-xs leading-4 text-[var(--text-muted)]">
        <span className="tabular-nums">{item.mode === "situar" ? "Me situar" : "O que falar"} · {formatStamp(item.t_ms)}</span>
        {item.error && <span className="flex items-center gap-1 text-[var(--danger-text)]"><X className="h-3 w-3" />{item.error}</span>}
      </div>
      {item.screen && (item.screen.thumb_url || item.screen.thumb_b64) && (
        <div className="flex items-center gap-2 text-xs leading-4 text-[var(--text-muted)]">
          <SuggestionThumb thumbUrl={item.screen.thumb_url} thumbB64={item.screen.thumb_b64} alt="Tela" className="h-9 w-16 rounded-[4px] object-cover" />
          <span className="truncate">{item.screen.app} · {item.screen.status}</span>
        </div>
      )}
      {item.options.map((opt, idx) => (
        <SuggestionOptionCard key={`${item.id}-${opt.id ?? idx}`} opt={opt} reasonOpenFor={reasonOpenFor} onOpenReason={onOpenReason} onRate={onRate} />
      ))}
    </div>
  );
}

function SuggestionsOutput({ items, streamOpts, streamScreen, inFlight, reasonOpenFor, onOpenReason, onRate }: {
  items: LiveSuggestionItem[];
  streamOpts: SuggestOptionItem[];
  streamScreen: ScreenPreviewState | null;
  inFlight: boolean;
  reasonOpenFor: number | null;
  onOpenReason: (oid: number) => void;
  onRate: RateHandler;
}) {
  const hasPreview = Boolean(inFlight && streamScreen && (streamScreen.thumb_url || streamScreen.thumb_b64));
  return (
    <div className="space-y-2.5">
      {hasPreview && streamScreen && (
        <div className="flex items-center gap-2 rounded-[8px] border border-[var(--stroke-card)] p-1.5 text-xs leading-4 text-[var(--text-secondary)]">
          <SuggestionThumb thumbUrl={streamScreen.thumb_url} thumbB64={streamScreen.thumb_b64} alt="Tela enviada" className="h-10 w-16 rounded-[4px] object-cover" />
          <span className="truncate">{streamScreen.app} · {streamScreen.status}</span>
        </div>
      )}
      {streamOpts.length > 0 && (
        <div className="space-y-2">
          {streamOpts.map((o, i) => <SuggestionOptionCard key={`stream-${i}`} opt={o} reasonOpenFor={reasonOpenFor} onOpenReason={onOpenReason} onRate={onRate} />)}
        </div>
      )}
      {items.length === 0 && streamOpts.length === 0 && (
        <div className="rounded-[8px] border border-dashed border-[var(--stroke-control)] p-4 text-center text-xs leading-4 text-[var(--text-muted)]">
          <Lightbulb className="mx-auto mb-1.5 h-4 w-4 text-[var(--accent)]" />
          Peça uma sugestão com <kbd className="font-mono">Ctrl+Alt+Shift+D</kbd> ou pelo botão abaixo.
        </div>
      )}
      {items.map((item) => (
        <SuggestionHistoryItem key={item.id} item={item} reasonOpenFor={reasonOpenFor} onOpenReason={onOpenReason} onRate={onRate} />
      ))}
    </div>
  );
}

function SuggestConsentCard({ provider, onAccept, onDecline }: { provider: string; onAccept: () => void; onDecline: () => void }) {
  return (
    <div className="space-y-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--info-bg)] p-2.5 text-xs leading-4 text-[var(--text)]">
      <p>Enviar captura da tela desta reunião para <strong>{provider}</strong>?</p>
      <div className="flex gap-2">
        <Button size="sm" variant="primary" onClick={onAccept}>Mandar</Button>
        <Button size="sm" variant="secondary" onClick={onDecline}>Agora não</Button>
      </div>
    </div>
  );
}

function useSuggestActions(opts: {
  active: boolean; mode: "fala" | "situar"; withScreen: boolean; chips: string[]; nudge: string; goalDraft: string;
  onRefresh: () => void; setConsentProvider: (p: string | null) => void; setReasonOpenFor: (id: number | null) => void;
}) {
  const [err, setErr] = useState<{ message: string; retry?: () => void } | null>(null);
  const sendSuggest = async (confirmScreen = false, forceScreen?: boolean) => {
    setErr(null); opts.setConsentProvider(null);
    try {
      const res = await api.post<{ ok: boolean; needs_consent?: boolean; provider?: string }>("/api/recording/suggest", {
        mode: opts.mode, screen: forceScreen ?? opts.withScreen, confirm_screen: confirmScreen, chips: opts.chips, nudge: opts.nudge,
      });
      if (res.needs_consent) opts.setConsentProvider(res.provider || "provedor ativo");
      else opts.onRefresh();
    } catch (e) { setErr({ message: formatActionError("pedir sugestão", e), retry: () => void sendSuggest(confirmScreen, forceScreen) }); }
  };
  const rateOption: RateHandler = async (optionId, payload) => {
    setErr(null);
    try { await api.post("/api/recording/suggest/rate", { option_id: optionId, ...payload }); opts.setReasonOpenFor(null); opts.onRefresh(); }
    catch (e) { setErr({ message: formatActionError("avaliar a sugestão", e), retry: () => void rateOption(optionId, payload) }); }
  };
  const saveGoal = () => {
    if (!opts.active) return;
    setErr(null);
    void api.post("/api/recording/goal", { goal: opts.goalDraft }).then(opts.onRefresh)
      .catch((e) => setErr({ message: formatActionError("salvar o objetivo", e), retry: saveGoal }));
  };
  const cancelSuggest = () => {
    setErr(null);
    void api.post("/api/recording/suggest/cancel").then(opts.onRefresh)
      .catch((e) => setErr({ message: formatActionError("cancelar a sugestão", e), retry: cancelSuggest }));
  };
  return { err, sendSuggest, rateOption, saveGoal, cancelSuggest };
}

export function SuggestTabPanel({ rec, streamOpts, streamScreen, onRefresh }: {
  rec: RecordingState; streamOpts: SuggestOptionItem[]; streamScreen: ScreenPreviewState | null; onRefresh: () => void;
}) {
  const [mode, setMode] = useState<"fala" | "situar">("fala");
  const [withScreen, setWithScreen] = useState(false);
  const [chips, setChips] = useState<string[]>([]);
  const [nudge, setNudge] = useState("");
  const [goalDraft, setGoalDraft] = useState(rec.goal || "");
  const [consentProvider, setConsentProvider] = useState<string | null>(null);
  const [reasonOpenFor, setReasonOpenFor] = useState<number | null>(null);
  useEffect(() => { setGoalDraft(rec.goal || ""); }, [rec.goal]);

  const sug = rec.suggest;
  const liveReady = ["starting", "restarting", "live", "degraded", "skipping"].includes(rec.live_status || "");
  const inFlight = Boolean(sug?.in_flight);
  const canAsk = Boolean(rec.active && sug?.active && sug?.enabled && liveReady && !sug?.budget_stopped && !inFlight);
  const act = useSuggestActions({ active: rec.active, mode, withScreen, chips, nudge, goalDraft, onRefresh, setConsentProvider, setReasonOpenFor });
  const items: LiveSuggestionItem[] = [...(sug?.items || [])].reverse();

  return (
    <div className="space-y-3">
      {consentProvider && <SuggestConsentCard provider={consentProvider} onAccept={() => void act.sendSuggest(true, true)} onDecline={() => { setWithScreen(false); void act.sendSuggest(false, false); }} />}
      {sug?.budget_stopped && <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--warning-bg)] px-2.5 py-2 text-xs leading-4 text-[var(--warning)]">{sug.budget_stopped}</div>}
      {act.err && (
        <div role="alert" className="flex items-start justify-between gap-2 rounded-[8px] bg-[var(--danger-bg)] px-2.5 py-1.5 text-xs leading-4 text-[var(--danger-text)]">
          <span>{act.err.message}</span>
          {act.err.retry && <button type="button" onClick={act.err.retry} className="shrink-0 rounded-[4px] bg-[var(--bg-surface)] px-1.5 py-0.5 font-medium text-[var(--text)] cursor-pointer">Tentar de novo</button>}
        </div>
      )}
      {/* Sugestões aparecem antes dos controles no drawer (F6.3, 1H.4, U-212) */}
      <SuggestionsOutput items={items} streamOpts={streamOpts} streamScreen={streamScreen} inFlight={inFlight} reasonOpenFor={reasonOpenFor} onOpenReason={setReasonOpenFor} onRate={act.rateOption} />
      <SuggestControls
        mode={mode} onModeChange={setMode} withScreen={withScreen} onToggleScreen={() => setWithScreen((v) => !v)} sug={sug}
        chips={chips} onToggleChip={(c) => setChips((p) => (p.includes(c) ? p.filter((x) => x !== c) : [...p, c]))}
        nudge={nudge} onNudgeChange={setNudge} goalDraft={goalDraft} onGoalChange={setGoalDraft} canAsk={canAsk} inFlight={inFlight}
        onSaveGoal={act.saveGoal} onAsk={() => void act.sendSuggest(false)} onCancel={act.cancelSuggest}
      />
    </div>
  );
}
