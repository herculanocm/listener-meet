import { useCallback, useRef, useSyncExternalStore } from "react";

// Store externo mínimo sobre useSyncExternalStore para evitar re-renders do shell (F6.3, 0B.4, contrato 4)
export interface ExternalStore<T> {
  get: () => T;
  set: (next: T | ((prev: T) => T)) => void;
  patch: (partial: Partial<T>) => void;
  subscribe: (listener: () => void) => () => void;
}

export function createExternalStore<T extends object>(initial: T): ExternalStore<T> {
  let state = initial;
  const listeners = new Set<() => void>();

  const emit = () => {
    for (const listener of [...listeners]) listener();
  };

  return {
    get: () => state,
    set: (next) => {
      const resolved = typeof next === "function" ? (next as (prev: T) => T)(state) : next;
      if (Object.is(resolved, state)) return;
      state = resolved;
      emit();
    },
    patch: (partial) => {
      let changed = false;
      const keys = Object.keys(partial) as (keyof T)[];
      for (const k of keys) {
        if (!Object.is(state[k], partial[k])) {
          changed = true;
          break;
        }
      }
      if (!changed) return;
      state = { ...state, ...partial };
      emit();
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

export function useStore<T extends object, S = T>(
  store: ExternalStore<T>,
  selector?: (state: T) => S,
  isEqual: (a: S, b: S) => boolean = Object.is,
): S {
  const cacheRef = useRef<{ has: boolean; state: T; selector: ((state: T) => S) | undefined; slice: S } | null>(null);

  const getSnapshot = useCallback((): S => {
    const state = store.get();
    if (cacheRef.current && Object.is(cacheRef.current.state, state) && Object.is(cacheRef.current.selector, selector)) {
      return cacheRef.current.slice;
    }
    const nextSlice = selector ? selector(state) : (state as unknown as S);
    if (cacheRef.current && cacheRef.current.has && isEqual(cacheRef.current.slice, nextSlice)) {
      cacheRef.current.state = state;
      cacheRef.current.selector = selector;
      return cacheRef.current.slice;
    }
    cacheRef.current = { has: true, state, selector, slice: nextSlice };
    return nextSlice;
  }, [store, selector, isEqual]);

  return useSyncExternalStore(store.subscribe, getSnapshot, getSnapshot);
}
