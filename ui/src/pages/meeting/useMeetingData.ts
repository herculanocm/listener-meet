import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, subscribeEvents } from "../../api/client";
import type {
  AppStatus,
  ChatMessageRow,
  MeetingDetail,
  ReviewVoiceItem,
  TimelineData,
  TranscriptRow,
} from "../../api/types";
import { pushErrorToast } from "../../lib/actionError";
import { speakerColorsByOrder } from "../../lib/format";
import { speakerFilterKey } from "../../lib/speakerNames";
import { evictResourceCache, invalidate, useResource } from "../../lib/useResource";

const EMPTY_TRANSCRIPT: TranscriptRow[] = [];

const DEFAULT_SPLIT = 0.58;
const MIN_SPLIT = 0.35;
const MAX_SPLIT = 0.75;
const SPLIT_SAVE_DELAY_MS = 300;
const SSE_COOLDOWN_MS = 500;

export function clampSplitRatio(value: number | undefined): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return DEFAULT_SPLIT;
  return Math.min(MAX_SPLIT, Math.max(MIN_SPLIT, Number(value.toFixed(3))));
}

function useSplitPreference() {
  const statusRes = useResource<AppStatus>("app:status:split", (signal) => api.get("/api/status", { signal }));
  const [splitRatio, setSplitRatio] = useState(DEFAULT_SPLIT);
  const userTouchedRef = useRef(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    if (!userTouchedRef.current && statusRes.data?.meeting_split != null) {
      setSplitRatio(clampSplitRatio(statusRes.data.meeting_split));
    }
  }, [statusRes.data?.meeting_split]);

  useEffect(() => () => {
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
  }, []);

  const onSplitChange = useCallback((next: number) => {
    userTouchedRef.current = true;
    const clamped = clampSplitRatio(next);
    setSplitRatio(clamped);
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      api.patch("/api/settings", { settings: { "ui.meeting_split": String(clamped) } }).catch((err) => {
        pushErrorToast("salvar a divisão do painel", err, () => onSplitChange(clamped));
      });
    }, SPLIT_SAVE_DELAY_MS);
  }, []);

  const applyRemoteSplit = useCallback((raw: unknown) => {
    if (timerRef.current !== null) return;
    const num = Number(raw);
    if (Number.isFinite(num)) setSplitRatio(clampSplitRatio(num));
  }, []);

  return { splitRatio, onSplitChange, applyRemoteSplit };
}

function createSseCoalescer(
  isAlive: () => boolean,
  reloadAll: () => void,
  reloadSpeakers: () => void,
) {
  let timer: number | null = null;
  let microQueued = false;
  let pending: "none" | "speakers" | "all" = "none";
  let lastRunAt = 0;

  const flush = () => {
    const runKind = pending;
    pending = "none";
    if (!isAlive() || runKind === "none") return;
    lastRunAt = Date.now();
    if (runKind === "all") reloadAll();
    else reloadSpeakers();
  };

  // Dispara imediato na borda de subida (sem throttle de aba oculta) e coalesce rajadas em 500 ms (F6.7, critério 3)
  const schedule = (kind: "speakers" | "all") => {
    if (kind === "all" || pending === "none") pending = kind;
    if (timer !== null || microQueued) return;
    const elapsed = Date.now() - lastRunAt;
    if (elapsed >= SSE_COOLDOWN_MS) {
      microQueued = true;
      queueMicrotask(() => { microQueued = false; flush(); });
      return;
    }
    timer = window.setTimeout(() => { timer = null; flush(); }, SSE_COOLDOWN_MS - elapsed);
  };

  return { schedule, dispose: () => { if (timer !== null) window.clearTimeout(timer); } };
}

interface SseSyncState {
  suppressMeetingUntil: number;
  suppressPeopleUntil: number;
  lastSseAt: number;
}

