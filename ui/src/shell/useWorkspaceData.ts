import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, getConnectionState, invokeTauri, reconnectEventsNow, retryTauriService, subscribeEvents } from "../api/client";
import { getTauriServiceError, onTauriServiceError } from "../api/connection";
import type {
  AppStatus,
  MeetingItem,
  NavSection,
  PendingCallInfo,
  PersonItem,
  QueueSnapshot,
  RecordingState,
  RecordingSummary,
  SettingsBundle,
  ThemeMode,
} from "../api/types";
import { applyTheme, readStoredTheme } from "../lib/theme";
import { pushErrorToast } from "../lib/actionError";
import { invalidate, useResource } from "../lib/useResource";
import {
  clearPendingDeviceToast,
  isIslandVisible,
  queuePendingDeviceToast,
  recordingStore,
  startRecordingFeed,
  useRecording,
} from "../state/recording";

type ResourceKey = "status" | "meetings" | "people" | "actions" | "settings" | "queue";
type QueueProgressPatch = Record<number, { step: string; progress: number }>;

export interface PreflightDefaults {
  liveEnabled: boolean;
  livePartial: boolean;
  suggestEnabled: boolean;
}

function parseBoolSetting(raw: string | undefined, fallback: boolean): boolean {
  if (raw === undefined) return fallback;
  const low = raw.trim().toLowerCase();
  if (low === "1" || low === "true" || low === "sim" || low === "yes" || low === "on") return true;
  if (low === "0" || low === "false" || low === "não" || low === "nao" || low === "no" || low === "off" || low === "") return false;
  return fallback;
}

function extractPreflightDefaults(items: SettingsBundle["settings"] | undefined): PreflightDefaults | undefined {
  if (!items) return undefined;
  const byKey = new Map(items.map((item) => [item.key, item.value]));
  return {
    liveEnabled: parseBoolSetting(byKey.get("live.enabled"), false),
    livePartial: parseBoolSetting(byKey.get("live.partial"), false),
    suggestEnabled: parseBoolSetting(byKey.get("suggest.enabled"), true),
  };
}

const COALESCE_MS = 500;
const EMPTY_QUEUE: QueueSnapshot = { paused_manual: false, active_count: 0, index_active_count: 0, jobs: [] };

// Coalesce invalidações SSE por recurso em janelas de 500 ms (F6.3, 1E.1, critério 6)
function createInvalidationCoalescer(delayMs = COALESCE_MS) {
  const timers = new Map<ResourceKey, number>();

  const schedule = (...keys: ResourceKey[]) => {
    for (const key of keys) {
      const existing = timers.get(key);
      if (existing !== undefined) window.clearTimeout(existing);
      const timer = window.setTimeout(() => {
        timers.delete(key);
        invalidate(key);
      }, delayMs);
      timers.set(key, timer);
    }
  };

  const dispose = () => {
    for (const timer of timers.values()) window.clearTimeout(timer);
    timers.clear();
  };

  return { schedule, dispose };
}

function mergeQueueProgress(base: QueueSnapshot, patches: QueueProgressPatch): QueueSnapshot {
  const ids = Object.keys(patches);
  if (ids.length === 0 || base.jobs.length === 0) return base;
  let changed = false;
  const jobs = base.jobs.map((job) => {
    const patch = patches[job.id];
    if (!patch || (job.step === patch.step && job.progress === patch.progress)) return job;
    changed = true;
    return { ...job, step: patch.step, progress: patch.progress };
  });
  return changed ? { ...base, jobs } : base;
}

function extractProgressMap(data: Record<string, unknown>): QueueProgressPatch {
  const list = Array.isArray(data.jobs) ? data.jobs : [];
  const next: QueueProgressPatch = {};
  for (const item of list) {
    if (!item || typeof item !== "object") continue;
    const row = item as { id?: unknown; step?: unknown; progress?: unknown };
    if (typeof row.id === "number" && typeof row.step === "string" && typeof row.progress === "number") {
      next[row.id] = { step: row.step, progress: row.progress };
    }
  }
  return next;
}

