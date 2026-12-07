import { useCallback, useEffect, useRef, useState } from "react";

interface CacheEntry<T> {
  data: T;
  stale: boolean;
}

const resourceCache = new Map<string, CacheEntry<unknown>>();
const invalidationListeners = new Set<(prefix: string) => void>();

// Marca chaves cacheadas como velhas e notifica hooks montados para recarregar (F6.3, contrato 3)
export function invalidate(prefix: string): void {
  for (const [k, entry] of resourceCache.entries()) {
    if (k.startsWith(prefix)) entry.stale = true;
  }
  for (const listener of [...invalidationListeners]) {
    listener(prefix);
  }
}

export function clearResourceCache(): void {
  resourceCache.clear();
}

export function evictResourceCache(prefix: string): void {
  for (const k of [...resourceCache.keys()]) {
    if (k.startsWith(prefix)) resourceCache.delete(k);
  }
}

export interface ResourceState<T> {
  data: T | undefined;
  error: Error | null;
  loading: boolean;
  reload: () => void;
}

function initialResourceState<T>(key: string | null): { data: T | undefined; error: Error | null; loading: boolean } {
  if (key && resourceCache.has(key)) {
    return { data: resourceCache.get(key)!.data as T, error: null, loading: true };
  }
  return { data: undefined, error: null, loading: key !== null };
}

function useInvalidationSync(keyRef: React.RefObject<string | null>, runFetch: (k: string) => void): void {
  useEffect(() => {
    const onInvalidate = (prefix: string) => {
      const k = keyRef.current;
      if (k && k.startsWith(prefix) && !document.hidden) runFetch(k);
    };
    const onVisibility = () => {
      const k = keyRef.current;
      if (!document.hidden && k && resourceCache.get(k)?.stale) runFetch(k);
    };
    invalidationListeners.add(onInvalidate);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      invalidationListeners.delete(onInvalidate);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [keyRef, runFetch]);
}

function executeFetch<T>(
  targetKey: string,
  fetcher: (signal: AbortSignal) => Promise<T>,
  abortRef: React.MutableRefObject<AbortController | null>,
  seqRef: React.MutableRefObject<number>,
  keyRef: React.RefObject<string | null>,
  setState: React.Dispatch<React.SetStateAction<{ data: T | undefined; error: Error | null; loading: boolean }>>,
): void {
  abortRef.current?.abort();
  const ac = new AbortController();
  abortRef.current = ac;
  const seq = ++seqRef.current;
  const cached = resourceCache.get(targetKey) as CacheEntry<T> | undefined;
  setState((prev) => ({
    data: cached ? cached.data : (keyRef.current === targetKey ? prev.data : undefined),
    error: null,
    loading: true,
  }));
  fetcher(ac.signal).then(
    (result) => {
      if (ac.signal.aborted || seq !== seqRef.current || keyRef.current !== targetKey) return;
      resourceCache.set(targetKey, { data: result, stale: false });
      setState({ data: result, error: null, loading: false });
    },
    (err: unknown) => {
      if (ac.signal.aborted || seq !== seqRef.current || keyRef.current !== targetKey) return;
      if (err instanceof DOMException && err.name === "AbortError") return;
      setState((prev) => ({ data: prev.data, error: err instanceof Error ? err : new Error(String(err)), loading: false }));
    },
  );
}

export function useResource<T>(
  key: string | null,
  fetcher: (signal: AbortSignal) => Promise<T>,
): ResourceState<T> {
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const keyRef = useRef(key);
  const abortRef = useRef<AbortController | null>(null);
  const reqSeqRef = useRef(0);
  const [state, setState] = useState(() => initialResourceState<T>(key));

  const runFetch = useCallback((targetKey: string) => {
    executeFetch(targetKey, fetcherRef.current, abortRef, reqSeqRef, keyRef, setState);
  }, []);

  const reload = useCallback(() => {
    if (keyRef.current) runFetch(keyRef.current);
  }, [runFetch]);

  useEffect(() => {
    const changed = keyRef.current !== key;
    keyRef.current = key;
    if (!key) {
      abortRef.current?.abort();
      setState((prev) => ({ data: changed ? undefined : prev.data, error: null, loading: false }));
      return;
    }
    if (changed && !resourceCache.has(key)) {
      setState({ data: undefined, error: null, loading: true });
    }
    runFetch(key);
    return () => { abortRef.current?.abort(); };
  }, [key, runFetch]);

  useInvalidationSync(keyRef, runFetch);
  return { data: state.data, error: state.error, loading: state.loading, reload };
}