function handleMeetingsChangedEvent(
  meetingId: number,
  data: Record<string, unknown>,
  onDeleted: () => void,
  coal: ReturnType<typeof createSseCoalescer>,
  syncRef: React.RefObject<SseSyncState>,
): void {
  if (data.deleted_id != null) {
    if (Number(data.deleted_id) === meetingId) onDeleted();
    return;
  }
  if (Array.isArray(data.deleted_ids)) {
    if (data.deleted_ids.some((id) => Number(id) === meetingId)) onDeleted();
    return;
  }
  if (Array.isArray(data.meeting_ids)) {
    if (data.meeting_ids.some((id) => Number(id) === meetingId)) coal.schedule("all");
    return;
  }
  if (data.meeting_id == null || Number(data.meeting_id) === meetingId) {
    if (Number(data.meeting_id) === meetingId && Date.now() <= syncRef.current.suppressMeetingUntil) {
      syncRef.current.suppressMeetingUntil = 0;
      return;
    }
    coal.schedule("all");
  }
}

function useMeetingSseSync(
  meetingId: number,
  reloadAll: () => void,
  reloadSpeakers: () => void,
  onDeleted: () => void,
  applyRemoteSplit: (raw: unknown) => void,
  syncRef: React.RefObject<SseSyncState>,
): void {
  useEffect(() => {
    let alive = true;
    let unsub: (() => void) | null = null;
    const runSseAll = () => { syncRef.current.lastSseAt = Date.now(); reloadAll(); };
    const coal = createSseCoalescer(() => alive, runSseAll, reloadSpeakers);

    subscribeEvents((name, data) => {
      if (!alive) return;
      if (name === "meetings.changed") handleMeetingsChangedEvent(meetingId, data, onDeleted, coal, syncRef);
      else if (name === "people.changed") {
        if (Date.now() <= syncRef.current.suppressPeopleUntil) { syncRef.current.suppressPeopleUntil = 0; return; }
        coal.schedule("speakers");
      } else if (name === "series.changed" || name === "resync") coal.schedule("all");
      else if (name === "settings.changed") {
        const keys = Array.isArray(data.keys) ? (data.keys as unknown[]) : [];
        if (data.key === "ui.meeting_split") applyRemoteSplit(data.value);
        else if (keys.includes("ui.meeting_split")) {
          api.get<AppStatus>("/api/status").then((st) => applyRemoteSplit(st.meeting_split)).catch(() => {});
        }
      }
    }).then((fn) => (alive ? (unsub = fn) : fn()));
    return () => { alive = false; coal.dispose(); unsub?.(); };
  }, [applyRemoteSplit, meetingId, onDeleted, reloadAll, reloadSpeakers, syncRef]);
}

function useMeetingResources(meetingId: number, transcriptMode: "revised" | "original") {
  const detailRes = useResource<MeetingDetail>(
    `meeting:${meetingId}:detail`,
    (signal) => api.get(`/api/meetings/${meetingId}`, { signal }),
  );
  const transcriptRes = useResource<{ has_revised: boolean; rows: TranscriptRow[] }>(
    `meeting:${meetingId}:transcript:${transcriptMode}`,
    (signal) => api.get(`/api/meetings/${meetingId}/transcript?mode=${transcriptMode}`, { signal }),
  );
  const timelineRes = useResource<TimelineData>(
    `meeting:${meetingId}:timeline`,
    (signal) => api.get(`/api/meetings/${meetingId}/timeline`, { signal }),
  );
  const reviewRes = useResource<{ items: ReviewVoiceItem[] }>(
    `meeting:${meetingId}:review`,
    (signal) => api.get(`/api/meetings/${meetingId}/review`, { signal }),
  );
  const chatRes = useResource<{ messages: ChatMessageRow[] }>(
    `meeting:${meetingId}:chat`,
    (signal) => api.get(`/api/meetings/${meetingId}/chat`, { signal }),
  );
  return { detailRes, transcriptRes, timelineRes, reviewRes, chatRes };
}

