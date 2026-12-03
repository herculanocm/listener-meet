import { useEffect, useRef, useState, type RefObject } from "react";
import { AlertTriangle, CheckCircle2, Disc3, Info, X } from "lucide-react";
import { api, invokeTauri, onEvent } from "../api/client";
import { acceptToast, createToastDedupeState, resetToastDedupe } from "../api/connection";
import type { AppStatus, PendingCallInfo, RecordingState, RecordingSummary } from "../api/types";
import { PostRecordingCard } from "../components/PostRecordingCard";
import { Button } from "../components/Primitives";
import { formatActionError } from "../lib/actionError";
import { clearPendingDeviceToast, consumePendingDeviceToasts, deviceLostMessage, isIslandVisible } from "../state/recording";
import { useOverlayTheme } from "./overlayTheme";

interface ToastItem {
  id: string;
  kind: "ready" | "info" | "warning" | "error";
  text: string;
  actionLabel?: string;
}

// 0.22.1 (D-132): a janela `toast` é destruída ao esconder (1D.4) e nasce depois do evento que a abriu. Ao montar, ela
// puxa os avisos recentes do serviço (com `id`, para não repetir o que chegar pelo SSE) e não reabre o cartão
// pós-gravação que o usuário já fechou (o id da reunião fica no localStorage, comum às janelas do app).
const DISMISSED_POST_KEY = "listener.postcard.dismissed";

function readDismissedPost(): string | null {
  try { return window.localStorage.getItem(DISMISSED_POST_KEY); } catch { return null; }
}

function rememberDismissedPost(meetingId: number | undefined): void {
  if (meetingId == null) return;
  try { window.localStorage.setItem(DISMISSED_POST_KEY, String(meetingId)); } catch { /* sem storage: o cartão pode voltar */ }
}

function fetchInitialCardState(
  mode: "toast" | "call-prompt",
  signal: AbortSignal,
  onCall: (c: PendingCallInfo | null) => void,
  onSummary: (s: RecordingSummary | null) => void,
  onToast: (data: Record<string, unknown>) => void,
  onReady: () => void,
) {
  const req = mode === "call-prompt"
    ? api.get<AppStatus>("/api/status", { signal }).then((st) => { if (!signal.aborted) onCall(st.pending_call ?? null); })
    : Promise.all([
        api.get<RecordingState>("/api/recording/state", { signal }).then((st) => {
          const s = st.last_summary;
          if (!signal.aborted && !st.active && s && String(s.meeting_id) !== readDismissedPost()) onSummary(s);
        }),
        api.get<{ toasts: Record<string, unknown>[] }>("/api/toasts/recent", { signal }).then((r) => {
          if (!signal.aborted) r.toasts.forEach(onToast);
        }),
      ]);
  void req.catch((err: unknown) => {
    if (!signal.aborted) console.error("listener: estado inicial dos cartões falhou", err);
  }).finally(() => { if (!signal.aborted) onReady(); });
}

function createToastControllers(
  setToasts: React.Dispatch<React.SetStateAction<ToastItem[]>>,
  timers: Map<string, number>,
) {
  let dedupe = createToastDedupeState();
  const scheduleDismiss = (id: string) => {
    const prev = timers.get(id);
    if (prev !== undefined) window.clearTimeout(prev);
    const tid = window.setTimeout(() => {
      timers.delete(id);
      setToasts((cur) => cur.filter((t) => t.id !== id));
    }, 6000);
    timers.set(id, tid);
  };
  const addToast = (data: Record<string, unknown>) => {
    const res = acceptToast(dedupe, data.id);
    if (!res.accepted) return;
    dedupe = res.next;
    const item: ToastItem = {
      id: res.key,
      kind: (data.kind as ToastItem["kind"]) || "info",
      text: String(data.text || ""),
      actionLabel: data.actionLabel ? String(data.actionLabel) : undefined,
    };
    setToasts((prev) => [item, ...prev].slice(0, 3));
    scheduleDismiss(item.id);
  };
  const addDeviceLost = (channel: string) => {
    const text = deviceLostMessage(channel);
    if (!text) return;
    const id = `device:${channel}`;
    const item: ToastItem = { id, kind: "warning", text };
    setToasts((prev) => (prev.some((t) => t.id === id) ? prev : [item, ...prev].slice(0, 3)));
    scheduleDismiss(id);
  };
  const removeDeviceLost = (channel: string) => {
    const id = `device:${channel}`;
    const prev = timers.get(id);
    if (prev !== undefined) { window.clearTimeout(prev); timers.delete(id); }
    setToasts((cur) => (cur.some((t) => t.id === id) ? cur.filter((t) => t.id !== id) : cur));
  };
  const resetDedupe = () => { dedupe = resetToastDedupe(dedupe); };
  return { addToast, addDeviceLost, removeDeviceLost, resetDedupe };
}

