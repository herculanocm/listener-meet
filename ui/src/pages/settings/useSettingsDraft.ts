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

interface DraftState {
  draft: Record<string, string>;
  dirtyKeys: Set<string>;
}

function mergeDraftState(prev: DraftState, items: SettingsBundle["settings"], opts?: ApplyBundleOptions): DraftState {
  const resetSet = new Set(opts?.resetKeys ?? []);
  const savedSet = new Set(opts?.clearSavedKeys ?? []);
  const nextDraft: Record<string, string> = {};
  const nextDirty = new Set<string>();
  for (const s of items) {
    if (resetSet.has(s.key) || savedSet.has(s.key)) {
      nextDraft[s.key] = s.value;
    } else if (prev.dirtyKeys.has(s.key) && s.key in prev.draft) {
      nextDraft[s.key] = prev.draft[s.key];
      if (prev.draft[s.key] !== s.value) nextDirty.add(s.key);
    } else {
      nextDraft[s.key] = s.value;
    }
  }
  return { draft: nextDraft, dirtyKeys: nextDirty };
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
    if ((draft[s.key] ?? s.value) !== s.value) cats.add(s.category === "data" ? "search" : s.category);
  }
  if (hfToken !== (bundle.hf_token || "")) cats.add("keys");
  const activePrompt = bundle.prompts.find((p) => p.task === selectedPrompt);
  if (activePrompt && promptDraft !== activePrompt.text) cats.add("prompts");
  return cats;
}

function buildChangedPatch(
  draftState: DraftState,
  hfToken: string,
  dirtyHf: boolean,
  serverMap: Record<string, string>,
  serverHf: string,
): { payload: SettingsPatchPayload; changedKeys: string[]; hfChanged: boolean } {
  const changed: Record<string, string> = {};
  for (const k of draftState.dirtyKeys) {
    if (k in draftState.draft && draftState.draft[k] !== serverMap[k]) changed[k] = draftState.draft[k];
  }
  const hfChanged = dirtyHf && hfToken !== serverHf;
  const payload: SettingsPatchPayload = { settings: changed };
  if (hfChanged) payload.hf_token = hfToken;
  return { payload, changedKeys: Object.keys(changed), hfChanged };
}

function applyLearningToState(
  prev: DraftState,
  updates: Record<string, string>,
): DraftState {
  const nextDirty = new Set(prev.dirtyKeys);
  for (const k of Object.keys(updates)) nextDirty.delete(k);
  return { draft: { ...prev.draft, ...updates }, dirtyKeys: nextDirty };
}

function usePromptSelection() {
  const [selectedPrompt, setSelectedPromptState] = useState("");
  const [promptDraft, setPromptDraft] = useState("");
  const selectedRef = useRef("");
  const setSelectedPrompt = useCallback((task: string) => {
    selectedRef.current = task;
    setSelectedPromptState(task);
  }, []);
  const ensureInitial = useCallback((prompts: SettingsBundle["prompts"]) => {
    if (selectedRef.current || prompts.length === 0) return;
    selectedRef.current = prompts[0].task;
    setSelectedPromptState(prompts[0].task);
    setPromptDraft(prompts[0].text);
  }, []);
  return { selectedPrompt, setSelectedPrompt, promptDraft, setPromptDraft, ensureInitial };
}

function useSettingsRemoteLoader(applyBundle: (b: SettingsBundle, opts?: ApplyBundleOptions) => void) {
  const [about, setAbout] = useState<AboutInfo | null>(null);
  const [loadError, setLoadError] = useState("");
  const load = useCallback(async () => {
    setLoadError("");
    try {
      const [b, ab] = await Promise.all([api.get<SettingsBundle>("/api/settings"), api.get<AboutInfo>("/api/about")]);
      setAbout(ab); applyBundle(b);
    } catch (e) { setLoadError(formatActionError("carregar as configurações", e)); }
  }, [applyBundle]);
  useEffect(() => { void load(); }, [load]);
  return { about, loadError, load };
}

// Estado puro de rascunho das Configurações: preserva alterados em recargas, calcula diffs e U-221 (F6.7, CP8)
export function useSettingsDraft() {
  const [bundle, setBundle] = useState<SettingsBundle | null>(null);
  const [draftState, setDraftState] = useState<DraftState>({ draft: {}, dirtyKeys: new Set() });
  const [hfToken, setHfTokenState] = useState("");
  const dirtyHfRef = useRef(false);
  const serverMapRef = useRef<Record<string, string>>({});
  const serverHfRef = useRef("");
  const promptSt = usePromptSelection();

  const applyBundle = useCallback((b: SettingsBundle, opts?: ApplyBundleOptions) => {
    const nextServer: Record<string, string> = {};
    for (const s of b.settings) nextServer[s.key] = s.value;
    serverMapRef.current = nextServer; serverHfRef.current = b.hf_token || "";
    setBundle(b);
    setDraftState((prev) => mergeDraftState(prev, b.settings, opts));
    if (opts?.clearSavedHf || !dirtyHfRef.current) { dirtyHfRef.current = false; setHfTokenState(b.hf_token || ""); }
    promptSt.ensureInitial(b.prompts);
  }, [promptSt.ensureInitial]);

  const setDraftField = useCallback((key: string, value: string) => {
    setDraftState((prev) => {
      const nextDirty = new Set(prev.dirtyKeys);
      if (value === serverMapRef.current[key]) nextDirty.delete(key); else nextDirty.add(key);
      return { draft: { ...prev.draft, [key]: value }, dirtyKeys: nextDirty };
    });
  }, []);
  const setHfToken = useCallback((value: string) => { dirtyHfRef.current = value !== serverHfRef.current; setHfTokenState(value); }, []);
  const syncLearning = useCallback((next: LearningState) => {
    const updates: Record<string, string> = { "pipeline.glossary": next.glossary, "minutes.learn": next.minutes.learn ? "True" : "False", "suggest.learn": next.suggest.learn ? "True" : "False" };
    for (const [k, v] of Object.entries(updates)) serverMapRef.current[k] = v;
    setBundle((prev) => (prev ? { ...prev, learning: next, settings: prev.settings.map((s) => (s.key in updates ? { ...s, value: updates[s.key] } : s)) } : prev));
    setDraftState((prev) => applyLearningToState(prev, updates));
  }, []);
  const { about, loadError, load } = useSettingsRemoteLoader(applyBundle);
  const buildPatchPayload = useCallback(() => buildChangedPatch(draftState, hfToken, dirtyHfRef.current, serverMapRef.current, serverHfRef.current), [draftState, hfToken]);
  const dirtyCategories = useMemo(() => computeDirtyCategories(bundle, draftState.draft, hfToken, promptSt.selectedPrompt, promptSt.promptDraft), [bundle, draftState.draft, hfToken, promptSt.promptDraft, promptSt.selectedPrompt]);
  return {
    bundle, about, draft: draftState.draft, hfToken, loadError, dirtyCategories, selectedPrompt: promptSt.selectedPrompt, promptDraft: promptSt.promptDraft,
    setSelectedPrompt: promptSt.setSelectedPrompt, setPromptDraft: promptSt.setPromptDraft, setDraftField, setHfToken, syncLearning, buildPatchPayload, load, applyBundle,
  };
}
