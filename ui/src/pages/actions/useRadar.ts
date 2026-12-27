import { useCallback, useEffect, useState } from "react";
import { api, onEvent } from "../../api/client";
import type { ActionRadar, RadarOrigin, RadarProposal } from "../../api/types";

export type RadarCommand = "done" | "wait" | RadarProposal;

async function apply(origin: RadarOrigin, command: RadarCommand) {
  if (!origin.id || !origin.version) throw new Error("A ação mudou. Atualize o radar.");
  if (typeof command === "object") {
    return api.post(`/api/meetings/${command.meeting_id}/proposals/${origin.id}/accept`, {
      status: command.status, radar_version: command.version,
    });
  }
  const change = command === "wait" ? { awaiting: !origin.awaiting } : { status: "feita" };
  return api.patch(`/api/actions/${origin.id}`, { ...change, radar_version: origin.version });
}

function useRadarData(query: string) {
  const [data, setData] = useState<ActionRadar>();
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision((n) => n + 1), []);
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: number;
    const schedule = () => {
      ctrl.abort();
      window.clearTimeout(timer);
      timer = window.setTimeout(reload, 100);
    };
    const off = ["meetings.changed", "people.changed", "series.changed", "resync"].map((name) => onEvent(name, schedule));
    const tomorrow = new Date();
    tomorrow.setHours(24, 0, 0, 0);
    const day = window.setTimeout(reload, Math.max(1, tomorrow.getTime() - Date.now()));
    void api.get<ActionRadar>(`/api/actions/radar?${query}`, { signal: ctrl.signal }).then((next) => {
      if (!ctrl.signal.aborted) { setData(next); setError(""); }
    }).catch(() => {
      if (!ctrl.signal.aborted) { setError("Não foi possível atualizar os compromissos."); setData(undefined); }
    });
    return () => {
      ctrl.abort();
      off.forEach((remove) => remove());
      window.clearTimeout(day);
      window.clearTimeout(timer);
    };
  }, [query, revision, reload]);
  return { data, error, reload };
}

export function useRadar(query: string, onChanged: () => void) {
  const { data, error, reload } = useRadarData(query);
  const [busy, setBusy] = useState(false);
  const [writeError, setWriteError] = useState("");
  const run = async (origin: RadarOrigin, command: RadarCommand) => {
    setBusy(true);
    setWriteError("");
    try {
      await apply(origin, command);
      onChanged();
    } catch (e) {
      setWriteError(e instanceof Error ? e.message : "Não foi possível atualizar a ação.");
    } finally {
      reload();
      setBusy(false);
    }
  };
  return { data, error: error || writeError, busy, run, retry: () => { setWriteError(""); reload(); } };
}
