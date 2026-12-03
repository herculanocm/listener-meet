import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Flag, RefreshCw, X } from "lucide-react";
import { api, invokeTauri, onEvent } from "../api/client";
import type { LiveCaptionRow, RecordingState, SuggestOptionItem } from "../api/types";
import { Badge, Button, MarkdownView } from "../components/Primitives";
import { formatActionError } from "../lib/actionError";
import { formatStamp, speakerColor } from "../lib/format";
import { recordingStore, startRecordingFeed, useRecording } from "../state/recording";
import { SuggestTabPanel, type ScreenPreviewState } from "./SuggestTabPanel";
import { useOverlayTheme } from "./overlayTheme";

type DrawerTab = "captions" | "suggest" | "partial";

interface DrawerViewState {
  active: boolean;
  live_status?: string;
  goal?: string;
  captions?: LiveCaptionRow[];
  partial?: RecordingState["partial"];
  partial_status?: RecordingState["partial_status"];
  suggest?: RecordingState["suggest"];
}

function selectDrawerState(s: RecordingState): DrawerViewState {
  return {
    active: s.active,
    live_status: s.live_status,
    goal: s.goal,
    captions: s.captions,
    partial: s.partial,
    partial_status: s.partial_status,
    suggest: s.suggest,
  };
}

function sameDrawerState(a: DrawerViewState, b: DrawerViewState): boolean {
  return (
    a.active === b.active &&
    a.live_status === b.live_status &&
    a.goal === b.goal &&
    a.captions === b.captions &&
    a.partial === b.partial &&
    a.partial_status === b.partial_status &&
    a.suggest === b.suggest
  );
}

function liveBadge(rec: DrawerViewState): { label: string; tone: "success" | "info" | "warning" | "danger" | "neutral" } {
  const st = rec.live_status || (rec.active ? "live" : "off");
  if (st === "live") return { label: "Ao vivo", tone: "success" };
  if (st === "starting" || st === "restarting") return { label: "Iniciando…", tone: "info" };
  if (st === "degraded" || st === "skipping") return { label: st === "degraded" ? "Degradado" : "Pulando", tone: "warning" };
  if (st === "unavailable" || st === "crashed") return { label: st === "crashed" ? "Ao vivo caiu" : "Sem modelos", tone: "danger" };
  return { label: rec.active ? "Sem ao vivo" : "Aguardando", tone: "neutral" };
}

function applyCaptionEvent(cap: LiveCaptionRow): void {
  recordingStore.set((prev) => {
    const list = prev.captions || [];
    if (cap.id && list.some((c) => c.id === cap.id)) return prev;
    return { ...prev, captions: [...list.slice(-79), cap] };
  });
}

function applyRatedEvent(data: Record<string, unknown>): void {
  const optionId = Number(data.option_id);
  if (!Number.isFinite(optionId)) return;
  recordingStore.set((prev) => {
    if (!prev.suggest?.items?.length) return prev;
    const items = prev.suggest.items.map((item) => ({
      ...item,
      options: item.options.map((opt) =>
        opt.id === optionId
          ? {
              ...opt,
              rating: (data.rating as number | null | undefined) ?? opt.rating,
              reason: (data.reason as string | null | undefined) ?? opt.reason,
              used: typeof data.used === "boolean" ? data.used : opt.used,
            }
          : opt,
      ),
    }));
    return { ...prev, suggest: { ...prev.suggest, items } };
  });
}

interface DrawerHeaderProps {
  badge: { label: string; tone: "success" | "info" | "warning" | "danger" | "neutral" };
  tab: DrawerTab;
  collapsed: boolean;
  nameHint: boolean;
  onSelectTab: (t: DrawerTab) => void;
  onToggleCollapse: () => void;
}