function useSystemCardsState(mode: "toast" | "call-prompt") {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [postSummary, setPostSummary] = useState<RecordingSummary | null>(null);
  const [callInfo, setCallInfo] = useState<PendingCallInfo | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const timers = new Map<string, number>();
    const ctrl = new AbortController();
    const tc = createToastControllers(setToasts, timers);
    fetchInitialCardState(mode, ctrl.signal, setCallInfo, setPostSummary, tc.addToast, () => {
      if (mode === "toast" && !isIslandVisible()) {
        consumePendingDeviceToasts().forEach(tc.addDeviceLost);
      }
      setReady(true);
    });
    const offs = [
      onEvent("connection.state", (d) => { if (d.connected === false) tc.resetDedupe(); }),
      onEvent("toast", (data) => { if (mode === "toast") tc.addToast(data); }),
      onEvent("recording.device", (d) => {
        if (mode !== "toast") return;
        const ch = typeof d.channel === "string" ? d.channel : "";
        if (!ch) return;
        if (d.kind === "device_back") {
          clearPendingDeviceToast(ch);
          tc.removeDeviceLost(ch);
        } else if (d.kind === "device_lost" && !isIslandVisible()) {
          clearPendingDeviceToast(ch);
          tc.addDeviceLost(ch);
        }
      }),
      onEvent("recording.stopped", (d) => { if (mode === "toast") setPostSummary(d as unknown as RecordingSummary); }),
      onEvent("recording.state", (d) => { if (mode === "toast" && Boolean(d.active)) setPostSummary(null); }),
      onEvent("call.detected", (d) => setCallInfo(d as unknown as PendingCallInfo)),
      onEvent("call.dismissed", (d) => {
        setCallInfo((prev) => (!d.exe || prev?.exe === d.exe ? null : prev));
        if (mode === "call-prompt") void invokeTauri("hide_overlay", { label: "call-prompt" }).catch(() => {});
      }),
    ];
    return () => { ctrl.abort(); timers.forEach((tid) => window.clearTimeout(tid)); timers.clear(); offs.forEach((fn) => fn()); };
  }, [mode]);

  return { toasts, setToasts, postSummary, setPostSummary, callInfo, ready };
}

function CallPromptCard({ callInfo, containerRef }: { callInfo: PendingCallInfo | null; containerRef: RefObject<HTMLDivElement | null> }) {
  const [callErr, setCallErr] = useState("");
  const label = callInfo?.label || "Teams";
  const exe = callInfo?.exe;
  const hidePrompt = () => void invokeTauri("hide_overlay", { label: "call-prompt" }).catch(() => {});
  const runCallAction = async (path: string, body: Record<string, unknown>, actionLabel: string, openMain = false) => {
    setCallErr("");
    try {
      await api.post(path, body);
      hidePrompt();
      if (openMain) void invokeTauri("focus_main", { section: "preflight" }).catch(() => {});
    } catch (err) {
      setCallErr(formatActionError(actionLabel, err));
    }
  };
  const dismiss = () => void runCallAction("/api/calls/dismiss", exe ? { exe } : {}, "dispensar o aviso");
  const ignoreApp = () => void runCallAction("/api/calls/ignore-app", exe ? { exe } : {}, "ignorar avisos deste app");
  const recordNow = () => void runCallAction("/api/calls/record", { ...(exe ? { exe } : {}), via: "aviso" }, "abrir a gravação", true);

  return (
    <div ref={containerRef} className="p-4 select-none">
      <div className="w-full rounded-[8px] border border-[var(--stroke-card)] bg-[var(--overlay-bg)] p-4 shadow-[var(--shadow-overlay)]">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] bg-[var(--accent-soft)] text-[var(--accent)]"><Disc3 className="h-4 w-4" /></div>
            <div>
              <div className="text-sm leading-5 font-semibold text-[var(--text)]">{callInfo?.reminder ? `Ainda sem gravar: ${label}` : `Reunião detectada no ${label}`}</div>
              <div className="text-xs leading-4 text-[var(--text-muted)]">{callInfo?.reminder ? `Áudio ativo há ${callInfo.seconds} s sem gravação.` : "O áudio está ativo sem gravação."}</div>
            </div>
          </div>
          <button type="button" onClick={dismiss} className="rounded-[4px] p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer"><X className="h-4 w-4" /></button>
        </div>
        {callErr && (
          <div role="alert" className="mt-2.5 rounded-[6px] bg-[var(--danger-bg)] px-2.5 py-1.5 text-xs leading-4 text-[var(--danger-text)]">
            {callErr}
          </div>
        )}
        <div className="mt-3 flex items-center justify-between gap-2">
          <button type="button" onClick={ignoreApp} className="truncate text-xs leading-4 text-[var(--text-muted)] hover:text-[var(--text)] underline cursor-pointer">Não avisar para {callInfo?.off_label || label}</button>
          <div className="flex shrink-0 gap-1.5">
            <Button size="sm" variant="ghost" onClick={dismiss}>Agora não</Button>
            <Button size="sm" variant="primary" onClick={recordNow}>Gravar agora</Button>
          </div>
        </div>
      </div>
    </div>
  );
}

