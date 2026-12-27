import { api, onEvent } from "../api/client";
import type { AppStatus, RecordingState } from "../api/types";
import { createExternalStore, useStore } from "../lib/store";

const INITIAL_RECORDING: RecordingState = { state: "idle", active: false };
const DEVICE_TOAST_TTL_MS = 10_000;

export const ISLAND_VISIBLE_KEY = "listener.island.visible";
const DEVICE_TOAST_PENDING_KEY = "listener.toast.device_lost";

// Mensagens exatas do alerta de canal desconectado na ilha e no toast (F6.6, U-219)
export function deviceLostMessage(channel: string): string | null {
  if (channel === "L") return "Microfone desconectado: gravando silêncio até ele voltar.";
  if (channel === "R") return "Saída de áudio desconectada: gravando silêncio até ela voltar.";
  return null;
}

export function isIslandVisible(): boolean {
  try {
    return window.localStorage.getItem(ISLAND_VISIBLE_KEY) === "1";
  } catch {
    return false;
  }
}

export function setIslandVisible(visible: boolean): void {
  try {
    window.localStorage.setItem(ISLAND_VISIBLE_KEY, visible ? "1" : "0");
  } catch {
    // sem storage disponível
  }
}

function readPendingDeviceMap(): Record<string, number> {
  try {
    const raw = window.localStorage.getItem(DEVICE_TOAST_PENDING_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === "object" ? (parsed as Record<string, number>) : {};
  } catch {
    return {};
  }
}

function writePendingDeviceMap(map: Record<string, number>): void {
  try {
    if (Object.keys(map).length === 0) window.localStorage.removeItem(DEVICE_TOAST_PENDING_KEY);
    else window.localStorage.setItem(DEVICE_TOAST_PENDING_KEY, JSON.stringify(map));
  } catch {
    // sem storage disponível
  }
}

// Fila curta no localStorage para a janela `toast` criada após o evento no Tauri não perder o aviso U-219 (D-144)
export function queuePendingDeviceToast(channel: string): void {
  if (channel !== "L" && channel !== "R") return;
  const map = readPendingDeviceMap();
  map[channel] = Date.now();
  writePendingDeviceMap(map);
}

export function clearPendingDeviceToast(channel: string): void {
  if (channel !== "L" && channel !== "R") return;
  const map = readPendingDeviceMap();
  if (!(channel in map)) return;
  delete map[channel];
  writePendingDeviceMap(map);
}

export function consumePendingDeviceToasts(): string[] {
  const map = readPendingDeviceMap();
  const now = Date.now();
  writePendingDeviceMap({});
  return (["L", "R"] as const).filter((ch) => {
    const ts = map[ch];
    return typeof ts === "number" && now - ts >= 0 && now - ts <= DEVICE_TOAST_TTL_MS;
  });
}

// Store externo da gravação ativa: ticks só re-renderizam quem lê os campos alterados (F6.3, 0B.4, contrato 4)
export const recordingStore = createExternalStore<RecordingState>(INITIAL_RECORDING);

function sameRecord<V>(a: Record<string, V> | undefined, b: Record<string, V> | undefined): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  const ka = Object.keys(a);
  if (ka.length !== Object.keys(b).length) return false;
  return ka.every((k) => Object.is(a[k], b[k]));
}

function sameList(a: readonly string[] | undefined, b: readonly string[] | undefined): boolean {
  const la = a ?? [];
  const lb = b ?? [];
  return la.length === lb.length && la.every((v, i) => v === lb[i]);
}

function normalizeLostChannels(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const out: string[] = [];
  for (const item of raw) {
    if ((item === "L" || item === "R") && !out.includes(item)) out.push(item);
  }
  return out;
}