function DrawerHeader({ badge, tab, collapsed, nameHint, onSelectTab, onToggleCollapse }: DrawerHeaderProps) {
  const tabs = [
    { id: "captions" as const, label: "Legendas" },
    { id: "suggest" as const, label: nameHint ? "Sugestões · você" : "Sugestões" },
    { id: "partial" as const, label: "Parcial" },
  ];
  return (
    <header data-tauri-drag-region className="flex items-center justify-between gap-2 border-b border-[var(--border)] px-3 py-2">
      <div className="flex min-w-0 items-center gap-2">
        <Badge tone={badge.tone}>{badge.label}</Badge>
        {!collapsed && (
          <div className="flex gap-0.5 text-xs leading-4">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => onSelectTab(t.id)}
                className={`rounded-[4px] px-2 py-1 font-medium whitespace-nowrap cursor-pointer ${
                  tab === t.id ? "bg-[var(--bg-selected)] text-[var(--accent)]"
                    : t.id === "suggest" && nameHint ? "bg-[var(--warning-bg)] text-[var(--warning)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <button type="button" onClick={onToggleCollapse} title={collapsed ? "Expandir drawer" : "Recolher para 1 linha"} className="flex h-7 w-7 items-center justify-center rounded-[4px] text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer">
          {collapsed ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </button>
        <button type="button" onClick={() => void invokeTauri("hide_overlay", { label: "drawer" }).catch(() => {})} title="Esconder drawer" className="flex h-7 w-7 items-center justify-center rounded-[4px] text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer">
          <X className="h-4 w-4" />
        </button>
      </div>
    </header>
  );
}

function CaptionsTab({ captions, onMark }: { captions: LiveCaptionRow[]; onMark: (note: string) => void }) {
  if (captions.length === 0) {
    return <p className="py-5 text-center text-sm leading-5 text-[var(--text-muted)]">Aguardando a primeira legenda…</p>;
  }
  return (
    <div className="space-y-2.5">
      {captions.map((c, idx) => {
        const mine = c.channel === "L";
        const who = c.label || (mine ? "Você" : "Participante");
        return (
          <div key={c.id || `${c.t_start_ms}-${idx}`} className={`flex flex-col ${mine ? "items-end" : "items-start"}`}>
            <div className="mb-0.5 flex items-center gap-1.5 text-xs leading-4 text-[var(--text-muted)]">
              {!mine && <span className="h-2 w-2 rounded-full" style={{ background: speakerColor(who) }} />}
              <span className="font-medium text-[var(--text-secondary)]">{who}</span>
              <span className="font-mono tabular-nums">{formatStamp(c.t_start_ms)}</span>
            </div>
            {/* Legenda ao vivo em 14 px (text-sm) dentro de bolha Fluent (F6.3, 1H.4, U-212) */}
            <div
              onClick={() => onMark(`${who}: ${c.text.slice(0, 120)}`)}
              title="Clique para criar um marcador com esta fala"
              className={`group max-w-[88%] cursor-pointer rounded-[8px] px-3 py-2 text-sm leading-5 ${
                mine ? "bg-[var(--accent)] text-[var(--on-accent)]" : "border border-[var(--stroke-card)] bg-[var(--bg-surface)] text-[var(--text)]"
              }`}
            >
              {c.text}
              <Flag className="ml-1.5 inline h-3.5 w-3.5 opacity-0 transition-opacity group-hover:opacity-70" />
            </div>
          </div>
        );
      })}
    </div>
  );
}

function PartialTab({ rec, partialBusy, onTrigger }: { rec: DrawerViewState; partialBusy: boolean; onTrigger: () => void }) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs leading-4 text-[var(--text-muted)]">
          {rec.partial_status?.message || (rec.partial?.t_until_ms ? `Até ${formatStamp(rec.partial.t_until_ms)}` : "Resumo incremental")}
        </span>
        <Button size="sm" variant="secondary" disabled={!rec.active || partialBusy || Boolean(rec.suggest?.budget_stopped)} onClick={onTrigger}>
          <RefreshCw className={`h-3 w-3 ${partialBusy ? "animate-spin" : ""}`} /> Atualizar resumo agora
        </Button>
      </div>
      {rec.partial?.text ? (
        <MarkdownView text={rec.partial.text} />
      ) : (
        <p className="py-5 text-center text-sm leading-5 text-[var(--text-muted)]">
          O resumo parcial da reunião aparece aqui conforme as legendas chegam.
        </p>
      )}
    </div>
  );
}

interface DrawerFeedHandlers {
  refresh: () => void;
  dirtyRef: { current: boolean };
  ctrlRef: { current: AbortController | null };
  setStreamOpts: (fn: (prev: SuggestOptionItem[]) => SuggestOptionItem[]) => void;
  setStreamScreen: (val: ScreenPreviewState | null) => void;
  setNameHint: (val: boolean) => void;
  setPartialBusy: (val: boolean) => void;
}

function useDrawerFeed(h: DrawerFeedHandlers) {
  const { refresh, dirtyRef, ctrlRef, setStreamOpts, setStreamScreen, setNameHint, setPartialBusy } = h;
  useEffect(() => {
    document.documentElement.classList.add("overlay-transparent");
    document.body.classList.add("overlay-transparent");
    const stopFeed = startRecordingFeed();
    const onVisibility = () => { if (document.visibilityState === "visible" && dirtyRef.current) refresh(); };
    document.addEventListener("visibilitychange", onVisibility);
    const clearStream = () => { setStreamOpts(() => []); setStreamScreen(null); };
    const offs = [
      onEvent("live.caption", (d) => applyCaptionEvent(d as unknown as LiveCaptionRow)),
      onEvent("live.state", (d) => recordingStore.patch({ live_status: String(d.state || "") })),
      onEvent("partial.state", (d) => { recordingStore.patch({ partial_status: d as RecordingState["partial_status"] }); setPartialBusy(d.state === "running"); }),
      onEvent("partial.updated", (d) => {
        recordingStore.set((cur) => ({ ...cur, partial: { id: Number(d.summary_id || 0), t_until_ms: (d.t_until_ms as number | null) ?? null, text: String(d.text || ""), created_at: null } }));
      }),
      onEvent("suggest.option", (d) => setStreamOpts((prev) => [...prev, d as unknown as SuggestOptionItem])),
      onEvent("suggest.screen", (d) => setStreamScreen(d as unknown as ScreenPreviewState)),
      onEvent("suggest.hint", () => setNameHint(true)),
      onEvent("suggest.state", (d) => recordingStore.set((cur) => (cur.suggest ? { ...cur, suggest: { ...cur.suggest, budget_stopped: String(d.budget_stopped || "") } } : cur))),
      onEvent("suggest.done", () => { clearStream(); refresh(); }),
      onEvent("suggest.rated", (d) => applyRatedEvent(d)),
      onEvent("recording.stopped", () => { clearStream(); setPartialBusy(false); }),
      onEvent("recording.cancelled", () => { clearStream(); setPartialBusy(false); }),
    ];
    return () => {
      document.documentElement.classList.remove("overlay-transparent");
      document.body.classList.remove("overlay-transparent");
      document.removeEventListener("visibilitychange", onVisibility);
      ctrlRef.current?.abort();
      offs.forEach((fn) => fn());
      stopFeed();
    };
  }, [refresh, dirtyRef, ctrlRef, setStreamOpts, setStreamScreen, setNameHint, setPartialBusy]);
}

function useDrawerRefresh(
  setStreamOpts: (fn: (prev: SuggestOptionItem[]) => SuggestOptionItem[]) => void,
  setStreamScreen: (val: ScreenPreviewState | null) => void,
  setNameHint: (val: boolean) => void,
  setPartialBusy: (val: boolean) => void,
) {
  const dirtyRef = useRef(false);
  const ctrlRef = useRef<AbortController | null>(null);

  // Nunca dispara fetch quando o overlay está oculto; marca sujo para atualizar ao reaparecer (F6.3, 1H.3)
  const refresh = useCallback(() => {
    if (document.visibilityState === "hidden") {
      dirtyRef.current = true;
      return;
    }
    dirtyRef.current = false;
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    void api.get<RecordingState>("/api/recording/state", { signal: ctrl.signal }).then((next) => {
      if (ctrl.signal.aborted) return;
      recordingStore.set(next);
      setNameHint(Boolean(next.suggest?.name_hint));
      if (!next.suggest?.in_flight) { setStreamOpts(() => []); setStreamScreen(null); }
      if (next.partial_status?.state !== "running") setPartialBusy(false);
    }).catch(() => {});
  }, [setStreamOpts, setStreamScreen, setNameHint, setPartialBusy]);

  return { refresh, dirtyRef, ctrlRef };
}

function DrawerErrorBanner({ error, onDismiss }: { error: { message: string; retry?: () => void } | null; onDismiss: () => void }) {
  if (!error) return null;
  return (
    <div role="alert" data-testid="drawer-action-error" className="mb-2.5 flex items-start justify-between gap-2 rounded-[6px] bg-[var(--danger-bg)] px-2.5 py-1.5 text-xs leading-4 text-[var(--danger-text)]">
      <span className="min-w-0 break-words">{error.message}</span>
      <div className="flex shrink-0 items-center gap-1">
        {error.retry && (
          <button type="button" onClick={error.retry} className="rounded-[4px] bg-[var(--bg-surface)] px-1.5 py-0.5 font-medium text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer">
            Tentar de novo
          </button>
        )}
        <button type="button" onClick={onDismiss} title="Fechar aviso" className="rounded-[4px] p-0.5 cursor-pointer">
          <X className="h-3 w-3" />
        </button>
      </div>
    </div>
  );
}

export function LiveDrawerOverlay() {
  useOverlayTheme();
  const rec = useRecording(selectDrawerState, sameDrawerState);
  const [tab, setTab] = useState<DrawerTab>("captions");
  const [collapsed, setCollapsed] = useState(false);
  const [streamOpts, setStreamOpts] = useState<SuggestOptionItem[]>([]);
  const [streamScreen, setStreamScreen] = useState<ScreenPreviewState | null>(null);
  const [nameHint, setNameHint] = useState(false);
  const [partialBusy, setPartialBusy] = useState(false);
  const [drawerError, setDrawerError] = useState<{ message: string; retry?: () => void } | null>(null);
  const { refresh, dirtyRef, ctrlRef } = useDrawerRefresh(setStreamOpts, setStreamScreen, setNameHint, setPartialBusy);

  useDrawerFeed({ refresh, dirtyRef, ctrlRef, setStreamOpts, setStreamScreen, setNameHint, setPartialBusy });
  useEffect(() => { void invokeTauri("resize_overlay", { label: "drawer", width: 400, height: collapsed ? 120 : 360 }).catch(() => {}); }, [collapsed]);

  const captions = rec.captions || [];
  const latest = captions[captions.length - 1];
  const markCaption = (note: string) => {
    setDrawerError(null);
    void api.post("/api/recording/mark", { note }).catch((e) => setDrawerError({ message: formatActionError("criar o marcador", e), retry: () => markCaption(note) }));
  };
  const triggerPartial = async () => {
    setDrawerError(null); setPartialBusy(true);
    try { await api.post("/api/recording/partial"); refresh(); }
    catch (e) { setPartialBusy(false); setDrawerError({ message: formatActionError("atualizar o resumo parcial", e), retry: () => void triggerPartial() }); }
  };

  return (
    <div className={collapsed ? "p-4 select-none" : "flex h-full flex-col p-4 select-none"}>
      <div className={`${collapsed ? "" : "min-h-0 flex-1 "}flex flex-col overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--overlay-bg)] shadow-[var(--shadow-overlay)]`}>
        <DrawerHeader badge={liveBadge(rec)} tab={tab} collapsed={collapsed} nameHint={nameHint} onSelectTab={(t) => { setTab(t); if (t === "suggest") setNameHint(false); }} onToggleCollapse={() => setCollapsed((c) => !c)} />
        {collapsed ? (
          <button type="button" onClick={() => setCollapsed(false)} className="truncate px-3 py-2 text-left text-sm leading-5 text-[var(--text-secondary)] cursor-pointer">
            {latest ? `${latest.label || (latest.channel === "L" ? "Você" : "Participante")}: ${latest.text}` : "Aguardando a primeira legenda…"}
          </button>
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto p-3">
            <DrawerErrorBanner error={drawerError} onDismiss={() => setDrawerError(null)} />
            {tab === "captions" && <CaptionsTab captions={captions} onMark={markCaption} />}
            {tab === "suggest" && <SuggestTabPanel rec={{ state: rec.active ? "recording" : "idle", ...rec }} streamOpts={streamOpts} streamScreen={streamScreen} onRefresh={refresh} />}
            {tab === "partial" && <PartialTab rec={rec} partialBusy={partialBusy} onTrigger={() => void triggerPartial()} />}
          </div>
        )}
      </div>
    </div>
  );
}
