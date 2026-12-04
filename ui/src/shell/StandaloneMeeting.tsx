import { useCallback, useEffect, useState } from "react";
import { api, getConnectionState, isTauriShell, onEvent, reconnectEventsNow, retryTauriService } from "../api/client";
import { getTauriServiceError, onTauriServiceError } from "../api/connection";
import type { AppStatus, PersonItem, SeriesItem } from "../api/types";
import { InlineError } from "../components/Primitives";
import { ReconnectingBanner } from "../components/ReconnectingBanner";
import { UiToastHost } from "../components/UiToastHost";
import { pushErrorToast } from "../lib/actionError";
import { applyTheme } from "../lib/theme";
import { invalidate, useResource } from "../lib/useResource";
import { MeetingDetailView } from "../pages/MeetingDetailView";
import { ConnectScreen } from "./ConnectScreen";

function useStandaloneSync(theme: AppStatus["theme"] | undefined, onReconnectChange: (v: boolean) => void) {
  useEffect(() => {
    if (theme) applyTheme(theme);
  }, [theme]);

  useEffect(() => {
    const offPeople = onEvent("people.changed", () => invalidate("people"));
    const offSeries = onEvent("series.changed", () => invalidate("series"));
    const offMeetings = onEvent("meetings.changed", (d) => { if (d.person_id != null) invalidate("people"); });
    const offSettings = onEvent("settings.changed", () => invalidate("status"));
    const offConn = onEvent("connection.state", (d) => onReconnectChange(d.connected === false));
    const offResync = onEvent("resync", () => {
      onReconnectChange(false);
      invalidate("status");
      invalidate("people");
      invalidate("series");
    });
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    const onSys = () => {
      if (theme === "system") applyTheme("system");
    };
    mq?.addEventListener?.("change", onSys);
    return () => {
      offPeople();
      offSeries();
      offMeetings();
      offSettings();
      offConn();
      offResync();
      mq?.removeEventListener?.("change", onSys);
    };
  }, [theme, onReconnectChange]);
}

function useStandaloneTauriRetry(reloadAll: () => void) {
  const [reconnecting, setReconnecting] = useState<boolean>(() => !getConnectionState().connected);
  const [tauriErr, setTauriErr] = useState<string | null>(() => getTauriServiceError());
  useEffect(() => onTauriServiceError(setTauriErr), []);
  const retryTauri = useCallback(async () => {
    try {
      await retryTauriService();
      setReconnecting(false);
      reconnectEventsNow();
      reloadAll();
    } catch { /* erro já publicado em tauriErr */ }
  }, [reloadAll]);
  return { reconnecting, setReconnecting, tauriErr, retryTauri };
}

// Janela avulsa de reunião em #/meeting/<id> (F6.3, 1E.2, F6.5 C)
export function StandaloneMeeting({ meetingId }: { meetingId: number }) {
  const [rateOverride, setRateOverride] = useState<number | null>(null);
  const statusRes = useResource<AppStatus>("status", (signal) => api.get<AppStatus>("/api/status", { signal }));
  const peopleRes = useResource<{ people: PersonItem[] }>("people", (signal) =>
    api.get<{ people: PersonItem[] }>("/api/people", { signal }),
  );
  const seriesRes = useResource<{ series: SeriesItem[] }>("series", (signal) =>
    api.get<{ series: SeriesItem[] }>("/api/series", { signal }),
  );
  const reloadAll = useCallback(() => {
    statusRes.reload(); peopleRes.reload(); seriesRes.reload();
  }, [statusRes.reload, peopleRes.reload, seriesRes.reload]);
  const { reconnecting, setReconnecting, tauriErr, retryTauri } = useStandaloneTauriRetry(reloadAll);
  useStandaloneSync(statusRes.data?.theme, setReconnecting);

  const currentRate = rateOverride ?? statusRes.data?.playback_rate ?? 1;
  const changeRate = useCallback((r: number) => {
    const prev = currentRate;
    setRateOverride(r);
    void api.patch("/api/settings", { settings: { "ui.playback_rate": String(r) } }).catch((err) => {
      setRateOverride(prev);
      pushErrorToast("salvar a velocidade", err, () => changeRate(r));
    });
  }, [currentRate]);

  if (isTauriShell() && tauriErr) return <ConnectScreen error={tauriErr} tauriMode onRetry={retryTauri} />;

  const err = statusRes.error || peopleRes.error;
  return (
    <div className="flex h-full flex-col bg-[var(--bg-layer)]">
      {reconnecting && <ReconnectingBanner />}
      {err && <div className="px-4 pt-3"><InlineError message={err.message} onRetry={reloadAll} /></div>}
      <div className="min-h-0 flex-1">
        <MeetingDetailView
          meetingId={meetingId}
          people={peopleRes.data?.people ?? []}
          series={seriesRes.data?.series ?? []}
          playbackRate={currentRate}
          onChangeRate={changeRate}
          onBack={() => window.close()}
          onDeleted={() => window.close()}
        />
      </div>
      <UiToastHost />
    </div>
  );
}