function useOverlaySync(onRecordingStarted: () => void): void {
  const wasActiveRef = useRef(false);
  const recKey = useRecording(
    (s) => `${s.active ? 1 : 0}:${s.state || "idle"}:${s.live_enabled && s.caption_tray !== false ? 1 : 0}`,
  );

  useEffect(() => {
    const [activeFlag, state, drawerFlag] = recKey.split(":");
    const active = activeFlag === "1";
    void invokeTauri("set_tray_state", { state: state || "idle" }).catch(() => {});
    if (active && !wasActiveRef.current) {
      wasActiveRef.current = true;
      onRecordingStarted();
      void invokeTauri("sync_recording_overlays", { active: true, showDrawer: drawerFlag === "1", state }).catch(() => {});
    } else if (!active && wasActiveRef.current) {
      wasActiveRef.current = false;
      void invokeTauri("sync_recording_overlays", { active: false, showDrawer: false, state: "idle" }).catch(() => {});
    }
  }, [recKey, onRecordingStarted]);
}

interface EventCallbacks {
  schedule: (...keys: ResourceKey[]) => void;
  setQueueProgress: React.Dispatch<React.SetStateAction<QueueProgressPatch>>;
  setPostSummary: (s: RecordingSummary | null) => void;
  setPendingCall: React.Dispatch<React.SetStateAction<PendingCallInfo | null | undefined>>;
  setPreflightHint: (h: { exe: string; label?: string } | null) => void;
  setReconnecting: (v: boolean) => void;
  onNavigateSection: (section: NavSection) => void;
}

function dispatchWorkspaceEvent(name: string, data: Record<string, unknown>, cb: EventCallbacks): void {
  if (name === "meetings.changed") {
    const keys: ResourceKey[] = ["meetings", "actions"];
    if ("person_id" in data || "source_id" in data || "dest_person_id" in data) keys.push("people");
    cb.schedule(...keys);
  } else if (name === "people.changed") {
    cb.schedule("people", "meetings", "actions");
  } else if (name === "queue.changed") {
    cb.schedule("queue");
  } else if (name === "queue.progress") {
    const patch = extractProgressMap(data);
    if (Object.keys(patch).length > 0) cb.setQueueProgress((prev) => ({ ...prev, ...patch }));
  } else if (name === "settings.changed") {
    cb.schedule("settings", "status");
  } else if (name === "resync") {
    cb.setReconnecting(false);
    cb.schedule("status", "meetings", "people", "actions", "settings", "queue");
  } else if (name === "connection.state") {
    cb.setReconnecting(data.connected === false);
  } else if (name === "recording.stopped") {
    cb.setPostSummary(data as unknown as RecordingSummary);
    void invokeTauri("show_overlay", { label: "toast" }).catch(() => {});
    invalidate("meetings");
    invalidate("actions");
    invalidate("queue");
  } else if (name === "call.detected") {
    cb.setPendingCall(data as unknown as PendingCallInfo);
    void invokeTauri("show_overlay", { label: "call-prompt" }).catch(() => {});
  } else if (name === "call.dismissed") {
    cb.setPendingCall((prev) => (prev && data.exe && prev.exe !== data.exe ? prev : null));
    void invokeTauri("hide_overlay", { label: "call-prompt" }).catch(() => {});
  } else if (name === "toast") {
    void invokeTauri("show_overlay", { label: "toast" }).catch(() => {});
  } else if (name === "recording.device") {
    handleRecordingDeviceEvent(data);
  } else if (name === "hotkey.action") {
    handleHotkeyAction(data, cb);
  }
}

// F6.6 (U-219, D-144): abre o toast de canal perdido só quando a ilha estiver recolhida.
function handleRecordingDeviceEvent(data: Record<string, unknown>): void {
  const ch = typeof data.channel === "string" ? data.channel : "";
  if (data.kind === "device_back") {
    if (ch) clearPendingDeviceToast(ch);
    return;
  }
  if (data.kind === "device_lost" && !isIslandVisible()) {
    if (ch) queuePendingDeviceToast(ch);
    void invokeTauri("show_overlay", { label: "toast" }).catch(() => {});
  }
}

