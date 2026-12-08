import { useCallback, useEffect, useRef, useState } from "react";
import { api, authMediaUrl } from "../../api/client";
import type { PersonItem, ReviewVoiceItem } from "../../api/types";
import { playAudioClip } from "../../lib/audioOutput";
import type { EditPersonForm, ReviewSubPanel } from "./types";

export function useReviewShortcutListener(
  active: boolean,
  handler: (e: KeyboardEvent) => void,
) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => ref.current(e);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);
}

function useReviewRunner() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const runAction = useCallback(async (fn: () => Promise<void>, fallbackMsg: string) => {
    setBusy(true); setError("");
    try { await fn(); }
    catch (e) { setError(e instanceof Error ? e.message : fallbackMsg); }
    finally { setBusy(false); }
  }, []);
  return { busy, error, setError, runAction };
}

function useVoiceSamplePlayer(meetingId: number, setError: (msg: string) => void) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => audioRef.current?.pause(), []);

  return useCallback((clusterId: number) => {
    void authMediaUrl(`/api/meetings/${meetingId}/review/sample/${clusterId}`)
      .then((url) => playAudioClip(audioRef, url))
      .catch((e) => setError(e instanceof Error ? e.message : "Não foi possível reproduzir o trecho"));
  }, [meetingId, setError]);
}

function buildEditPersonPayload(form: EditPersonForm): EditPersonForm {
  return {
    name: form.name.trim(),
    nickname: form.nickname.trim(),
    role: form.role.trim(),
    company: form.company.trim(),
  };
}

// Ações de API e reprodução de amostra da revisão inline (F6.3, 1G, U-213, F6.14)
export function useReviewActions(
  meetingId: number, current: ReviewVoiceItem | null, editForm: EditPersonForm,
  onUpdated: (startedAt?: number) => void, onClose: () => void, resetPanels: () => void,
  onMarkAdvance?: () => void,
) {
  const { busy, error, setError, runAction } = useReviewRunner();
  const playSample = useVoiceSamplePlayer(meetingId, setError);

  const confirm = useCallback((payload: Record<string, unknown>) => runAction(async () => {
    const startedAt = Date.now();
    await api.post(`/api/meetings/${meetingId}/review/confirm`, payload);
    resetPanels(); onMarkAdvance?.(); onUpdated(startedAt);
  }, "Falha ao confirmar voz"), [meetingId, onMarkAdvance, onUpdated, resetPanels, runAction]);

  const ignoreVoice = useCallback((clusterId: number) => runAction(async () => {
    const startedAt = Date.now();
    await api.post(`/api/meetings/${meetingId}/review/ignore`, { cluster_id: clusterId });
    resetPanels(); onMarkAdvance?.(); onUpdated(startedAt);
  }, "Falha ao ignorar voz"), [meetingId, onMarkAdvance, onUpdated, resetPanels, runAction]);

  const mergeVoice = useCallback((intoClusterId: number) => {
    if (!current) return;
    void runAction(async () => {
      const startedAt = Date.now();
      await api.post(`/api/meetings/${meetingId}/review/merge`, { cluster_id: current.cluster_id, into_cluster_id: intoClusterId });
      resetPanels(); onMarkAdvance?.(); onUpdated(startedAt);
    }, "Falha ao mesclar vozes");
  }, [current, meetingId, onMarkAdvance, onUpdated, resetPanels, runAction]);

  const saveEditedPerson = useCallback(() => {
    if (!current?.person_id || !editForm.name.trim()) return;
    void runAction(async () => {
      const startedAt = Date.now();
      await api.patch(`/api/people/${current.person_id}`, buildEditPersonPayload(editForm));
      resetPanels(); onUpdated(startedAt);
    }, "Falha ao salvar pessoa");
  }, [current, editForm, onUpdated, resetPanels, runAction]);

  const finishAll = useCallback(() => void runAction(async () => {
    const startedAt = Date.now();
    await api.post(`/api/meetings/${meetingId}/review/finish`); onUpdated(startedAt); onClose();
  }, "Falha ao concluir revisão"), [meetingId, onClose, onUpdated, runAction]);

  return { busy, error, playSample, confirm, ignoreVoice, mergeVoice, saveEditedPerson, finishAll };
}

export function buildEditPersonSeed(current: ReviewVoiceItem | null, people: PersonItem[]): EditPersonForm {
  if (!current?.person_id) return { name: "", nickname: "", role: "", company: "" };
  const person = people.find((p) => p.id === current.person_id);
  return person
    ? { name: person.name, nickname: person.nickname || "", role: person.role || "", company: person.company || "" }
    : { name: current.person_name || "", nickname: "", role: "", company: "" };
}

export function pickInitialSubPanel(
  panel: Exclude<ReviewSubPanel, null>,
  current: ReviewVoiceItem | null,
  mergeCandidates: ReviewVoiceItem[],
  people: PersonItem[],
  setMergeTargetId: (id: string) => void,
  setEditForm: (f: EditPersonForm) => void,
) {
  if (panel === "merge") setMergeTargetId(mergeCandidates[0] ? String(mergeCandidates[0].cluster_id) : "");
  if (panel === "edit") setEditForm(buildEditPersonSeed(current, people));
}
