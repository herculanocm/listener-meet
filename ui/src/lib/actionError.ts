import { useSyncExternalStore } from "react";

export interface UiToast {
  id: string;
  message: string;
  retry?: () => void;
}

const MAX_REASON_LEN = 140;
const AUTO_DISMISS_MS = 6500;
const AUTO_DISMISS_RETRY_MS = 9000;

let seq = 0;
let toasts: UiToast[] = [];
const listeners = new Set<() => void>();
const timers = new Map<string, number>();

function emit(): void {
  listeners.forEach((fn) => fn());
}

export function extractErrorReason(err: unknown): string {
  if (err instanceof Error) {
    const raw = err.message.trim();
    if (raw) return raw.length > MAX_REASON_LEN ? `${raw.slice(0, MAX_REASON_LEN - 1)}…` : raw;
  } else if (typeof err === "string" && err.trim()) {
    const raw = err.trim();
    return raw.length > MAX_REASON_LEN ? `${raw.slice(0, MAX_REASON_LEN - 1)}…` : raw;
  }
  return "";
}

// Formata falhas de ação no padrão U-220: "Não foi possível <ação>: <motivo curto>"
export function formatActionError(action: string, err: unknown): string {
  const reason = extractErrorReason(err);
  if (!reason) return `Não foi possível ${action}.`;
  if (reason.toLowerCase().startsWith("não foi possível ")) return reason;
  return `Não foi possível ${action}: ${reason}`;
}

export function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === "AbortError";
}

export function dismissUiToast(id: string): void {
  const tid = timers.get(id);
  if (tid !== undefined) {
    window.clearTimeout(tid);
    timers.delete(id);
  }
  const next = toasts.filter((t) => t.id !== id);
  if (next.length !== toasts.length) {
    toasts = next;
    emit();
  }
}

export function pushErrorToast(action: string, err: unknown, retry?: () => void): string {
  const id = `ui-err-${++seq}`;
  const message = formatActionError(action, err);
  toasts = [...toasts.slice(-3), { id, message, retry }];
  emit();
  if (typeof window !== "undefined") {
    const ms = retry ? AUTO_DISMISS_RETRY_MS : AUTO_DISMISS_MS;
    timers.set(id, window.setTimeout(() => dismissUiToast(id), ms));
  }
  return id;
}

export function useUiToasts(): readonly UiToast[] {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => toasts,
    () => toasts,
  );
}
