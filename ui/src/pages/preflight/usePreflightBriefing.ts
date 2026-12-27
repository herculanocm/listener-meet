import { useCallback, useEffect, useRef, useState } from "react";
import { api, onEvent } from "../../api/client";
import type { BriefingResponse, GlossarySuggestResponse, PreMeetingBriefing } from "../../api/types";
import { plural } from "../../lib/format";

export function mergeTerms(terms: string[], current: string): string {
  const existing = current
    .split(/[,;\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
  const seen = new Set(existing.map((s) => s.toLowerCase()));
  const out = [...existing];
  for (const term of terms) {
    const clean = term.trim();
    if (clean && !seen.has(clean.toLowerCase())) {
      seen.add(clean.toLowerCase());
      out.push(clean);
    }
  }
  return out.join(", ");
}

export function useBriefingPreview(participants: string, seriesId: number | null = null) {
  const [revision, refresh] = useState(0);
  useEffect(() => {
    if (seriesId == null) return;
    const off = ["meetings.changed", "people.changed", "series.changed", "resync"]
      .map((event) => onEvent(event, () => refresh((n) => n + 1)));
    return () => off.forEach((unsubscribe) => unsubscribe());
  }, [seriesId]);
  const [preview, setPreview] = useState<{ seriesId: number | null; briefing: PreMeetingBriefing | null }>();
  // Nunca exibir o briefing da série anterior durante a espera da consulta nova.
  const briefing = preview?.seriesId === seriesId ? preview.briefing : null;
  const setBriefing = useCallback((next: PreMeetingBriefing | null) => {
    setPreview({ seriesId, briefing: next });
  }, [seriesId]);

  useEffect(() => {
    const raw = participants.trim();
    if (!raw && seriesId == null) {
      setBriefing(null);
      return;
    }
    const ctrl = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const res = await api.post<BriefingResponse>(
          "/api/recording/briefing",
          { participants: raw, ...(seriesId != null ? { series_id: seriesId } : {}) },
          { signal: ctrl.signal },
        );
        if (!ctrl.signal.aborted) setBriefing(res.briefing);
      } catch {
        if (!ctrl.signal.aborted) setBriefing(null);
      }
    }, 350);
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [participants, seriesId, setBriefing, revision]);

  return { briefing, setBriefing };
}

function formatGlossaryStatus(res: GlossarySuggestResponse): string {
  if (res.error) return res.error;
  const n = res.terms.length;
  const k = res.people.length;
  const peopleNote = k > 0 ? `; ${plural(k, "participante com ficha", "participantes com ficha")}` : "";
  if (res.call_id == null) {
    if (n === 0 && k === 0) return "";
    return n > 0 ? `${plural(n, "termo", "termos")} do histórico da série${peopleNote}` : peopleNote.replace(/^;\s*/, "");
  }
  return `${plural(n, "termo sugerido", "termos sugeridos")} pela IA${peopleNote}`;
}

function refreshBriefingWithIds(
  participants: string,
  personIds: number[],
  seriesId: number | null,
  signal: AbortSignal,
  setBriefing: (next: PreMeetingBriefing | null) => void,
) {
  void api
    .post<BriefingResponse>(
      "/api/recording/briefing",
      { participants, person_ids: personIds, ...(seriesId != null ? { series_id: seriesId } : {}) },
      { signal },
    )
    .then((br) => {
      if (!signal.aborted && br.briefing) setBriefing(br.briefing);
    })
    .catch(() => {});
}

async function fetchGlossarySuggestion(opts: {
  title: string;
  participants: string;
  language: string;
  glossary: string;
  seriesId: number | null;
  signal: AbortSignal;
  setGlossary: React.Dispatch<React.SetStateAction<string>>;
  setGlossaryCallIds: React.Dispatch<React.SetStateAction<number[]>>;
  setExpectedPeopleIds: React.Dispatch<React.SetStateAction<number[]>>;
  setBriefing: (next: PreMeetingBriefing | null) => void;
  setGlossaryStatus: (s: string) => void;
}) {
  const res = await api.post<GlossarySuggestResponse>(
    "/api/recording/glossary",
    {
      title: opts.title, participants: opts.participants, language: opts.language, glossary: opts.glossary,
      ...(opts.seriesId != null ? { series_id: opts.seriesId } : {}),
    },
    { signal: opts.signal },
  );
  if (opts.signal.aborted) return;
  if (res.terms.length > 0) opts.setGlossary((prev) => mergeTerms(res.terms, prev));
  if (res.call_id != null) {
    opts.setGlossaryCallIds((prev) => (prev.includes(res.call_id!) ? prev : [...prev, res.call_id!]));
  }
  opts.setExpectedPeopleIds(res.expected_people_ids);
  if (res.expected_people_ids.length > 0) {
    refreshBriefingWithIds(opts.participants, res.expected_people_ids, opts.seriesId, opts.signal, opts.setBriefing);
  }
  opts.setGlossaryStatus(formatGlossaryStatus(res));
}

interface GlossarySuggestOpts {
  title: string;
  participants: string;
  language: string;
  glossary: string;
  seriesId: number | null;
  setGlossary: React.Dispatch<React.SetStateAction<string>>;
  setBriefing: (next: PreMeetingBriefing | null) => void;
}

export function useGlossarySuggest({ title, participants, language, glossary, seriesId, setGlossary, setBriefing }: GlossarySuggestOpts) {
  const [glossaryStatus, setGlossaryStatus] = useState("");
  const [glossaryBusy, setGlossaryBusy] = useState(false);
  const [expectedPeopleIds, setExpectedPeopleIds] = useState<number[]>([]);
  const [glossaryCallIds, setGlossaryCallIds] = useState<number[]>([]);
  const glossaryRef = useRef(glossary);
  glossaryRef.current = glossary;

  useEffect(() => {
    const t = title.trim();
    const p = participants.trim();
    setGlossaryStatus("");
    setGlossaryBusy(false);
    setExpectedPeopleIds([]);
    if (!t && !p && seriesId == null) return;
    const ctrl = new AbortController();
    const timer = window.setTimeout(async () => {
      setGlossaryBusy(true);
      try {
        await fetchGlossarySuggestion({
          title: t, participants: p, language, glossary: glossaryRef.current, seriesId, signal: ctrl.signal,
          setGlossary, setGlossaryCallIds, setExpectedPeopleIds, setBriefing, setGlossaryStatus,
        });
      } catch {
        if (!ctrl.signal.aborted) setGlossaryStatus("Glossário indisponível agora.");
      } finally {
        if (!ctrl.signal.aborted) setGlossaryBusy(false);
      }
    }, 1500);
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [title, participants, language, seriesId, setBriefing, setGlossary]);

  return { glossaryStatus, glossaryBusy, expectedPeopleIds, glossaryCallIds };
}
