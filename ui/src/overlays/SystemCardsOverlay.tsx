import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Disc3, Info, X } from "lucide-react";
import { invokeTauri, subscribeEvents } from "../api/client";
import { Button } from "../components/Primitives";

interface ToastItem {
  id: string;
  kind: "ready" | "info" | "error";
  text: string;
  actionLabel?: string;
}

export function SystemCardsOverlay({ mode }: { mode: "toast" | "call-prompt" }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [callApp, setCallApp] = useState<string>("Teams");

  useEffect(() => {
    document.body.classList.add("overlay-transparent");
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
      }
      if (name === "call.detected" && data.label) {
        setCallApp(String(data.label));
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => {
      document.body.classList.remove("overlay-transparent");
      unsub?.();
    };
  }, []);

  if (mode === "call-prompt") {
    return (
      <div className="p-2 select-none">
        <div className="w-[356px] rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)]/95 p-4 shadow-[var(--shadow-float)] backdrop-blur-xl">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent)]">
                <Disc3 className="h-4.5 w-4.5" />
              </div>
              <div>
                <div className="text-sm font-semibold text-[var(--text)]">Reunião detectada no {callApp}</div>
                <div className="text-xs text-[var(--text-muted)]">O áudio está ativo sem gravação.</div>
              </div>
            </div>
            <button
              type="button"
              onClick={() => invokeTauri("hide_overlay", { label: "call-prompt" })}
              className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="mt-3 flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => invokeTauri("hide_overlay", { label: "call-prompt" })}>
              Agora não
            </Button>
            <Button size="sm" variant="primary" onClick={() => invokeTauri("focus_main", { section: "preflight" })}>
              Gravar agora
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col justify-end gap-2 p-2 select-none">
      {toasts.map((t) => (
        <div
          key={t.id}
          className="flex items-start gap-2.5 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)]/95 p-3 shadow-[var(--shadow-float)] backdrop-blur-xl"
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
            onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}
            className="text-[var(--text-muted)] hover:text-[var(--text)] cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
}
