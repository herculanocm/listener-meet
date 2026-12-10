import { useCallback, useEffect, useState } from "react";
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

  const fetchToday = useCallback(async (forceRefresh: boolean) => {
    setLoading(true);
    setError("");
    try {
      const url = forceRefresh ? "/api/integrations/calendar/today?refresh=1" : "/api/integrations/calendar/today";
      const res = await api.get<CalendarTodayResponse>(url);
      setEnabled(Boolean(res.enabled));
      setEvents(res.events || []);
      setActiveEvent(res.active_event ?? null);
      const errMsgs = Object.values(res.errors || {}).filter(Boolean);
      if (errMsgs.length > 0) setError(errMsgs.join(" · "));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível consultar a agenda.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!active) return;
    void fetchToday(false);
  }, [active, fetchToday]);

  const refresh = useCallback(() => {
    if (active) void fetchToday(true);
  }, [active, fetchToday]);

  return { enabled, events, activeEvent, error, loading, refresh };
}
