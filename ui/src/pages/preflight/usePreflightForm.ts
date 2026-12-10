import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import type { CalendarEventItem, DeviceSnapshot, MicTestResult, PresetItem, SeriesItem } from "../../api/types";
import { formatActionError } from "../../lib/actionError";
import { type AutoTitleSource, getPreflightDraft, patchPreflightDraft, resetPreflightDraft } from "./preflightDraft";
import { useBriefingPreview, useGlossarySuggest } from "./usePreflightBriefing";
import { usePreflightCalendar } from "./usePreflightCalendar";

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
  calendarActive?: boolean;
  apps?: DeviceSnapshot["apps"];
  onRecordingChange: () => void;
  onApplyPresetDevices: (p: PresetItem) => void;
}

function useTitleDraftState(initialTitle: string, initialAuto: string | null, initialSource: AutoTitleSource | null) {
  const [title, setTitleState] = useState(initialTitle);
  const [titleAutoValue, setTitleAutoValueState] = useState<string | null>(initialAuto);
  const [titleAutoSource, setTitleAutoSourceState] = useState<AutoTitleSource | null>(initialSource);
  const titleRef = useRef(title);
  const titleAutoRef = useRef(titleAutoValue);
  const sourceRef = useRef(titleAutoSource);
  titleRef.current = title;
  titleAutoRef.current = titleAutoValue;
  sourceRef.current = titleAutoSource;

  const setTitle = useCallback((v: string) => {
    titleRef.current = v;
    titleAutoRef.current = null;
    sourceRef.current = null;
    patchPreflightDraft({ title: v, titleAutoValue: null, titleAutoSource: null });
    setTitleState(v);
    setTitleAutoValueState(null);
    setTitleAutoSourceState(null);
  }, []);

  const setAutoTitleDirect = useCallback((suggested: string, source: AutoTitleSource = "window") => {
    const clean = suggested.trim();
    if (!clean) return;
    titleRef.current = clean;
    titleAutoRef.current = clean;
    sourceRef.current = source;
    patchPreflightDraft({ title: clean, titleAutoValue: clean, titleAutoSource: source });
    setTitleState(clean);
    setTitleAutoValueState(clean);
    setTitleAutoSourceState(source);
  }, []);

  const applyWindowTitleChip = useCallback((suggested: string) => {
    setAutoTitleDirect(suggested, "window");
  }, [setAutoTitleDirect]);

  const applyAutoTitle = useCallback((suggested: string, source: AutoTitleSource = "window") => {
    const clean = suggested.trim();
    if (!clean) return;
    const cur = titleRef.current;
    const auto = titleAutoRef.current;
    const curSource = sourceRef.current;
    if (cur.trim() && (auto === null || cur !== auto)) return;
    if (source === "window" && curSource === "calendar" && auto !== null && cur === auto) return;
    if (cur === clean && auto === clean && curSource === source) return;
    setAutoTitleDirect(clean, source);
  }, [setAutoTitleDirect]);

  const clearAutoTitle = useCallback(() => {
    titleRef.current = "";
    titleAutoRef.current = null;
    sourceRef.current = null;
    patchPreflightDraft({ title: "", titleAutoValue: null, titleAutoSource: null });
    setTitleState("");
    setTitleAutoValueState(null);
    setTitleAutoSourceState(null);
  }, []);

  return { title, titleAutoValue, titleAutoSource, setTitle, applyAutoTitle, applyWindowTitleChip, setAutoTitleDirect, clearAutoTitle };
}

function useParticipantsDraftState(initialParticipants: string, initialAuto: string | null) {
  const [participants, setParticipantsState] = useState(initialParticipants);
  const [participantsAuto, setParticipantsAutoState] = useState<string | null>(initialAuto);
  const valRef = useRef(participants);
  const autoRef = useRef(participantsAuto);
  valRef.current = participants;
  autoRef.current = participantsAuto;

  const setParticipants = useCallback((v: string) => {
    valRef.current = v;
    autoRef.current = null;
    patchPreflightDraft({ participants: v, participantsAutoValue: null });
    setParticipantsState(v);
    setParticipantsAutoState(null);
  }, []);

  const setAutoParticipantsDirect = useCallback((suggested: string) => {
    const clean = suggested.trim();
    if (!clean) return;
    valRef.current = clean;
    autoRef.current = clean;
    patchPreflightDraft({ participants: clean, participantsAutoValue: clean });
    setParticipantsState(clean);
    setParticipantsAutoState(clean);
  }, []);

  const applyAutoParticipants = useCallback((suggested: string) => {
    const clean = suggested.trim();
    if (!clean) return;
    const cur = valRef.current;
    const auto = autoRef.current;
    if (cur.trim() && (auto === null || cur !== auto)) return;
    if (cur === clean && auto === clean) return;
    setAutoParticipantsDirect(clean);
  }, [setAutoParticipantsDirect]);

  return { participants, setParticipants, applyAutoParticipants, setAutoParticipantsDirect };
}