function toastIcon(kind: ToastItem["kind"]) {
  if (kind === "ready") return <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[var(--success)]" />;
  if (kind === "error") return <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--danger-text)]" />;
  if (kind === "warning") return <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--warning)]" />;
  return <Info className="mt-0.5 h-4 w-4 shrink-0 text-[var(--info)]" />;
}

function ToastListCard({
  toasts,
  postSummary,
  containerRef,
  onDismissPost,
  onDismissToast,
  onOpenMeeting,
}: {
  toasts: ToastItem[];
  postSummary: RecordingSummary | null;
  containerRef: RefObject<HTMLDivElement | null>;
  onDismissPost: () => void;
  onDismissToast: (id: string) => void;
  onOpenMeeting: (meetingId: number) => void;
}) {
  return (
    <div ref={containerRef} className="flex flex-col justify-end gap-2 p-4 select-none">
      {postSummary && <PostRecordingCard summary={postSummary} compact onDismiss={onDismissPost} onOpen={onOpenMeeting} />}
      {toasts.map((t) => (
        <div key={t.id} className="flex items-start gap-2.5 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--overlay-bg)] p-3 shadow-[var(--shadow-overlay)]">
          {toastIcon(t.kind)}
          <div className="min-w-0 flex-1 text-sm leading-5 text-[var(--text)]">{t.text}</div>
          <button type="button" onClick={() => onDismissToast(t.id)} className="rounded-[4px] p-0.5 text-[var(--text-muted)] hover:text-[var(--text)] cursor-pointer">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
}

function useOverlayAutoResize(containerRef: RefObject<HTMLDivElement | null>, mode: "toast" | "call-prompt") {
  const lastHRef = useRef(0);
  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const syncSize = () => {
      const nextH = Math.ceil(el.getBoundingClientRect().height);
      if (nextH >= 48 && Math.abs(nextH - lastHRef.current) >= 4) {
        lastHRef.current = nextH;
        void invokeTauri("resize_overlay", { label: mode, width: 384, height: nextH }).catch(() => {});
      }
    };
    syncSize();
    const ro = new ResizeObserver(syncSize);
    ro.observe(el);
    return () => ro.disconnect();
  }, [containerRef, mode]);
}

export function SystemCardsOverlay({ mode }: { mode: "toast" | "call-prompt" }) {
  useOverlayTheme();
  const { toasts, setToasts, postSummary, setPostSummary, callInfo, ready } = useSystemCardsState(mode);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    document.documentElement.classList.add("overlay-transparent");
    document.body.classList.add("overlay-transparent");
    return () => { document.documentElement.classList.remove("overlay-transparent"); document.body.classList.remove("overlay-transparent"); };
  }, []);

  // Esconde a janela toast sempre que não houver nada visível ou o toast expirar (F6.3, 1H.5)
  useEffect(() => {
    if (mode === "toast" && ready && toasts.length === 0 && !postSummary) {
      void invokeTauri("hide_overlay", { label: "toast" }).catch(() => {});
    }
  }, [mode, ready, toasts.length, postSummary]);

  useOverlayAutoResize(containerRef, mode);

  if (mode === "call-prompt") return <CallPromptCard callInfo={callInfo} containerRef={containerRef} />;

  return (
    <ToastListCard
      toasts={toasts}
      postSummary={postSummary}
      containerRef={containerRef}
      onDismissPost={() => { rememberDismissedPost(postSummary?.meeting_id); setPostSummary(null); }}
      onDismissToast={(id) => setToasts((prev) => prev.filter((x) => x.id !== id))}
      onOpenMeeting={(mid) => { void invokeTauri("focus_main", { section: "meetings", meetingId: mid }).catch(() => {}); rememberDismissedPost(mid); setPostSummary(null); }}
    />
  );
}
