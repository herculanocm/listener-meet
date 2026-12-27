import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import type { CalendarEventItem, DeviceSnapshot, MicTestResult, PresetItem, SeriesItem } from "../../api/types";
import { formatActionError } from "../../lib/actionError";
import { type AutoTitleSource, getPreflightDraft, patchPreflightDraft, resetPreflightDraft } from "./preflightDraft";
import { useBriefingPreview, useGlossarySuggest } from "./usePreflightBriefing";
import { matchingEvent, nextBoundary, sameEvent, scheduledTitle, teamsSource } from "./teamsSchedule";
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

function sourceKey() {
  const { sourceKind, sourcePid, sourceExe } = getPreflightDraft();
  return JSON.stringify([sourceKind, sourcePid, sourceExe]);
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
    patchPreflightDraft({ title: v, clearedFor: v.trim() ? null : sourceKey(), titleAutoValue: null, titleAutoSource: null });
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
    patchPreflightDraft({ title: clean, clearedFor: null, titleAutoValue: clean, titleAutoSource: source });
    setTitleState(clean);
    setTitleAutoValueState(clean);
    setTitleAutoSourceState(source);
  }, []);

  const applyAutoTitle = useCallback((suggested: string, source: AutoTitleSource = "window") => {
    const clean = suggested.trim();
    if (!clean) return;
    const cur = titleRef.current;
    const auto = titleAutoRef.current;
    const curSource = sourceRef.current;
    if (getPreflightDraft().clearedFor === sourceKey()) return;
    if (cur.trim() && (auto === null || cur !== auto)) return;
    if (cur === clean && auto === clean && curSource === source) return;
    setAutoTitleDirect(clean, source);
  }, [setAutoTitleDirect]);

  const clearAutoTitle = useCallback((manual = true) => {
    titleRef.current = "";
    titleAutoRef.current = null;
    sourceRef.current = null;
    patchPreflightDraft({ title: "", clearedFor: manual ? sourceKey() : null, titleAutoValue: null, titleAutoSource: null });
    setTitleState("");
    setTitleAutoValueState(null);
    setTitleAutoSourceState(null);
  }, []);

  return { title, titleAutoValue, titleAutoSource, setTitle, applyAutoTitle, setAutoTitleDirect, clearAutoTitle };
}

function useParticipantsDraftState() {
  const initial = getPreflightDraft();
  const [participants, setParticipantsState] = useState(initial.participants);
  const [participantsAutoIds, setIds] = useState(initial.participantsAutoIds);
  const update = useCallback((text: string, ids: number[] | null, edited = false) => {
    patchPreflightDraft({ participants: text, participantsAutoIds: ids, participantsEdited: edited });
    setParticipantsState(text);
    setIds(ids);
  }, []);

  const setParticipants = useCallback((text: string) => update(text, null, true), [update]);
  const applyAutoParticipants = useCallback((event: CalendarEventItem | null, force = false) => {
    const draft = getPreflightDraft();
    if (!force && draft.participantsEdited) return;
    update(event?.participants_text.trim() ?? "", event?.expected_people_ids ?? null);
  }, [update]);

  return { participants, participantsAutoIds, setParticipants, applyAutoParticipants };
}

function usePreflightDraftFields() {
  const initial = getPreflightDraft();
  const titleState = useTitleDraftState(initial.title, initial.titleAutoValue, initial.titleAutoSource);
  const partState = useParticipantsDraftState();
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

function useCalendarClock(events: CalendarEventItem[]) {
  const [, update] = useState(0);
  const now = Date.now();
  const next = nextBoundary(events, now);
  useEffect(() => {
    if (!Number.isFinite(next)) return;
    const timer = window.setTimeout(() => update((v) => v + 1), Math.min(2_147_483_647, Math.max(0, next - Date.now())));
    return () => window.clearTimeout(timer);
  }, [next]);
  return now;
}

function useMeetingSuggestion(opts: PreflightFormOpts, f: ReturnType<typeof usePreflightDraftFields>) {
  const calendar = usePreflightCalendar(opts.calendarActive !== false);
  const now = useCalendarClock(calendar.events);
  const source = teamsSource(opts.apps ?? [], opts.sourceKind, opts.sourcePid, opts.sourceExe);
  const [choice, setChoice] = useState<CalendarEventItem | string | null>(null);
  const chip = typeof choice === "string" ? choice : "";
  const subject = source.subject || chip;
  const teams = source.teams || Boolean(chip);
  const selected = calendar.events.find((event) => sameEvent(typeof choice === "string" ? null : choice, event));
  useEffect(() => {
    if (opts.calendarActive === false || (chip && opts.sourceKind === "app")
      || (choice && !chip && !selected && !calendar.loading)) setChoice(null);
  }, [opts.calendarActive, opts.sourceKind, chip, choice, selected, calendar.loading]);
  const event = selected ?? (teams ? matchingEvent(subject, calendar.events, calendar.activeEvent, now) : calendar.activeEvent);
  const suggestion = event && teams ? scheduledTitle(event) : event?.title || subject;
  const { applyAutoTitle, clearAutoTitle, applyAutoParticipants, setAutoTitleDirect } = f;

  useEffect(() => {
    if (opts.calendarActive === false) return;
    if (suggestion) applyAutoTitle(suggestion, event ? "calendar" : "window");
    else if (getPreflightDraft().titleAutoValue !== null) clearAutoTitle(false);
    applyAutoParticipants(event);
  }, [opts.calendarActive, opts.sourceKind, opts.sourcePid, opts.sourceExe, suggestion, event, applyAutoTitle, clearAutoTitle, applyAutoParticipants]);

  const applyCalendarEvent = useCallback((ev: CalendarEventItem) => {
    setChoice(ev);
    setAutoTitleDirect(teams ? scheduledTitle(ev) : ev.title, "calendar");
    applyAutoParticipants(ev, true);
  }, [teams, setAutoTitleDirect, applyAutoParticipants]);

  const applyWindowTitleChip = useCallback((text: string) => {
    setChoice(opts.sourceKind === "system" ? text : null);
    const match = matchingEvent(text, calendar.events, calendar.activeEvent);
    setAutoTitleDirect(match ? scheduledTitle(match) : text, match ? "calendar" : "window");
    applyAutoParticipants(match);
  }, [opts.sourceKind, calendar.events, calendar.activeEvent, setAutoTitleDirect, applyAutoParticipants]);

  const isAutoTitle = Boolean(f.titleAutoValue && f.title === f.titleAutoValue);
  const windowTitleChip = computeWindowTitleChip(opts.apps ?? [], opts.sourceKind, subject, f.title, isAutoTitle);
  return { calendar, applyCalendarEvent, applyWindowTitleChip, isAutoTitle, windowTitleChip };
}

// F6.4 (B2, D-134) / F6.7 (C) / F6.11 / F6.17 (U-233): rascunho em memória; série e janela do Teams pré-preenchem vazios
export function usePreflightForm(opts: PreflightFormOpts & { series?: SeriesItem[] }) {
  const f = usePreflightDraftFields();
  const createdSeriesIdRef = useRef<number | null>(null);
  const seriesList = opts.series ?? [];
  const meeting = useMeetingSuggestion(opts, f);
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
      expected_people_ids: f.participantsAutoIds ?? glossaryState.expectedPeopleIds, glossary_call_ids: glossaryState.glossaryCallIds,
      is_in_room: f.inRoom, screen_monitor: f.recordScreen ? opts.monitorKey : null,
    },
  });

  return {
    ...f, ...meeting, seriesId: validSeriesId, briefing, ...glossaryState, selectSeries, applyPreset, ...actions,
  };
}