function handleHotkeyAction(data: Record<string, unknown>, cb: EventCallbacks): void {
  const action = String(data.action || "");
  if (action === "start") {
    if (data.source_exe) {
      cb.setPreflightHint({ exe: String(data.source_exe), label: data.source_label ? String(data.source_label) : undefined });
    }
    cb.onNavigateSection("preflight");
    void invokeTauri("focus_main", { section: "preflight" }).catch(() => {});
  } else if (action === "history") {
    cb.onNavigateSection("meetings");
    void invokeTauri("focus_main", { section: "meetings" }).catch(() => {});
  } else if ((action === "suggest" || action === "suggest_screen") && data.open_drawer) {
    void invokeTauri("show_overlay", { label: "drawer" }).catch(() => {});
  }
}

function useWorkspaceEventBus(connected: boolean, callbacks: Omit<EventCallbacks, "schedule">): void {
  const cbRef = useRef(callbacks);
  cbRef.current = callbacks;

  useEffect(() => {
    if (!connected) return;
    const coalescer = createInvalidationCoalescer(COALESCE_MS);
    const stopFeed = startRecordingFeed();
    let unsub: (() => void) | null = null;
    let disposed = false;

    void subscribeEvents((name, data) => {
      if (!disposed) {
        dispatchWorkspaceEvent(name, data, { ...cbRef.current, schedule: coalescer.schedule });
      }
    }).then((fn) => {
      if (disposed) fn();
      else unsub = fn;
    });

    return () => {
      disposed = true;
      coalescer.dispose();
      stopFeed();
      unsub?.();
    };
  }, [connected]);
}

function useWorkspaceResources() {
  const statusRes = useResource<AppStatus>("status", (s) => api.get<AppStatus>("/api/status", { signal: s }));
  const status = statusRes.data ?? null;
  const ready = Boolean(status && !status.first_run);
  return {
    statusRes,
    status,
    meetingsRes: useResource<{ meetings: MeetingItem[] }>(ready ? "meetings" : null, (s) => api.get("/api/meetings", { signal: s })),
    peopleRes: useResource<{ people: PersonItem[] }>(ready ? "people" : null, (s) => api.get("/api/people", { signal: s })),
    actionsRes: useResource<{ overdue_count: number }>(ready ? "actions" : null, (s) => api.get("/api/actions", { signal: s })),
    settingsRes: useResource<SettingsBundle>(ready ? "settings" : null, (s) => api.get("/api/settings", { signal: s })),
    queueRes: useResource<QueueSnapshot>(ready ? "queue" : null, (s) => api.get("/api/queue", { signal: s })),
  };
}

function useThemeAndRate(status: AppStatus | null) {
  const [themeOverride, setThemeOverride] = useState<ThemeMode | null>(null);
  const [rateOverride, setRateOverride] = useState<number | null>(null);
  const theme = themeOverride ?? status?.theme ?? readStoredTheme();
  const playbackRate = rateOverride ?? status?.playback_rate ?? 1;

  const setTheme = useCallback((next: ThemeMode) => { setThemeOverride(next); applyTheme(next); }, []);
  const applyRemoteTheme = useCallback((next: ThemeMode, prev: ThemeMode) => {
    setTheme(next);
    void api.patch("/api/settings", { settings: { "ui.theme": next } }).catch((err) => {
      setTheme(prev);
      pushErrorToast("salvar o tema", err, () => applyRemoteTheme(next, prev));
    });
  }, [setTheme]);
  const cycleTheme = useCallback(() => {
    const next: ThemeMode = theme === "system" ? "dark" : theme === "dark" ? "light" : "system";
    applyRemoteTheme(next, theme);
  }, [theme, applyRemoteTheme]);
  const changeRate = useCallback((r: number) => {
    const prev = playbackRate;
    setRateOverride(r);
    void api.patch("/api/settings", { settings: { "ui.playback_rate": String(r) } }).catch((err) => {
      setRateOverride(prev);
      pushErrorToast("salvar a velocidade", err, () => changeRate(r));
    });
  }, [playbackRate]);

  const resetOverrides = useCallback(() => { setThemeOverride(null); setRateOverride(null); }, []);
  return { theme, playbackRate, setTheme, cycleTheme, changeRate, resetOverrides };
}