function applyDeviceEvent(cur: RecordingState, data: Record<string, unknown>): RecordingState {
  const ch = data.channel === "L" || data.channel === "R" ? data.channel : null;
  const kind = typeof data.kind === "string" ? data.kind : "";
  if (!ch) return cur;
  const prev = cur.lost_channels ?? [];
  if (kind === "device_lost") {
    return prev.includes(ch) ? cur : { ...cur, lost_channels: [...prev, ch] };
  }
  if (kind === "device_back") {
    return prev.includes(ch) ? { ...cur, lost_channels: prev.filter((c) => c !== ch) } : cur;
  }
  return cur;
}

function applyTickPatch(cur: RecordingState, patch: Partial<RecordingState>): RecordingState {
  const next: RecordingState = { ...cur, active: patch.active ?? true };
  let changed = !Object.is(cur.active, next.active);
  const fields = [
    "meeting_id", "elapsed_s", "paused", "muted", "mute_warning", "retry_unmute", "markers",
    "capture_failed", "capture_warning", "source_kind", "source_pid", "source_label",
  ] as const;
  for (const k of fields) {
    if (k in patch && !Object.is(cur[k], patch[k])) {
      (next as unknown as Record<string, unknown>)[k] = patch[k];
      changed = true;
    }
  }
  for (const k of ["levels", "processed_ms", "persisted_ms"] as const) {
    if (k in patch && !sameRecord(cur[k], patch[k])) {
      next[k] = patch[k];
      changed = true;
    }
  }
  if ("health" in patch && !sameRecord(cur.health, patch.health)) {
    next.health = patch.health;
    changed = true;
  }
  if ("lost_channels" in patch) {
    const nextLost = normalizeLostChannels(patch.lost_channels);
    if (!sameList(cur.lost_channels, nextLost)) {
      next.lost_channels = nextLost;
      changed = true;
    }
  }
  return changed ? next : cur;
}

export function useRecording<S = RecordingState>(
  selector?: (state: RecordingState) => S,
  isEqual?: (a: S, b: S) => boolean,
): S {
  return useStore(recordingStore, selector, isEqual);
}

let feedRefs = 0;
let stopFeedCleanup: (() => void) | null = null;

function bindRecordingFeed(): () => void {
  const initCtrl = new AbortController();
  let resyncCtrl: AbortController | null = null;

  void api.get<AppStatus>("/api/status", { signal: initCtrl.signal }).then((st) => {
    if (!initCtrl.signal.aborted && st?.recording) recordingStore.set(st.recording);
  }).catch(() => {});

  const offState = onEvent("recording.state", (d) => recordingStore.set(d as unknown as RecordingState));
  const offTick = onEvent("recording.tick", (d) => recordingStore.set((c) => applyTickPatch(c, d as Partial<RecordingState>)));
  const offDevice = onEvent("recording.device", (d) => recordingStore.set((c) => applyDeviceEvent(c, d)));
  const offScreen = onEvent("screen.state", (d) => recordingStore.patch(d as Partial<RecordingState>));
  const offResync = onEvent("resync", () => {
    resyncCtrl?.abort();
    resyncCtrl = new AbortController();
    const sig = resyncCtrl.signal;
    void api.get<RecordingState>("/api/recording/state", { signal: sig }).then((rec) => {
      if (!sig.aborted) recordingStore.set(rec);
    }).catch(() => {});
  });

  return () => {
    initCtrl.abort();
    resyncCtrl?.abort();
    offState();
    offTick();
    offDevice();
    offScreen();
    offResync();
  };
}

// Lê /api/status na inicialização e assina recording.state, recording.tick e resync (contrato 4)
export function startRecordingFeed(): () => void {
  feedRefs += 1;
  if (!stopFeedCleanup) stopFeedCleanup = bindRecordingFeed();

  let released = false;
  return () => {
    if (released) return;
    released = true;
    feedRefs = Math.max(0, feedRefs - 1);
    if (feedRefs === 0 && stopFeedCleanup) {
      stopFeedCleanup();
      stopFeedCleanup = null;
    }
  };
}
