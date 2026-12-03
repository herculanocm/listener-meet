import { useCallback, useSyncExternalStore } from "react";

export interface SegmentSpan {
  segment_id: number;
  t_start_ms: number;
  t_end_ms: number;
}

export interface PlayerTimeSnapshot {
  currentMs: number;
  activeSegmentId: number | null;
}

export interface PlayerTimeStore {
  get: () => PlayerTimeSnapshot;
  setSegments: (segments: readonly SegmentSpan[]) => void;
  setTime: (ms: number) => void;
  reset: () => void;
  subscribe: (listener: () => void) => () => void;
  subscribeActive: (listener: () => void) => () => void;
  subscribeSegment: (segmentId: number, listener: () => void) => () => void;
}

// Busca binária O(log n) da fala ativa em lista ordenada por t_start_ms (F6.3, 1F.3)
export function findActiveSegmentId(segments: readonly SegmentSpan[], ms: number): number | null {
  const len = segments.length;
  if (len === 0 || ms < 0) return null;
  let lo = 0;
  let hi = len - 1;
  let candidate = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    if (segments[mid].t_start_ms <= ms) {
      candidate = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  if (candidate < 0) return null;
  if (ms <= segments[candidate].t_end_ms) return segments[candidate].segment_id;

  const floor = Math.max(0, candidate - 8);
  for (let i = candidate - 1; i >= floor; i--) {
    if (segments[i].t_start_ms <= ms && ms <= segments[i].t_end_ms) return segments[i].segment_id;
  }
  return null;
}

function notifySegmentSet(map: Map<number, Set<() => void>>, id: number | null): void {
  if (id == null) return;
  const set = map.get(id);
  if (!set) return;
  for (const fn of [...set]) fn();
}

function addSegmentListener(map: Map<number, Set<() => void>>, id: number, fn: () => void): () => void {
  let set = map.get(id);
  if (!set) {
    set = new Set();
    map.set(id, set);
  }
  set.add(fn);
  return () => {
    const cur = map.get(id);
    if (!cur) return;
    cur.delete(fn);
    if (cur.size === 0) map.delete(id);
  };
}

// Store externo de posição do player: notifica apenas a linha que ganha e a que perde ativo (F6.3, 1F.3)
export function createPlayerTimeStore(): PlayerTimeStore {
  let snapshot: PlayerTimeSnapshot = { currentMs: 0, activeSegmentId: null };
  let segments: readonly SegmentSpan[] = [];
  const listeners = new Set<() => void>();
  const activeListeners = new Set<() => void>();
  const segmentListeners = new Map<number, Set<() => void>>();

  const updateActive = (ms: number) => {
    const prevId = snapshot.activeSegmentId;
    const nextId = findActiveSegmentId(segments, ms);
    if (ms === snapshot.currentMs && prevId === nextId) return;
    snapshot = { currentMs: ms, activeSegmentId: nextId };
    if (prevId !== nextId) {
      notifySegmentSet(segmentListeners, prevId);
      notifySegmentSet(segmentListeners, nextId);
      for (const fn of [...activeListeners]) fn();
    }
    for (const fn of [...listeners]) fn();
  };

  return {
    get: () => snapshot,
    setSegments: (nextSegments) => { segments = nextSegments; updateActive(snapshot.currentMs); },
    setTime: (ms) => { updateActive(ms); },
    reset: () => { segments = []; updateActive(0); },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    subscribeActive: (listener) => {
      activeListeners.add(listener);
      return () => { activeListeners.delete(listener); };
    },
    subscribeSegment: (segmentId, listener) => addSegmentListener(segmentListeners, segmentId, listener),
  };
}

export const playerTimeStore = createPlayerTimeStore();

export function usePlayerTime(store: PlayerTimeStore = playerTimeStore): number {
  const subscribe = useCallback((cb: () => void) => store.subscribe(cb), [store]);
  return useSyncExternalStore(subscribe, () => store.get().currentMs);
}

export function useActiveSegmentId(store: PlayerTimeStore = playerTimeStore): number | null {
  const subscribe = useCallback((cb: () => void) => store.subscribeActive(cb), [store]);
  return useSyncExternalStore(subscribe, () => store.get().activeSegmentId);
}

export function useIsSegmentActive(segmentId: number, store: PlayerTimeStore = playerTimeStore): boolean {
  const subscribe = useCallback((cb: () => void) => store.subscribeSegment(segmentId, cb), [store, segmentId]);
  return useSyncExternalStore(subscribe, () => store.get().activeSegmentId === segmentId);
}