function useTauriConnectionControl(reloadStatus: () => void) {
  const [tauriServiceError, setTauriServiceError] = useState<string | null>(() => getTauriServiceError());
  const [reconnecting, setReconnecting] = useState<boolean>(() => !getConnectionState().connected);

  useEffect(() => onTauriServiceError(setTauriServiceError), []);

  const retryTauriConnection = useCallback(async () => {
    try {
      await retryTauriService();
      setReconnecting(false);
      reconnectEventsNow();
      for (const k of ["status", "meetings", "people", "actions", "settings", "queue"] as const) invalidate(k);
      reloadStatus();
    } catch {
      // erro já publicado via onTauriServiceError
    }
  }, [reloadStatus]);

  return { tauriServiceError, reconnecting, setReconnecting, retryTauriConnection };
}

function buildSectionErrors(
  r: Pick<ReturnType<typeof useWorkspaceResources>, "meetingsRes" | "peopleRes" | "actionsRes" | "settingsRes" | "queueRes">,
) {
  const errOf = (res: { error: Error | null; reload: () => void }) =>
    res.error ? { message: res.error.message, retry: res.reload } : null;
  return {
    meetings: errOf(r.meetingsRes), people: errOf(r.peopleRes), actions: errOf(r.actionsRes),
    settings: errOf(r.settingsRes), activity: errOf(r.queueRes),
  };
}

// Estado global de dados do Workspace via useResource e store externo da gravação (F6.3, 1E.1, 0B.4, F6.5 C)
export function useWorkspaceData(onNavigateSection: (section: NavSection) => void) {
  const res = useWorkspaceResources();
  const { statusRes, status, meetingsRes, peopleRes, actionsRes, settingsRes, queueRes } = res;
  const { theme, playbackRate, setTheme, cycleTheme, changeRate, resetOverrides } = useThemeAndRate(status);
  const { tauriServiceError, reconnecting, setReconnecting, retryTauriConnection } = useTauriConnectionControl(statusRes.reload);
  const [pendingCallOverride, setPendingCallOverride] = useState<PendingCallInfo | null | undefined>(undefined);
  const [preflightHint, setPreflightHint] = useState<{ exe: string; label?: string } | null>(null);
  const [postSummary, setPostSummary] = useState<RecordingSummary | null>(null);
  const [queueProgress, setQueueProgress] = useState<QueueProgressPatch>({});

  const clearPostSummary = useCallback(() => setPostSummary(null), []);
  useOverlaySync(clearPostSummary);

  useEffect(() => {
    if (!status) return;
    resetOverrides(); setPendingCallOverride(undefined); applyTheme(status.theme);
    const cur = recordingStore.get();
    if (!cur.active && cur.state === "idle") recordingStore.set(status.recording as RecordingState);
  }, [status, resetOverrides]);

  useEffect(() => { setQueueProgress({}); }, [queueRes.data]);
  useWorkspaceEventBus(Boolean(status), {
    setQueueProgress, setPostSummary, setPendingCall: setPendingCallOverride, setPreflightHint, setReconnecting, onNavigateSection,
  });

  const pendingCall = pendingCallOverride !== undefined ? pendingCallOverride : (status?.pending_call ?? null);
  const queue = useMemo(() => mergeQueueProgress(queueRes.data ?? status?.queue ?? EMPTY_QUEUE, queueProgress), [queueRes.data, status?.queue, queueProgress]);
  const preflightDefaults = useMemo(() => extractPreflightDefaults(settingsRes.data?.settings), [settingsRes.data?.settings]);

  return {
    status, statusError: statusRes.error, reloadStatus: statusRes.reload,
    tauriServiceError, reconnecting, retryTauriConnection,
    meetings: meetingsRes.data?.meetings ?? [], people: peopleRes.data?.people ?? [],
    presets: settingsRes.data?.presets ?? [], preflightDefaults, overdueActions: actionsRes.data?.overdue_count ?? 0,
    queue, theme, playbackRate, pendingCall, preflightHint, postSummary,
    setPreflightHint, setPostSummary, setTheme, cycleTheme, changeRate, refreshQueue: queueRes.reload,
    refreshMeetings: () => { invalidate("meetings"); invalidate("actions"); },
    refreshActions: () => { invalidate("actions"); invalidate("meetings"); },
    refreshPeople: () => { invalidate("people"); invalidate("meetings"); },
    refreshRecording: () => { invalidate("status"); invalidate("meetings"); invalidate("queue"); },
    sectionError: buildSectionErrors(res),
  };
}
