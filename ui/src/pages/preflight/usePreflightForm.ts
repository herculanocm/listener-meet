import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import type { MicTestResult, PresetItem } from "../../api/types";
import type { PreflightDefaults } from "../../shell/useWorkspaceData";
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
      setActionError({ message: e instanceof Error ? e.message : "Falha ao testar microfone e eco", retry: () => void latest.current?.runMicTest() });
    } finally {
      setTesting(false);
    }
  }, [params.micId, params.sourceKind, params.sourcePid]);

  const start = useCallback(async () => {
    setBusy(true);
    setActionError(null);
    try {
      await api.post("/api/recording/start", params.startPayload);
      params.onRecordingChange();
    } catch (e) {
      setActionError({ message: e instanceof Error ? e.message : "Não foi possível iniciar a gravação", retry: () => void latest.current?.start() });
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

// F6.4 (B2, D-134) / F6.3 (D-129): legenda, parcial e sugestões nascem dos valores salvos sem sobrescrever edições locais
export function usePreflightForm(opts: PreflightFormOpts) {
  const [title, setTitle] = useState("");
  const [participants, setParticipants] = useState("");
  const [goal, setGoal] = useState("");
  const [glossary, setGlossary] = useState("");
  const [language, setLanguage] = useState("pt-BR");
  const [inRoom, setInRoom] = useState(false);
  const [liveEnabled, setLiveEnabledState] = useState(opts.savedDefaults?.liveEnabled ?? false);
  const [livePartial, setLivePartialState] = useState(opts.savedDefaults?.livePartial ?? false);
  const [suggestEnabled, setSuggestEnabledState] = useState(opts.savedDefaults?.suggestEnabled ?? true);
  const [recordScreen, setRecordScreen] = useState(false);
  const touchedRef = useRef({ live: false, partial: false, suggest: false });

  const setLiveEnabled = useCallback((v: boolean) => { touchedRef.current.live = true; setLiveEnabledState(v); }, []);
  const setLivePartial = useCallback((v: boolean) => { touchedRef.current.partial = true; setLivePartialState(v); }, []);
  const setSuggestEnabled = useCallback((v: boolean) => { touchedRef.current.suggest = true; setSuggestEnabledState(v); }, []);

  useEffect(() => {
    const saved = opts.savedDefaults;
    if (!saved) return;
    if (!touchedRef.current.live) setLiveEnabledState(saved.liveEnabled);
    if (!touchedRef.current.partial) setLivePartialState(saved.livePartial);
    if (!touchedRef.current.suggest) setSuggestEnabledState(saved.suggestEnabled);
  }, [opts.savedDefaults]);

  const { briefing, setBriefing } = useBriefingPreview(participants);
  const glossaryState = useGlossarySuggest({ title, participants, language, glossary, setGlossary, setBriefing });

  const applyPreset = useCallback((p: PresetItem) => {
    opts.onApplyPresetDevices(p);
    setInRoom(Boolean(p.is_in_room));
    if (p.live_enabled != null) {
      touchedRef.current.live = true;
      setLiveEnabledState(Boolean(p.live_enabled));
    }
  }, [opts.onApplyPresetDevices]);

  const actions = usePreflightActions({
    micId: opts.micId,
    sourceKind: opts.sourceKind,
    sourcePid: opts.sourcePid,
    onRecordingChange: opts.onRecordingChange,
    startPayload: {
      mic_device_id: opts.micId, source_kind: opts.sourceKind, source_pid: opts.sourcePid,
      source_exe: opts.sourceExe, source_label: opts.sourceLabel, title, participants, goal, glossary, language,
      expected_people_ids: glossaryState.expectedPeopleIds, glossary_call_ids: glossaryState.glossaryCallIds,
      is_in_room: inRoom, live_enabled: liveEnabled, live_partial: livePartial,
      suggest_enabled: suggestEnabled, screen_monitor: recordScreen ? opts.monitorKey : null,
    },
  });

  return {
    title, setTitle, participants, setParticipants, goal, setGoal, glossary, setGlossary,
    language, setLanguage, inRoom, setInRoom, liveEnabled, setLiveEnabled,
    livePartial, setLivePartial, suggestEnabled, setSuggestEnabled, recordScreen, setRecordScreen,
    briefing, ...glossaryState, applyPreset, ...actions,
  };
}
