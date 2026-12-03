import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import type { MicTestResult, PresetItem } from "../../api/types";
import { formatActionError } from "../../lib/actionError";
import type { PreflightDefaults } from "../../shell/useWorkspaceData";
import { getPreflightDraft, patchPreflightDraft, resetPreflightDraft } from "./preflightDraft";
import { useBriefingPreview, useGlossarySuggest } from "./usePreflightBriefing";

export interface PreflightActionError {
  message: string;
  retry: () => void;
}

function usePreflightActions(params: {
  micId: string;
  sourceKind: "app" | "system";
  sourcePid: number | null;
  startPayload: Record<string, unknown>;
  onRecordingChange: () => void;
}) {
  const [micTest, setMicTest] = useState<MicTestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<PreflightActionError | null>(null);
  // "Tentar de novo" chama a versão atual da ação, com os campos de agora, não os do momento do erro (F6.3, 0.22.1)
  const latest = useRef<{ runMicTest: () => Promise<void>; start: () => Promise<void> } | null>(null);

  const runMicTest = useCallback(async () => {
    setTesting(true);
    setActionError(null);
    try {
      const res = await api.post<MicTestResult>("/api/recording/test-mic", {
        mic_device_id: params.micId, seconds: 3.0,
        source_kind: params.sourceKind, source_pid: params.sourcePid, check_echo: true,
      });
      setMicTest(res);
    } catch (e) {
      setActionError({ message: formatActionError("testar o microfone", e), retry: () => void latest.current?.runMicTest() });
    } finally {
      setTesting(false);
    }
  }, [params.micId, params.sourceKind, params.sourcePid]);

  const start = useCallback(async () => {
    setBusy(true);
    setActionError(null);
    try {
      await api.post("/api/recording/start", params.startPayload);
      resetPreflightDraft();
      params.onRecordingChange();
    } catch (e) {
      setActionError({ message: formatActionError("iniciar a gravação", e), retry: () => void latest.current?.start() });
    } finally {
      setBusy(false);
    }
  }, [params.onRecordingChange, params.startPayload]);

  latest.current = { runMicTest, start };
  return { micTest, testing, busy, actionError, runMicTest, start };
}

interface PreflightFormOpts {
  micId: string;
  sourceKind: "app" | "system";
  sourcePid: number | null;
  sourceExe: string;
  sourceLabel: string;
  monitorKey: string;
  savedDefaults?: PreflightDefaults;
  onRecordingChange: () => void;
  onApplyPresetDevices: (p: PresetItem) => void;
}

