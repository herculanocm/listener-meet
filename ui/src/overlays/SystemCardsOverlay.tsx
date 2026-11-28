import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, Disc3, Info, X } from "lucide-react";
import { api, invokeTauri, subscribeEvents } from "../api/client";
import type { AppStatus, PendingCallInfo, RecordingState, RecordingSummary } from "../api/types";
import { PostRecordingCard } from "../components/PostRecordingCard";
import { Button } from "../components/Primitives";

interface ToastItem {
  id: string;
  kind: "ready" | "info" | "error";
  text: string;
  actionLabel?: string;
}

export function SystemCardsOverlay({ mode }: { mode: "toast" | "call-prompt" }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [postSummary, setPostSummary] = useState<RecordingSummary | null>(null);
  const [callInfo, setCallInfo] = useState<PendingCallInfo | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const lastHRef = useRef(0);

  useEffect(() => {
    document.documentElement.classList.add("overlay-transparent");
    document.body.classList.add("overlay-transparent");
    if (mode === "call-prompt") {
      api.get<AppStatus>("/api/status").then((st) => setCallInfo(st.pending_call ?? null)).catch(() => {});
    } else {
      api
        .get<RecordingState>("/api/recording/state")
        .then((st) => {
          if (!st.active && st.last_summary) setPostSummary(st.last_summary);
        })
        .catch(() => {});
    }
    let unsub: (() => void) | null = null;
    subscribeEvents((name, data) => {
      if (name === "toast") {
        const item: ToastItem = {
          id: `${Date.now()}-${Math.random()}`,
          kind: (data.kind as ToastItem["kind"]) || "info",
          text: String(data.text || ""),
          actionLabel: data.actionLabel ? String(data.actionLabel) : undefined,
        };
        setToasts((prev) => [item, ...prev].slice(0, 3));
        window.setTimeout(() => {
          setToasts((prev) => prev.filter((t) => t.id !== item.id));
        }, 6000);
      } else if (name === "recording.stopped" && mode === "toast") {
        setPostSummary(data as unknown as RecordingSummary);
      } else if (name === "recording.state" && mode === "toast" && Boolean((data as { active?: boolean }).active)) {
        setPostSummary(null);
      } else if (name === "call.detected") {
        setCallInfo(data as unknown as PendingCallInfo);
      } else if (name === "call.dismissed") {
        setCallInfo((prev) => (!data.exe || prev?.exe === data.exe ? null : prev));
        if (mode === "call-prompt") {
          void invokeTauri("hide_overlay", { label: "call-prompt" });
        }
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => {
      document.documentElement.classList.remove("overlay-transparent");
      document.body.classList.remove("overlay-transparent");
      unsub?.();
    };
  }, [mode]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const syncSize = () => {
      const nextH = Math.ceil(el.getBoundingClientRect().height);
      if (nextH >= 48 && Math.abs(nextH - lastHRef.current) >= 4) {
        lastHRef.current = nextH;
        void invokeTauri("resize_overlay", { label: mode, width: 364, height: nextH }).catch(() => {});
      }
    };
    syncSize();
    const ro = new ResizeObserver(syncSize);
    ro.observe(el);
    return () => ro.disconnect();
  }, [mode]);

  if (mode === "call-prompt") {
    const label = callInfo?.label || "Teams";
    const offLabel = callInfo?.off_label || label;
    const exe = callInfo?.exe;
    const dismiss = () => {
      api.post("/api/calls/dismiss", exe ? { exe } : {}).catch(() => {});
      void invokeTauri("hide_overlay", { label: "call-prompt" });
    };
    const ignoreApp = () => {
      api.post("/api/calls/ignore-app", exe ? { exe } : {}).catch(() => {});
      void invokeTauri("hide_overlay", { label: "call-prompt" });
    };
    const recordNow = () => {
      api.post("/api/calls/record", { ...(exe ? { exe } : {}), via: "aviso" }).catch(() => {});
      void invokeTauri("hide_overlay", { label: "call-prompt" });
      void invokeTauri("focus_main", { section: "preflight" });
    };

    return (
      <div ref={containerRef} className="p-1.5 select-none">
        <div className="w-full rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-4 shadow-[var(--shadow-float)]">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent)]">
                <Disc3 className="h-4.5 w-4.5" />
              </div>
              <div>
                <div className="text-sm font-semibold text-[var(--text)]">
                  {callInfo?.reminder ? `Ainda sem gravar: ${label}` : `Reunião detectada no ${label}`}
                </div>
                <div className="text-xs text-[var(--text-muted)]">
                  {callInfo?.reminder ? `Áudio ativo há ${callInfo.seconds} s sem gravação.` : "O áudio está ativo sem gravação."}
                </div>
              </div>
            </div>
            <button
              type="button"
              onClick={dismiss}
              className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="mt-3 flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={ignoreApp}
              className="truncate text-[11px] text-[var(--text-muted)] hover:text-[var(--text)] underline cursor-pointer"
            >
              Não avisar para {offLabel}
            </button>
            <div className="flex shrink-0 gap-1.5">
              <Button size="sm" variant="ghost" onClick={dismiss}>
                Agora não
              </Button>
              <Button size="sm" variant="primary" onClick={recordNow}>
                Gravar agora
              </Button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  const dismissPost = () => {
    setPostSummary(null);
    if (toasts.length === 0) {
      void invokeTauri("hide_overlay", { label: "toast" });
    }
  };

  return (
    <div ref={containerRef} className="flex flex-col justify-end gap-2 p-1.5 select-none">
      {postSummary && (
        <PostRecordingCard
          summary={postSummary}
          compact
          onDismiss={dismissPost}
          onOpen={(mid) => {
            void invokeTauri("focus_main", { section: "meetings", meetingId: mid });
            dismissPost();
          }}
        />
      )}
      {toasts.map((t) => (
        <div
          key={t.id}
          className="flex items-start gap-2.5 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-3 shadow-[var(--shadow-float)]"
        >
          {t.kind === "ready" ? (
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[var(--success)]" />
          ) : t.kind === "error" ? (
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--danger)]" />
          ) : (
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-[var(--info)]" />
          )}
          <div className="min-w-0 flex-1 text-xs text-[var(--text)]">{t.text}</div>
          <button
            type="button"
            onClick={() => {
              const remaining = toasts.filter((x) => x.id !== t.id);
              setToasts(remaining);
              if (remaining.length === 0 && !postSummary) {
                void invokeTauri("hide_overlay", { label: "toast" });
              }
            }}
            className="text-[var(--text-muted)] hover:text-[var(--text)] cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
}
