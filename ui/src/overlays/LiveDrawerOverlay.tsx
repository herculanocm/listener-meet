import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronUp, Flag, RefreshCw, X } from "lucide-react";
import { api, invokeTauri, subscribeEvents } from "../api/client";
import type { LiveCaptionRow, RecordingState, SuggestOptionItem } from "../api/types";
import { Badge, Button, MarkdownView } from "../components/Primitives";
import { formatStamp, speakerColor } from "../lib/format";
import { SuggestTabPanel, type ScreenPreviewState } from "./SuggestTabPanel";

const REFRESH_EVENTS = new Set([
  "recording.state",
  "recording.stopped",
  "recording.cancelled",
  "recording.marker",
  "live.state",
  "partial.state",
  "partial.updated",
  "suggest.done",
  "suggest.rated",
  "suggest.state",
]);

function liveBadge(rec: RecordingState): { label: string; tone: "success" | "info" | "warning" | "danger" | "neutral" } {
  const st = rec.live_status || (rec.active ? "live" : "off");
  if (st === "live") return { label: "Ao vivo", tone: "success" };
  if (st === "starting" || st === "restarting") return { label: "Iniciando…", tone: "info" };
  if (st === "degraded" || st === "skipping") return { label: st === "degraded" ? "Degradado" : "Pulando", tone: "warning" };
  if (st === "unavailable" || st === "crashed") return { label: st === "crashed" ? "Ao vivo caiu" : "Sem modelos", tone: "danger" };
  return { label: rec.active ? "Sem ao vivo" : "Aguardando", tone: "neutral" };
}

