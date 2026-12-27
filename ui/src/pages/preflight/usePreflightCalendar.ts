import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import type { CalendarEventItem, CalendarTodayResponse } from "../../api/types";

export interface PreflightCalendarState {
  enabled: boolean;
  events: CalendarEventItem[];
  activeEvent: CalendarEventItem | null;
  error: string;
  loading: boolean;
  refresh: () => void;
}

// Busca a agenda de hoje ao abrir o Pré-voo (F6.18, U-236)
export function usePreflightCalendar(active: boolean): PreflightCalendarState {
  const [enabled, setEnabled] = useState(false);
  const [events, setEvents] = useState<CalendarEventItem[]>([]);
  const [activeEvent, setActiveEvent] = useState<CalendarEventItem | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const pending = useRef<AbortController | null>(null);
  const fetchToday = useCallback(async (forceRefresh: boolean) => {
    pending.current?.abort();
    const ctrl = new AbortController();
    pending.current = ctrl;
    setLoading(true);
    setError("");
    try {
      const url = forceRefresh ? "/api/integrations/calendar/today?refresh=1" : "/api/integrations/calendar/today";
      const res = await api.get<CalendarTodayResponse>(url, { signal: ctrl.signal });
      if (ctrl.signal.aborted) return;
      setEnabled(Boolean(res.enabled));
      setEvents(res.enabled ? res.events || [] : []);
      setActiveEvent(res.enabled ? res.active_event ?? null : null);
      const errMsgs = Object.values(res.errors || {}).filter(Boolean);
      if (errMsgs.length > 0) setError(errMsgs.join(" · "));
    } catch (e) {
      if (ctrl.signal.aborted) return;
      setEvents([]);
      setActiveEvent(null);
      setError(e instanceof Error ? e.message : "Não foi possível consultar a agenda.");
    } finally {
      if (!ctrl.signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!active) return;
    void fetchToday(false);
    return () => pending.current?.abort();
  }, [active, fetchToday]);

  const refresh = useCallback(() => {
    if (active) void fetchToday(true);
  }, [active, fetchToday]);

  return { enabled, events, activeEvent, error, loading, refresh };
}
