import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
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

export function useBriefingPreview(participants: string) {
  const [briefing, setBriefing] = useState<PreMeetingBriefing | null>(null);

  useEffect(() => {
    const raw = participants.trim();
    if (!raw) {
      setBriefing(null);
      return;
    }
    const ctrl = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const res = await api.post<BriefingResponse>("/api/recording/briefing", { participants: raw }, { signal: ctrl.signal, timeoutMs: null });
        if (!ctrl.signal.aborted) setBriefing(res.briefing);
      } catch {
        if (!ctrl.signal.aborted) setBriefing(null);
      }
    }, 350);
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [participants]);

  return { briefing, setBriefing };
}

function formatGlossaryStatus(res: GlossarySuggestResponse): string {
  if (res.error) return res.error;
  const n = res.terms.length;
  const k = res.people.length;
  const peopleNote = k > 0 ? `; ${plural(k, "participante com ficha", "participantes com ficha")}` : "";
  return `${plural(n, "termo sugerido", "termos sugeridos")} pela IA${peopleNote}`;
}

function refreshBriefingWithIds(
  participants: string,
  personIds: number[],
  signal: AbortSignal,
  setBriefing: React.Dispatch<React.SetStateAction<PreMeetingBriefing | null>>,
) {
  void api
    .post<BriefingResponse>("/api/recording/briefing", { participants, person_ids: personIds }, { signal })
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
  signal: AbortSignal;
  setGlossary: React.Dispatch<React.SetStateAction<string>>;
  setGlossaryCallIds: React.Dispatch<React.SetStateAction<number[]>>;
  setExpectedPeopleIds: React.Dispatch<React.SetStateAction<number[]>>;
  setBriefing: React.Dispatch<React.SetStateAction<PreMeetingBriefing | null>>;
  setGlossaryStatus: (s: string) => void;
}) {
  const res = await api.post<GlossarySuggestResponse>(
    "/api/recording/glossary",
    { title: opts.title, participants: opts.participants, language: opts.language, glossary: opts.glossary },
    { signal: opts.signal, timeoutMs: null },
  );
  if (opts.signal.aborted) return;
  if (res.terms.length > 0) opts.setGlossary((prev) => mergeTerms(res.terms, prev));
  if (res.call_id != null) {
    opts.setGlossaryCallIds((prev) => (prev.includes(res.call_id!) ? prev : [...prev, res.call_id!]));
  }
  if (res.expected_people_ids.length > 0) {
    opts.setExpectedPeopleIds(res.expected_people_ids);
    refreshBriefingWithIds(opts.participants, res.expected_people_ids, opts.signal, opts.setBriefing);
  }
  opts.setGlossaryStatus(formatGlossaryStatus(res));
}

interface GlossarySuggestOpts {
  title: string;
  participants: string;
  language: string;
  glossary: string;
  setGlossary: React.Dispatch<React.SetStateAction<string>>;
  setBriefing: React.Dispatch<React.SetStateAction<PreMeetingBriefing | null>>;
}

export function useGlossarySuggest({ title, participants, language, glossary, setGlossary, setBriefing }: GlossarySuggestOpts) {
  const [glossaryStatus, setGlossaryStatus] = useState("");
  const [glossaryBusy, setGlossaryBusy] = useState(false);
  const [expectedPeopleIds, setExpectedPeopleIds] = useState<number[]>([]);
  const [glossaryCallIds, setGlossaryCallIds] = useState<number[]>([]);
  const glossaryRef = useRef(glossary);
  glossaryRef.current = glossary;

  useEffect(() => {
    const t = title.trim();
    const p = participants.trim();
    if (!t && !p) {
      setGlossaryStatus("");
      setGlossaryBusy(false);
      setExpectedPeopleIds([]);
      return;
    }
    const ctrl = new AbortController();
    const timer = window.setTimeout(async () => {
      setGlossaryBusy(true);
      try {
        await fetchGlossarySuggestion({
          title: t, participants: p, language, glossary: glossaryRef.current, signal: ctrl.signal,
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
  }, [title, participants, language, setBriefing, setGlossary]);

  return { glossaryStatus, glossaryBusy, expectedPeopleIds, glossaryCallIds };
}
