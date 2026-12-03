import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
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

  // Fetch único ao montar já gravando para ActiveRecordingView receber os dispositivos (F6.3, 1I.1)
  useEffect(() => {
    if (recordingActive && !devicesLoaded && !mountedRecFetchRef.current && !document.hidden) {
      mountedRecFetchRef.current = true;
      void loadDevices();
    }
  }, [recordingActive, devicesLoaded, loadDevices]);

  return { devicesLoaded, loadDevices };
}

// F6.3 (1I.1, critério 15 e 16): estado de dispositivos preservando escolha de monitor
export function usePreflightDevices({
  recordingActive,
  sourceHint,
  onConsumeHint,
}: {
  recordingActive: boolean;
  sourceHint?: { exe: string; label?: string } | null;
  onConsumeHint?: () => void;
}) {
  const initial = getPreflightDraft();
  const [devices, setDevices] = useState<DeviceSnapshot>(EMPTY_DEVICES);
  const [devicesError, setDevicesError] = useState("");
  const [micId, setMicIdState] = useState(initial.micId);
  const [sourceKind, setSourceKindState] = useState<"app" | "system">(initial.sourceKind);
  const [sourcePid, setSourcePidState] = useState<number | null>(initial.sourcePid);
  const [sourceExe, setSourceExeState] = useState(initial.sourceExe);
  const [sourceLabel, setSourceLabelState] = useState(initial.sourceLabel);
  const [monitorKey, setMonitorKeyState] = useState(initial.monitorKey);

  const setMicId = useCallback((v: string) => { patchPreflightDraft({ micId: v }); setMicIdState(v); }, []);
  const setSourceKind = useCallback((v: "app" | "system") => { patchPreflightDraft({ sourceKind: v }); setSourceKindState(v); }, []);
  const setSourcePid = useCallback((v: number | null) => { patchPreflightDraft({ sourcePid: v }); setSourcePidState(v); }, []);
  const setSourceExe = useCallback((v: string) => { patchPreflightDraft({ sourceExe: v }); setSourceExeState(v); }, []);
  const setSourceLabel = useCallback((v: string) => { patchPreflightDraft({ sourceLabel: v }); setSourceLabelState(v); }, []);
  const setMonitorKey = useCallback((v: string) => { patchPreflightDraft({ monitorKey: v }); setMonitorKeyState(v); }, []);

  const handleLoaded = useCallback((d: DeviceSnapshot) => {
    setDevices(d);
    setDevicesError("");
    if (d.monitors.length > 0) {
      const fallback = (d.monitors.find((m) => m.primary) || d.monitors[0]).key;
      setMonitorKeyState((prev) => {
        const next = prev || fallback;
        if (!prev) patchPreflightDraft({ monitorKey: next });
        return next;
      });
    }
  }, []);

  const { devicesLoaded, loadDevices } = useDevicesFetcher(recordingActive, handleLoaded, setDevicesError);

  const applyHint = useCallback((kind: "app" | "system", pid: number | null, exe: string, label: string) => {
    setSourceKind(kind);
    setSourcePid(pid);
    setSourceExe(exe);
    setSourceLabel(label);
  }, [setSourceExe, setSourceKind, setSourceLabel, setSourcePid]);

  useSourceHintEffect(sourceHint, devicesLoaded, devices.apps, applyHint, onConsumeHint);

  return {
    devices, devicesError, loadDevices,
    micId, setMicId,
    sourceKind, setSourceKind,
    sourcePid, setSourcePid,
    sourceExe, setSourceExe,
    sourceLabel, setSourceLabel,
    monitorKey, setMonitorKey,
  };
}
