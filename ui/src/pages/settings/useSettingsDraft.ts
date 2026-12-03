import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client";
import type { AboutInfo, LearningState, SettingsBundle } from "../../api/types";
import { formatActionError } from "../../lib/actionError";

export interface ApplyBundleOptions {
  resetKeys?: string[];
  clearSavedKeys?: string[];
  clearSavedHf?: boolean;
}

export interface SettingsPatchPayload {
  settings: Record<string, string>;
  hf_token?: string;
}

function mergeDraftWithServer(
  prev: Record<string, string>,
  items: SettingsBundle["settings"],
  dirtyKeys: Set<string>,
  opts?: ApplyBundleOptions,
): Record<string, string> {
  const resetSet = new Set(opts?.resetKeys ?? []);
  const savedSet = new Set(opts?.clearSavedKeys ?? []);
  const next: Record<string, string> = {};
  for (const s of items) {
    if (resetSet.has(s.key) || savedSet.has(s.key)) {
      dirtyKeys.delete(s.key);
      next[s.key] = s.value;
    } else if (dirtyKeys.has(s.key) && s.key in prev) {
      next[s.key] = prev[s.key];
      if (prev[s.key] === s.value) dirtyKeys.delete(s.key);
    } else {
      next[s.key] = s.value;
    }
  }
  return next;
}

function computeDirtyCategories(
  bundle: SettingsBundle | null,
  draft: Record<string, string>,
  hfToken: string,
  selectedPrompt: string,
  promptDraft: string,
): Set<string> {
  const cats = new Set<string>();
  if (!bundle) return cats;
  for (const s of bundle.settings) {
    if ((draft[s.key] ?? s.value) !== s.value) {
      cats.add(s.category === "data" ? "search" : s.category);
    }
  }
  if (hfToken !== (bundle.hf_token || "")) cats.add("keys");
  const activePrompt = bundle.prompts.find((p) => p.task === selectedPrompt);
  if (activePrompt && promptDraft !== activePrompt.text) cats.add("prompts");
  return cats;
}

function buildChangedPatch(
  draft: Record<string, string>,
  hfToken: string,
  dirtyKeys: Set<string>,
  dirtyHf: boolean,
  serverMap: Record<string, string>,
  serverHf: string,
): { payload: SettingsPatchPayload; changedKeys: string[]; hfChanged: boolean } {
  const changed: Record<string, string> = {};
  for (const k of dirtyKeys) {
    if (k in draft && draft[k] !== serverMap[k]) changed[k] = draft[k];
  }
  const hfChanged = dirtyHf && hfToken !== serverHf;
  const payload: SettingsPatchPayload = { settings: changed };
  if (hfChanged) payload.hf_token = hfToken;
  return { payload, changedKeys: Object.keys(changed), hfChanged };
}

// Estado de rascunho das Configurações: preserva campos alterados em recargas e calcula diffs e U-221 (F6.7, CP8)
export function useSettingsDraft() {
  const [bundle, setBundle] = useState<SettingsBundle | null>(null);
  const [about, setAbout] = useState<AboutInfo | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [hfToken, setHfTokenState] = useState("");
  const [selectedPrompt, setSelectedPrompt] = useState("");
  const [promptDraft, setPromptDraft] = useState("");
  const [loadError, setLoadError] = useState("");
  const dirtyKeysRef = useRef<Set<string>>(new Set());
  const dirtyHfRef = useRef(false);
  const serverMapRef = useRef<Record<string, string>>({});
  const serverHfRef = useRef("");

  const applyBundle = useCallback((b: SettingsBundle, opts?: ApplyBundleOptions) => {
    const nextServer: Record<string, string> = {};
    for (const s of b.settings) nextServer[s.key] = s.value;
    serverMapRef.current = nextServer;
    serverHfRef.current = b.hf_token || "";
    setBundle(b);
    setDraft((prev) => mergeDraftWithServer(prev, b.settings, dirtyKeysRef.current, opts));
    if (opts?.clearSavedHf || !dirtyHfRef.current) {
      dirtyHfRef.current = false;
      setHfTokenState(b.hf_token || "");
    }
    setSelectedPrompt((prev) => {
      if (prev || b.prompts.length === 0) return prev;
      setPromptDraft(b.prompts[0].text);
      return b.prompts[0].task;
    });
  }, []);

  const setDraftField = useCallback((key: string, value: string) => {
    if (value === serverMapRef.current[key]) dirtyKeysRef.current.delete(key);
    else dirtyKeysRef.current.add(key);
    setDraft((prev) => ({ ...prev, [key]: value }));
  }, []);

  const setHfToken = useCallback((value: string) => {
    dirtyHfRef.current = value !== serverHfRef.current;
    setHfTokenState(value);
  }, []);

  const syncLearning = useCallback((next: LearningState) => {
    setBundle((prev) => (prev ? { ...prev, learning: next } : prev));
    const updates: Record<string, string> = {
      "pipeline.glossary": next.glossary,
      "minutes.learn": next.minutes.learn ? "True" : "False",
      "suggest.learn": next.suggest.learn ? "True" : "False",
    };
    for (const [k, v] of Object.entries(updates)) { serverMapRef.current[k] = v; dirtyKeysRef.current.delete(k); }
    setDraft((prev) => ({ ...prev, ...updates }));
  }, []);

  const buildPatchPayload = useCallback(
    () => buildChangedPatch(draft, hfToken, dirtyKeysRef.current, dirtyHfRef.current, serverMapRef.current, serverHfRef.current),
    [draft, hfToken],
  );
  const dirtyCategories = useMemo(
    () => computeDirtyCategories(bundle, draft, hfToken, selectedPrompt, promptDraft),
    [bundle, draft, hfToken, promptDraft, selectedPrompt],
  );
  const load = useCallback(async () => {
    setLoadError("");
    try {
      const [b, ab] = await Promise.all([api.get<SettingsBundle>("/api/settings"), api.get<AboutInfo>("/api/about")]);
      setAbout(ab); applyBundle(b);
    } catch (e) { setLoadError(formatActionError("carregar as configurações", e)); }
  }, [applyBundle]);

  useEffect(() => { void load(); }, [load]);

  return {
    bundle, about, draft, hfToken, selectedPrompt, promptDraft, loadError, dirtyCategories,
    setDraftField, setHfToken, setSelectedPrompt, setPromptDraft, syncLearning,
    buildPatchPayload, load, applyBundle,
  };
}