function usePreflightDraftFields(savedDefaults?: PreflightDefaults) {
  const initial = getPreflightDraft();
  const [title, setTitleState] = useState(initial.title);
  const [participants, setParticipantsState] = useState(initial.participants);
  const [goal, setGoalState] = useState(initial.goal);
  const [glossary, setGlossaryState] = useState(initial.glossary);
  const [language, setLanguageState] = useState(initial.language);
  const [inRoom, setInRoomState] = useState(initial.inRoom);
  const [liveEnabled, setLiveEnabledState] = useState(initial.liveEnabled ?? savedDefaults?.liveEnabled ?? false);
  const [livePartial, setLivePartialState] = useState(initial.livePartial ?? savedDefaults?.livePartial ?? false);
  const [suggestEnabled, setSuggestEnabledState] = useState(initial.suggestEnabled ?? savedDefaults?.suggestEnabled ?? true);
  const [recordScreen, setRecordScreenState] = useState(initial.recordScreen);
  const touchedRef = useRef({ live: initial.touchedLive, partial: initial.touchedPartial, suggest: initial.touchedSuggest });
  const glossaryRef = useRef(glossary);
  glossaryRef.current = glossary;

  const setTitle = useCallback((v: string) => { patchPreflightDraft({ title: v }); setTitleState(v); }, []);
  const setParticipants = useCallback((v: string) => { patchPreflightDraft({ participants: v }); setParticipantsState(v); }, []);
  const setGoal = useCallback((v: string) => { patchPreflightDraft({ goal: v }); setGoalState(v); }, []);
  const setGlossary = useCallback((v: string | ((prev: string) => string)) => {
    const next = typeof v === "function" ? v(glossaryRef.current) : v;
    glossaryRef.current = next;
    patchPreflightDraft({ glossary: next });
    setGlossaryState(next);
  }, []);
  const setLanguage = useCallback((v: string) => { patchPreflightDraft({ language: v }); setLanguageState(v); }, []);
  const setInRoom = useCallback((v: boolean) => { patchPreflightDraft({ inRoom: v }); setInRoomState(v); }, []);
  const setRecordScreen = useCallback((v: boolean) => { patchPreflightDraft({ recordScreen: v }); setRecordScreenState(v); }, []);
  const setLiveEnabled = useCallback((v: boolean) => { touchedRef.current.live = true; patchPreflightDraft({ liveEnabled: v, touchedLive: true }); setLiveEnabledState(v); }, []);
  const setLivePartial = useCallback((v: boolean) => { touchedRef.current.partial = true; patchPreflightDraft({ livePartial: v, touchedPartial: true }); setLivePartialState(v); }, []);
  const setSuggestEnabled = useCallback((v: boolean) => { touchedRef.current.suggest = true; patchPreflightDraft({ suggestEnabled: v, touchedSuggest: true }); setSuggestEnabledState(v); }, []);

  useEffect(() => {
    if (!savedDefaults) return;
    if (!touchedRef.current.live) setLiveEnabledState(savedDefaults.liveEnabled);
    if (!touchedRef.current.partial) setLivePartialState(savedDefaults.livePartial);
    if (!touchedRef.current.suggest) setSuggestEnabledState(savedDefaults.suggestEnabled);
  }, [savedDefaults]);

  return {
    title, setTitle, participants, setParticipants, goal, setGoal, glossary, setGlossary,
    language, setLanguage, inRoom, setInRoom, liveEnabled, setLiveEnabled,
    livePartial, setLivePartial, suggestEnabled, setSuggestEnabled, recordScreen, setRecordScreen,
  };
}

// F6.4 (B2, D-134) / F6.7 (C): rascunho em memória sobrevive a trocas de seção sem sobrescrever edições locais
export function usePreflightForm(opts: PreflightFormOpts) {
  const f = usePreflightDraftFields(opts.savedDefaults);
  const { briefing, setBriefing } = useBriefingPreview(f.participants);
  const glossaryState = useGlossarySuggest({
    title: f.title, participants: f.participants, language: f.language,
    glossary: f.glossary, setGlossary: f.setGlossary, setBriefing,
  });

  const applyPreset = useCallback((p: PresetItem) => {
    opts.onApplyPresetDevices(p);
    f.setInRoom(Boolean(p.is_in_room));
    if (p.live_enabled != null) f.setLiveEnabled(Boolean(p.live_enabled));
  }, [opts.onApplyPresetDevices, f.setInRoom, f.setLiveEnabled]);

  const actions = usePreflightActions({
    micId: opts.micId, sourceKind: opts.sourceKind, sourcePid: opts.sourcePid, onRecordingChange: opts.onRecordingChange,
    startPayload: {
      mic_device_id: opts.micId, source_kind: opts.sourceKind, source_pid: opts.sourcePid,
      source_exe: opts.sourceExe, source_label: opts.sourceLabel, title: f.title, participants: f.participants,
      goal: f.goal, glossary: f.glossary, language: f.language,
      expected_people_ids: glossaryState.expectedPeopleIds, glossary_call_ids: glossaryState.glossaryCallIds,
      is_in_room: f.inRoom, live_enabled: f.liveEnabled, live_partial: f.livePartial,
      suggest_enabled: f.suggestEnabled, screen_monitor: f.recordScreen ? opts.monitorKey : null,
    },
  });

  return { ...f, briefing, ...glossaryState, applyPreset, ...actions };
}