function usePreflightDraftFields() {
  const initial = getPreflightDraft();
  const titleState = useTitleDraftState(initial.title, initial.titleAutoValue, initial.titleAutoSource);
  const partState = useParticipantsDraftState(initial.participants, initial.participantsAutoValue);
  const [goal, setGoalState] = useState(initial.goal);
  const [glossary, setGlossaryState] = useState(initial.glossary);
  const [language, setLanguageState] = useState(initial.language);
  const [minutesTemplate, setMinutesTemplateState] = useState(initial.minutesTemplate);
  const [seriesId, setSeriesIdState] = useState<number | null>(initial.seriesId);
  const [inRoom, setInRoomState] = useState(initial.inRoom);
  const [recordScreen, setRecordScreenState] = useState(initial.recordScreen);
  const glossaryRef = useRef(glossary);
  glossaryRef.current = glossary;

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
    ...titleState, ...partState, goal, setGoal, glossary, setGlossary,
    language, setLanguage, minutesTemplate, setMinutesTemplate, seriesId, setSeriesId, inRoom, setInRoom, recordScreen, setRecordScreen,
  };
}

function computeWindowTitleChip(
  apps: DeviceSnapshot["apps"],
  sourceKind: "app" | "system",
  selectedSuggested: string,
  currentTitle: string,
  isAutoTitle: boolean,
): string | null {
  if (isAutoTitle) return null;
  const trimmed = currentTitle.trim();
  if (sourceKind === "app") {
    return selectedSuggested && selectedSuggested !== trimmed ? selectedSuggested : null;
  }
  const unique = Array.from(new Set(apps.map((a) => (a.suggested_title || "").trim()).filter(Boolean)));
  return unique.length === 1 && unique[0] !== trimmed ? unique[0] : null;
}

function useSelectedWindowTitle(
  apps: DeviceSnapshot["apps"],
  sourceKind: "app" | "system",
  sourcePid: number | null,
  sourceExe: string,
  applyAutoTitle: (s: string) => void,
): string {
  const selectedApp = sourceKind === "app"
    ? apps.find((a) => (sourcePid != null && a.pid === sourcePid)
        || (Boolean(sourceExe) && a.exe.toLowerCase() === sourceExe.toLowerCase()))
    : undefined;
  const selectedSuggested = selectedApp?.suggested_title?.trim() || "";
  useEffect(() => {
    if (selectedSuggested) applyAutoTitle(selectedSuggested);
  }, [selectedSuggested, applyAutoTitle]);
  return selectedSuggested;
}

// F6.4 (B2, D-134) / F6.7 (C) / F6.11 / F6.17 (U-233): rascunho em memória; série e janela do Teams pré-preenchem vazios
export function usePreflightForm(opts: PreflightFormOpts & { series?: SeriesItem[] }) {
  const f = usePreflightDraftFields();
  const createdSeriesIdRef = useRef<number | null>(null);
  const seriesList = opts.series ?? [];
  const apps = opts.apps ?? [];
  const selectedSuggested = useSelectedWindowTitle(apps, opts.sourceKind, opts.sourcePid, opts.sourceExe, f.applyAutoTitle);
  const calendar = usePreflightCalendar(opts.calendarActive !== false);
  const applyActiveRef = useRef({ title: f.applyAutoTitle, participants: f.applyAutoParticipants });
  applyActiveRef.current = { title: f.applyAutoTitle, participants: f.applyAutoParticipants };

  useEffect(() => {
    const ev = calendar.activeEvent;
    if (!ev) return;
    if (ev.title) applyActiveRef.current.title(ev.title, "calendar");
    if (ev.participants_text) applyActiveRef.current.participants(ev.participants_text);
  }, [calendar.activeEvent]);

  const applyCalendarEvent = useCallback((ev: CalendarEventItem) => {
    if (ev.title) f.setAutoTitleDirect(ev.title, "calendar");
    if (ev.participants_text) f.setAutoParticipantsDirect(ev.participants_text);
  }, [f.setAutoTitleDirect, f.setAutoParticipantsDirect]);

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

  const isAutoTitle = Boolean(f.titleAutoValue && f.title === f.titleAutoValue);
  const windowTitleChip = computeWindowTitleChip(apps, opts.sourceKind, selectedSuggested, f.title, isAutoTitle);

  return {
    ...f, seriesId: validSeriesId, isAutoTitle, windowTitleChip,
    calendar, applyCalendarEvent, briefing, ...glossaryState, selectSeries, applyPreset, ...actions,
  };
}