function useMeetingReloads(
  meetingId: number,
  transcriptMode: "revised" | "original",
  res: ReturnType<typeof useMeetingResources>,
  clearChat: () => void,
) {
  const { detailRes, transcriptRes, timelineRes, reviewRes, chatRes } = res;
  const rDetail = detailRes.reload;
  const rTranscript = transcriptRes.reload;
  const rTimeline = timelineRes.reload;
  const rReview = reviewRes.reload;
  const rChat = chatRes.reload;
  const otherMode = transcriptMode === "revised" ? "original" : "revised";

  const reloadAll = useCallback(() => {
    clearChat();
    evictResourceCache(`meeting:${meetingId}:transcript:${otherMode}`);
    rDetail(); rTranscript(); rTimeline(); rReview(); rChat();
  }, [clearChat, meetingId, otherMode, rChat, rDetail, rReview, rTimeline, rTranscript]);

  const reloadSpeakers = useCallback(() => {
    evictResourceCache(`meeting:${meetingId}:transcript:${otherMode}`);
    rDetail(); rTranscript(); rReview(); rTimeline();
  }, [meetingId, otherMode, rDetail, rReview, rTimeline, rTranscript]);

  return { reloadAll, reloadSpeakers, reloadTranscript: rTranscript };
}

function useMeetingSyncCallbacks(
  meetingId: number,
  reloadAll: () => void,
  reloadSpeakers: () => void,
  onDeleted: () => void,
  applyRemoteSplit: (raw: unknown) => void,
) {
  const syncRef = useRef<SseSyncState>({ suppressMeetingUntil: 0, suppressPeopleUntil: 0, lastSseAt: 0 });
  const reloadAfterMutation = useCallback((startedAt?: number) => {
    const now = Date.now();
    if (startedAt != null && syncRef.current.lastSseAt >= startedAt) return;
    syncRef.current.suppressMeetingUntil = now + 450;
    reloadAll();
  }, [reloadAll]);
  const reloadAfterReview = useCallback(() => {
    const now = Date.now();
    invalidate("meetings");
    invalidate("people");
    invalidate("actions");
    syncRef.current.suppressMeetingUntil = now + 450;
    syncRef.current.suppressPeopleUntil = now + 450;
    reloadAll();
  }, [reloadAll]);
  useMeetingSseSync(meetingId, reloadAll, reloadSpeakers, onDeleted, applyRemoteSplit, syncRef);
  return { reloadAfterMutation, reloadAfterReview };
}

// Carga isolada por AbortController com cache, erro explícito e proteção de exclusão (F6.3, 1F.1, 1F.2, F6.14)
export function useMeetingData(meetingId: number, transcriptMode: "revised" | "original") {
  const [deletedByEvent, setDeletedByEvent] = useState(false);
  const [chatOverride, setChatOverride] = useState<ChatMessageRow[] | null>(null);
  useEffect(() => { setDeletedByEvent(false); setChatOverride(null); }, [meetingId]);

  const res = useMeetingResources(meetingId, transcriptMode);
  const { splitRatio, onSplitChange, applyRemoteSplit } = useSplitPreference();
  const clearChat = useCallback(() => setChatOverride(null), []);
  const { reloadAll, reloadSpeakers, reloadTranscript } = useMeetingReloads(meetingId, transcriptMode, res, clearChat);
  const markDeleted = useCallback(() => setDeletedByEvent(true), []);
  const { reloadAfterMutation, reloadAfterReview } = useMeetingSyncCallbacks(
    meetingId, reloadAll, reloadSpeakers, markDeleted, applyRemoteSplit,
  );

  const transcript = res.transcriptRes.data?.rows ?? EMPTY_TRANSCRIPT;
  const speakerColors = useMemo(
    () => speakerColorsByOrder(transcript.map((r) => speakerFilterKey(r))),
    [transcript],
  );
  const isDeleted = deletedByEvent || (res.detailRes.error instanceof ApiError && res.detailRes.error.status === 404);

  return {
    detail: res.detailRes.data ?? null,
    detailLoading: res.detailRes.loading,
    detailError: res.detailRes.error,
    transcript,
    hasRevised: res.transcriptRes.data?.has_revised ?? false,
    transcriptLoading: res.transcriptRes.loading,
    transcriptError: res.transcriptRes.error,
    reloadTranscript,
    timeline: res.timelineRes.data ?? null,
    reviewItems: res.reviewRes.data?.items ?? [],
    chat: chatOverride ?? res.chatRes.data?.messages ?? [],
    setChatOverride,
    speakerColors,
    isDeleted,
    splitRatio,
    onSplitChange,
    reloadAll,
    reloadAfterMutation,
    reloadAfterReview,
  };
}
