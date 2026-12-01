import { api, onEvent } from "../api/client";
import type { AppStatus, RecordingState } from "../api/types";
import { createExternalStore, useStore } from "../lib/store";

const INITIAL_RECORDING: RecordingState = { state: "idle", active: false };

// Store externo da gravação ativa: ticks só re-renderizam quem lê os campos alterados (F6.3, 0B.4, contrato 4)
export const recordingStore = createExternalStore<RecordingState>(INITIAL_RECORDING);

function sameRecord<V>(a: Record<string, V> | undefined, b: Record<string, V> | undefined): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  const ka = Object.keys(a);
  if (ka.length !== Object.keys(b).length) return false;
  return ka.every((k) => Object.is(a[k], b[k]));
}

function applyTickPatch(cur: RecordingState, patch: Partial<RecordingState>): RecordingState {
  const next: RecordingState = { ...cur, active: patch.active ?? true };
  let changed = !Object.is(cur.active, next.active);
  for (const k of ["meeting_id", "elapsed_s", "paused", "muted", "markers"] as const) {
    if (k in patch && !Object.is(cur[k], patch[k])) {
      (next as unknown as Record<string, unknown>)[k] = patch[k];
      changed = true;
    }
  }
  if ("levels" in patch && !sameRecord(cur.levels, patch.levels)) {
    next.levels = patch.levels;
    changed = true;
  }
  if ("health" in patch && !sameRecord(cur.health, patch.health)) {
    next.health = patch.health;
    changed = true;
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