export function LiveDrawerOverlay() {
  const [rec, setRec] = useState<RecordingState>({ state: "idle", active: false, captions: [] });
  const [tab, setTab] = useState<"captions" | "suggest" | "partial">("captions");
  const [collapsed, setCollapsed] = useState(false);
  const [streamOpts, setStreamOpts] = useState<SuggestOptionItem[]>([]);
  const [streamScreen, setStreamScreen] = useState<ScreenPreviewState | null>(null);
  const [nameHint, setNameHint] = useState(false);
  const [partialBusy, setPartialBusy] = useState(false);

  const refresh = useCallback(() => {
    api.get<RecordingState>("/api/recording/state").then((next) => {
      setRec(next);
      setNameHint(Boolean(next.suggest?.name_hint));
      if (!next.suggest?.in_flight) {
        setStreamOpts([]);
        setStreamScreen(null);
      }
      if (next.partial_status?.state !== "running") setPartialBusy(false);
    }).catch(() => {});
  }, []);

  useEffect(() => {
    document.documentElement.classList.add("overlay-transparent");
    document.body.classList.add("overlay-transparent");
    refresh();
    const onVisibility = () => {
      if (!document.hidden) refresh();
    };
    document.addEventListener("visibilitychange", onVisibility);
    let unsub: (() => void) | null = null;
    subscribeEvents((name, data) => {
      if (name === "live.caption") {
        const cap = data as unknown as LiveCaptionRow;
        setRec((prev) => {
          const list = prev.captions || [];
          if (cap.id && list.some((c) => c.id === cap.id)) return prev;
          return { ...prev, captions: [...list.slice(-79), cap] };
        });
      } else if (name === "suggest.option") {
        setStreamOpts((prev) => [...prev, data as unknown as SuggestOptionItem]);
      } else if (name === "suggest.screen") {
        setStreamScreen(data as unknown as ScreenPreviewState);
      } else if (name === "suggest.hint") {
        setNameHint(true);
      } else if (REFRESH_EVENTS.has(name)) {
        refresh();
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => {
      document.documentElement.classList.remove("overlay-transparent");
      document.body.classList.remove("overlay-transparent");
      document.removeEventListener("visibilitychange", onVisibility);
      unsub?.();
    };
  }, [refresh]);

  useEffect(() => {
    void invokeTauri("resize_overlay", { label: "drawer", width: 384, height: collapsed ? 88 : 340 }).catch(() => {});
  }, [collapsed]);

  const captions = rec.captions || [];
  const latest = captions[captions.length - 1];
  const badge = liveBadge(rec);

  const triggerPartial = async () => {
    setPartialBusy(true);
    try {
      await api.post("/api/recording/partial");
      refresh();
    } catch {
      setPartialBusy(false);
    }
  };

  return (
    <div className={collapsed ? "p-1.5 select-none" : "flex h-full flex-col p-1.5 select-none"}>
      <div
        className={
          collapsed
            ? "flex flex-col overflow-hidden rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
            : "flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
        }
      >
        <header data-tauri-drag-region className="flex items-center justify-between gap-2 border-b border-[var(--border)] px-3 py-2">
          <div className="flex items-center gap-2">
            <Badge tone={badge.tone}>{badge.label}</Badge>
            {!collapsed && (
              <div className="flex gap-0.5 text-xs">
                {([
                  { id: "captions", label: "Legendas" },
                  { id: "suggest", label: nameHint ? "Sugestões · você" : "Sugestões" },
                  { id: "partial", label: "Parcial" },
                ] as const).map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => {
                      setTab(t.id);
                      if (t.id === "suggest") setNameHint(false);
                    }}
                    className={`rounded-md px-2 py-1 font-medium cursor-pointer ${
                      tab === t.id
                        ? "bg-[var(--bg-selected)] text-[var(--accent)]"
                        : t.id === "suggest" && nameHint
                          ? "bg-[var(--warning-bg)] text-[var(--warning)]"
                          : "text-[var(--text-secondary)]"
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setCollapsed((c) => !c)}
              title={collapsed ? "Expandir drawer" : "Recolher para 1 linha"}
              className="flex h-7 w-7 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              {collapsed ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </button>
            <button
              type="button"
              onClick={() => void invokeTauri("hide_overlay", { label: "drawer" }).catch(() => {})}
              title="Esconder drawer"
              className="flex h-7 w-7 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </header>

        {collapsed ? (
          <button
            type="button"
            onClick={() => setCollapsed(false)}
            className="truncate px-3 py-2 text-left text-xs text-[var(--text-secondary)] cursor-pointer"
          >
            {latest ? `${latest.label || (latest.channel === "L" ? "Você" : "Participante")}: ${latest.text}` : "Aguardando a primeira legenda…"}
          </button>
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto p-3">
            {tab === "captions" && (
              <div className="space-y-2">
                {captions.length === 0 ? (
                  <p className="py-5 text-center text-xs text-[var(--text-muted)]">Aguardando a primeira legenda…</p>
                ) : (
                  captions.map((c, idx) => {
                    const mine = c.channel === "L";
                    const who = c.label || (mine ? "Você" : "Participante");
                    return (
                      <div key={c.id || `${c.t_start_ms}-${idx}`} className={`flex flex-col ${mine ? "items-end" : "items-start"}`}>
                        <div className="mb-0.5 flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                          {!mine && <span className="h-2 w-2 rounded-full" style={{ background: speakerColor(who) }} />}
                          <span className="font-medium text-[var(--text-secondary)]">{who}</span>
                          <span className="font-mono tabular-nums">{formatStamp(c.t_start_ms)}</span>
                        </div>
                        <div
                          onClick={() => api.post("/api/recording/mark", { note: `${who}: ${c.text.slice(0, 120)}` })}
                          title="Clique para criar um marcador com esta fala"
                          className={`group max-w-[88%] cursor-pointer rounded-2xl px-3 py-2 text-xs leading-relaxed ${
                            mine ? "bg-[var(--accent)] text-[var(--on-accent)]" : "border border-[var(--border)] bg-[var(--bg-surface)] text-[var(--text)]"
                          }`}
                        >
                          {c.text}
                          <Flag className="ml-1.5 inline h-3 w-3 opacity-0 transition-opacity group-hover:opacity-70" />
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            )}

            {tab === "suggest" && (
              <SuggestTabPanel rec={rec} streamOpts={streamOpts} streamScreen={streamScreen} onRefresh={refresh} />
            )}

            {tab === "partial" && (
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-[var(--text-muted)]">
                    {rec.partial_status?.message || (rec.partial?.t_until_ms ? `Até ${formatStamp(rec.partial.t_until_ms)}` : "Resumo incremental")}
                  </span>
                  <Button size="sm" variant="secondary" disabled={!rec.active || partialBusy || Boolean(rec.suggest?.budget_stopped)} onClick={triggerPartial}>
                    <RefreshCw className={`h-3 w-3 ${partialBusy ? "animate-spin" : ""}`} /> Atualizar resumo agora
                  </Button>
                </div>
                {rec.partial?.text ? (
                  <MarkdownView text={rec.partial.text} />
                ) : (
                  <p className="py-5 text-center text-xs text-[var(--text-muted)]">
                    O resumo parcial da reunião aparece aqui conforme as legendas chegam.
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
