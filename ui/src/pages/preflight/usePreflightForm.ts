import { useCallback, useRef, useState } from "react";
import { api } from "../../api/client";
import type { MicTestResult, PresetItem, SeriesItem } from "../../api/types";
import { formatActionError } from "../../lib/actionError";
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
  onRecordingChange: () => void;
  onApplyPresetDevices: (p: PresetItem) => void;
}

function usePreflightDraftFields() {
  const initial = getPreflightDraft();
  const [title, setTitleState] = useState(initial.title);
  const [participants, setParticipantsState] = useState(initial.participants);
  const [goal, setGoalState] = useState(initial.goal);
  const [glossary, setGlossaryState] = useState(initial.glossary);
  const [language, setLanguageState] = useState(initial.language);
  const [minutesTemplate, setMinutesTemplateState] = useState(initial.minutesTemplate);
  const [seriesId, setSeriesIdState] = useState<number | null>(initial.seriesId);
  const [inRoom, setInRoomState] = useState(initial.inRoom);
  const [recordScreen, setRecordScreenState] = useState(initial.recordScreen);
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
  const setMinutesTemplate = useCallback((v: string) => { patchPreflightDraft({ minutesTemplate: v }); setMinutesTemplateState(v); }, []);
  const setSeriesId = useCallback((v: number | null) => { patchPreflightDraft({ seriesId: v }); setSeriesIdState(v); }, []);
  const setInRoom = useCallback((v: boolean) => { patchPreflightDraft({ inRoom: v }); setInRoomState(v); }, []);
  const setRecordScreen = useCallback((v: boolean) => { patchPreflightDraft({ recordScreen: v }); setRecordScreenState(v); }, []);

  return {
    title, setTitle, participants, setParticipants, goal, setGoal, glossary, setGlossary,
    language, setLanguage, minutesTemplate, setMinutesTemplate, seriesId, setSeriesId, inRoom, setInRoom, recordScreen, setRecordScreen,
  };
}

// F6.4 (B2, D-134) / F6.7 (C) / F6.11: rascunho em memória sobrevive a trocas de seção; série pré-preenche campos vazios
export function usePreflightForm(opts: PreflightFormOpts & { series?: SeriesItem[] }) {
  const f = usePreflightDraftFields();
  const createdSeriesIdRef = useRef<number | null>(null);
  const seriesList = opts.series ?? [];
  const validSeriesId = f.seriesId != null && (seriesList.some((s) => s.id === f.seriesId) || createdSeriesIdRef.current === f.seriesId)
    ? f.seriesId
    : null;
  const { briefing, setBriefing } = useBriefingPreview(f.participants, validSeriesId);
  const glossaryState = useGlossarySuggest({
    title: f.title, participants: f.participants, language: f.language,
    glossary: f.glossary, seriesId: validSeriesId, setGlossary: f.setGlossary, setBriefing,
  });

  const selectSeries = useCallback((nextId: number | null, createdItem?: SeriesItem) => {
    createdSeriesIdRef.current = createdItem ? createdItem.id : null;
    f.setSeriesId(nextId);
    if (nextId == null) return;
    const item = createdItem ?? seriesList.find((s) => s.id === nextId);
    if (!item) return;
    if (!f.participants.trim() && item.default_participants) f.setParticipants(item.default_participants);
    if (!f.glossary.trim() && item.glossary) f.setGlossary(item.glossary);
    if (f.minutesTemplate === "padrao" && item.minutes_template) f.setMinutesTemplate(item.minutes_template);
  }, [f, seriesList]);

  const applyPreset = useCallback((p: PresetItem) => {
    opts.onApplyPresetDevices(p);
    f.setInRoom(Boolean(p.is_in_room));
  }, [opts.onApplyPresetDevices, f.setInRoom]);

  const actions = usePreflightActions({
    micId: opts.micId, sourceKind: opts.sourceKind, sourcePid: opts.sourcePid, onRecordingChange: opts.onRecordingChange,
    startPayload: {
      mic_device_id: opts.micId, source_kind: opts.sourceKind, source_pid: opts.sourcePid,
      source_exe: opts.sourceExe, source_label: opts.sourceLabel, title: f.title, participants: f.participants,
      goal: f.goal, glossary: f.glossary, language: f.language, minutes_template: f.minutesTemplate,
      ...(validSeriesId != null ? { series_id: validSeriesId } : {}),
      expected_people_ids: glossaryState.expectedPeopleIds, glossary_call_ids: glossaryState.glossaryCallIds,
      is_in_room: f.inRoom, screen_monitor: f.recordScreen ? opts.monitorKey : null,
    },
  });

  return { ...f, seriesId: validSeriesId, briefing, ...glossaryState, selectSeries, applyPreset, ...actions };
}
