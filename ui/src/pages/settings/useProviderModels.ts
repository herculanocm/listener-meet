import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import type { ProviderItem, ProviderModelsRefreshResult } from "../../api/types";

const autoFetchedKeys = new Set<string>();
const HOUR_MS = 3_600_000;
type Failure = { message: string; retry?: () => void } | null;

function useAutoRefresh(p: ProviderItem, refresh: (auto: boolean) => void, editing: boolean) {
  const { id, api_key, models_source } = p;
  useEffect(() => {
    if (id === "local" || !api_key.trim() || editing) return;
    if (id !== "openai") {
      const sig = `${id}:${api_key.length}:${api_key.slice(-4)}`;
      if (models_source !== "api" && !autoFetchedKeys.has(sig)) {
        let cancelled = false;
        queueMicrotask(() => {
          if (cancelled || autoFetchedKeys.has(sig)) return;
          autoFetchedKeys.add(sig);
          refresh(true);
        });
        return () => { cancelled = true; };
      }
      return;
    }
    const check = () => { if (!document.hidden) refresh(true); };
    check();
    window.addEventListener("focus", check);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.removeEventListener("focus", check);
      document.removeEventListener("visibilitychange", check);
    };
  }, [id, api_key, models_source, refresh, editing]);
}

function useCatalogState(p: ProviderItem, editing: boolean) {
  const [loadingModels, setLoading] = useState(false);
  const [result, setResult] = useState<ProviderModelsRefreshResult | null>(null);
  const active = useRef<AbortController | null>(null);
  const nextCheck = useRef(0);
  useEffect(() => {
    setLoading(false);
    setResult(null);
    nextCheck.current = 0;
    return () => { active.current?.abort(); active.current = null; };
  }, [p.id, p.models_scope, editing]);
  const otherAccount = p.id === "openai" && result && result.models_scope !== p.models_scope;
  const latest = result && (result.models_fetched_at ?? 0) >= (p.models_fetched_at ?? 0);
  const models = editing || otherAccount ? [] : latest ? result.models : p.models;
  return { active, nextCheck, setLoading, setResult, models, loadingModels };
}

export function useProviderModels(p: ProviderItem, draft: string, reload: () => Promise<void>,
                                  status: (message: string) => void, error: (value: Failure) => void) {
  const { id, models_scope: scope } = p;
  const openai = id === "openai";
  const editing = openai && draft.trim() !== p.api_key.trim();
  const { active, nextCheck, setLoading, setResult, models, loadingModels } = useCatalogState(p, editing);
  const refresh = useCallback(async (auto: boolean) => {
    if (active.current || editing || (auto && Date.now() < nextCheck.current)) return;
    const request = new AbortController();
    active.current = request;
    setLoading(true);
    if (!auto) { error(null); status("Buscando modelos na API…"); }
    try {
      const body = openai ? { auto, models_scope: scope } : auto ? {} : { api_key: draft };
      const res = await api.post<ProviderModelsRefreshResult>(`/api/providers/${id}/models`, body, {
        signal: request.signal, timeoutMs: openai ? 45_000 : null,
      });
      if (request.signal.aborted) return;
      if (openai) {
        const freshUntil = (res.models_fetched_at ?? 0) * 1000 + HOUR_MS;
        nextCheck.current = res.ok ? Math.min(freshUntil, Date.now() + HOUR_MS) : Date.now() + 60_000;
        setResult(res);
        status(res.ok && auto ? "" : res.message);
      } else if (res.ok) {
        setResult(res);
        status(res.message);
        await reload();
      } else if (!auto) {
        status("");
        error({ message: res.message, retry: () => void refresh(false) });
      }
    } catch (e) {
      if (request.signal.aborted) return;
      if (openai) nextCheck.current = Date.now() + 60_000;
      if (!auto || openai) {
        status("");
        error({ message: e instanceof Error ? e.message : "Erro ao buscar modelos na API", retry: () => void refresh(false) });
      }
    } finally {
      if (active.current === request) { active.current = null; setLoading(false); }
    }
  }, [id, draft, editing, openai, scope, error, status, reload, active, nextCheck, setLoading, setResult]);

  useAutoRefresh(p, refresh, editing);
  return { loadingModels, models, editing, refreshModels: () => void refresh(false) };
}
