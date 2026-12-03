import { useCallback, useEffect, useRef, useState } from "react";
import { api, onEvent } from "../../api/client";
import type { DeviceSnapshot } from "../../api/types";
import { usePolling } from "../../lib/usePolling";
import { getPreflightDraft, patchPreflightDraft } from "./preflightDraft";

const EMPTY_DEVICES: DeviceSnapshot = { mics: [], outputs: [], apps: [], monitors: [] };

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function useSourceHintEffect(
  sourceHint: { exe: string; label?: string } | null | undefined,
  devicesLoaded: boolean,
  apps: DeviceSnapshot["apps"],
  applyHint: (kind: "app" | "system", pid: number | null, exe: string, label: string) => void,
  onConsumeHint?: () => void,
) {
  useEffect(() => {
    if (!sourceHint || !devicesLoaded) return;
    const wanted = sourceHint.exe.toLowerCase();
    const match = apps.find((a) => a.exe.toLowerCase() === wanted);
    if (match) {
      applyHint("app", match.pid, match.exe, match.title || match.exe);
    } else if (sourceHint.label) {
      applyHint("system", null, sourceHint.exe, sourceHint.label);
    }
    onConsumeHint?.();
  }, [sourceHint, devicesLoaded, apps, applyHint, onConsumeHint]);
}

function useRecordingDeviceEvents(recordingActive: boolean, loadDevices: () => Promise<void>): void {
  useEffect(() => {
    if (!recordingActive) return;
    const refresh = () => { if (!document.hidden) void loadDevices(); };
    const offDevices = onEvent("devices.changed", refresh);
    const offRecDev = onEvent("recording.device", refresh);
    return () => { offDevices(); offRecDev(); };
  }, [recordingActive, loadDevices]);
}

function useDevicesFetcher(
  recordingActive: boolean,
  onLoaded: (d: DeviceSnapshot) => void,
  onError: (msg: string) => void,
) {
  const [devicesLoaded, setDevicesLoaded] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const mountedRecFetchRef = useRef(false);

  const loadDevices = useCallback(async () => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      const d = await api.get<DeviceSnapshot>("/api/devices", { signal: ctrl.signal });
      setDevicesLoaded(true);
      onLoaded(d);
    } catch (e) {
      if (isAbortError(e)) return;
      setDevicesLoaded(true);
      onError(e instanceof Error ? e.message : "Falha ao listar dispositivos de áudio e vídeo");
    }
  }, [onError, onLoaded]);

  useEffect(() => () => abortRef.current?.abort(), []);
  // F6.3 (1I.1, critério 15): polling apenas fora da gravação e com janela visível
  usePolling(loadDevices, 2500, { enabled: !recordingActive, immediate: true });
  useRecordingDeviceEvents(recordingActive, loadDevices);

  // Fetch único ao montar já gravando para ActiveRecordingView receber os dispositivos (F6.3, 1I.1)
  useEffect(() => {
    if (recordingActive && !devicesLoaded && !mountedRecFetchRef.current && !document.hidden) {
      mountedRecFetchRef.current = true;
      void loadDevices();
    }
  }, [recordingActive, devicesLoaded, loadDevices]);

  return { devicesLoaded, loadDevices };
}

function useDeviceDraftSelection() {
  const initial = getPreflightDraft();
  const [micId, setMicIdState] = useState(initial.micId);
  const [sourceKind, setSourceKindState] = useState<"app" | "system">(initial.sourceKind);
  const [sourcePid, setSourcePidState] = useState<number | null>(initial.sourcePid);
  const [sourceExe, setSourceExeState] = useState(initial.sourceExe);
  const [sourceLabel, setSourceLabelState] = useState(initial.sourceLabel);
  const [monitorKey, setMonitorKeyState] = useState(initial.monitorKey);
  const monitorRef = useRef(monitorKey);
  monitorRef.current = monitorKey;

  const setMicId = useCallback((v: string) => { patchPreflightDraft({ micId: v }); setMicIdState(v); }, []);
  const setSourceKind = useCallback((v: "app" | "system") => { patchPreflightDraft({ sourceKind: v }); setSourceKindState(v); }, []);
  const setSourcePid = useCallback((v: number | null) => { patchPreflightDraft({ sourcePid: v }); setSourcePidState(v); }, []);
  const setSourceExe = useCallback((v: string) => { patchPreflightDraft({ sourceExe: v }); setSourceExeState(v); }, []);
  const setSourceLabel = useCallback((v: string) => { patchPreflightDraft({ sourceLabel: v }); setSourceLabelState(v); }, []);
  const setMonitorKey = useCallback((v: string) => { monitorRef.current = v; patchPreflightDraft({ monitorKey: v }); setMonitorKeyState(v); }, []);
  const ensureMonitor = useCallback((fallback: string) => { if (!monitorRef.current) setMonitorKey(fallback); }, [setMonitorKey]);

  return {
    micId, setMicId, sourceKind, setSourceKind, sourcePid, setSourcePid,
    sourceExe, setSourceExe, sourceLabel, setSourceLabel, monitorKey, setMonitorKey, ensureMonitor,
  };
}

// F6.3 (1I.1, critério 15 e 16): estado de dispositivos preservando escolha de monitor e rascunho em memória (F6.7)
export function usePreflightDevices({
  recordingActive, sourceHint, onConsumeHint,
}: {
  recordingActive: boolean; sourceHint?: { exe: string; label?: string } | null; onConsumeHint?: () => void;
}) {
  const [devices, setDevices] = useState<DeviceSnapshot>(EMPTY_DEVICES);
  const [devicesError, setDevicesError] = useState("");
  const sel = useDeviceDraftSelection();

  const handleLoaded = useCallback((d: DeviceSnapshot) => {
    setDevices(d);
    setDevicesError("");
    if (d.monitors.length > 0) sel.ensureMonitor((d.monitors.find((m) => m.primary) || d.monitors[0]).key);
  }, [sel.ensureMonitor]);

  const { devicesLoaded, loadDevices } = useDevicesFetcher(recordingActive, handleLoaded, setDevicesError);
  const applyHint = useCallback((kind: "app" | "system", pid: number | null, exe: string, label: string) => {
    sel.setSourceKind(kind); sel.setSourcePid(pid); sel.setSourceExe(exe); sel.setSourceLabel(label);
  }, [sel.setSourceExe, sel.setSourceKind, sel.setSourceLabel, sel.setSourcePid]);

  useSourceHintEffect(sourceHint, devicesLoaded, devices.apps, applyHint, onConsumeHint);

  return {
    devices, devicesError, loadDevices,
    micId: sel.micId, setMicId: sel.setMicId, sourceKind: sel.sourceKind, setSourceKind: sel.setSourceKind,
    sourcePid: sel.sourcePid, setSourcePid: sel.setSourcePid, sourceExe: sel.sourceExe, setSourceExe: sel.setSourceExe,
    sourceLabel: sel.sourceLabel, setSourceLabel: sel.setSourceLabel, monitorKey: sel.monitorKey, setMonitorKey: sel.setMonitorKey,
  };
}
