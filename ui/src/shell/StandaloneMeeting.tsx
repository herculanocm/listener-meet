import { useCallback, useEffect, useState } from "react";
import { api, onEvent } from "../api/client";
import type { AppStatus, PersonItem } from "../api/types";
import { InlineError } from "../components/Primitives";
import { applyTheme } from "../lib/theme";
import { invalidate, useResource } from "../lib/useResource";
import { MeetingDetailView } from "../pages/MeetingDetailView";

function useStandaloneSync(theme: AppStatus["theme"] | undefined) {
  useEffect(() => {
    if (theme) applyTheme(theme);
  }, [theme]);

  useEffect(() => {
    const offPeople = onEvent("people.changed", () => invalidate("people"));
    const offSettings = onEvent("settings.changed", () => invalidate("status"));
    const offResync = onEvent("resync", () => {
      invalidate("status");
      invalidate("people");
    });
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    const onSys = () => {
      if (theme === "system") applyTheme("system");
    };
    mq?.addEventListener?.("change", onSys);
    return () => {
      offPeople();
      offSettings();
      offResync();
      mq?.removeEventListener?.("change", onSys);
    };
  }, [theme]);
}

// Janela avulsa de reunião em #/meeting/<id> (F6.3, 1E.2, contrato 10 e 13)
export function StandaloneMeeting({ meetingId }: { meetingId: number }) {
  const [rateOverride, setRateOverride] = useState<number | null>(null);
  const statusRes = useResource<AppStatus>("status", (signal) => api.get<AppStatus>("/api/status", { signal }));
  const peopleRes = useResource<{ people: PersonItem[] }>("people", (signal) =>
    api.get<{ people: PersonItem[] }>("/api/people", { signal }),
  );

  useStandaloneSync(statusRes.data?.theme);

  const changeRate = useCallback((r: number) => {
    setRateOverride(r);
    void api.patch("/api/settings", { settings: { "ui.playback_rate": String(r) } }).catch(() => {});
  }, []);

  const err = statusRes.error || peopleRes.error;
  return (
    <div className="flex h-full flex-col bg-[var(--bg-layer)]">
      {err && (
        <div className="px-4 pt-3">
          <InlineError
            message={err.message}
            onRetry={() => {
              statusRes.reload();
              peopleRes.reload();
            }}
          />
        </div>
      )}
      <div className="min-h-0 flex-1">
        <MeetingDetailView
          meetingId={meetingId}
          people={peopleRes.data?.people ?? []}
          playbackRate={rateOverride ?? statusRes.data?.playback_rate ?? 1}
          onChangeRate={changeRate}
          onBack={() => window.close()}
          onDeleted={() => window.close()}
        />
      </div>
    </div>
  );
}
