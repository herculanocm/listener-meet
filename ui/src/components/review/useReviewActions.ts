import { useCallback, useEffect, useRef, useState } from "react";
import { api, authMediaUrl, NO_TIMEOUT } from "../../api/client";
import type { PersonItem, ReviewVoiceItem } from "../../api/types";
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

// Ações de API e reprodução de amostra da revisão inline (F6.3, 1G, U-213)
export function useReviewActions(
  meetingId: number, current: ReviewVoiceItem | null, editForm: EditPersonForm,
  onUpdated: () => void, onClose: () => void, resetPanels: () => void,
) {
  const { busy, error, setError, runAction } = useReviewRunner();
  const audioRef = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => audioRef.current?.pause(), []);

  const playSample = useCallback((clusterId: number) => {
    void authMediaUrl(`/api/meetings/${meetingId}/review/sample/${clusterId}`).then((url) => {
      if (!audioRef.current) audioRef.current = new Audio();
      audioRef.current.pause(); audioRef.current.src = url; return audioRef.current.play();
    }).catch((e) => setError(e instanceof Error ? e.message : "Não foi possível reproduzir o trecho"));
  }, [meetingId, setError]);

  const confirm = useCallback((payload: Record<string, unknown>) => runAction(async () => {
    await api.post(`/api/meetings/${meetingId}/review/confirm`, payload);
    resetPanels(); onUpdated();
  }, "Falha ao confirmar voz"), [meetingId, onUpdated, resetPanels, runAction]);

  const ignoreVoice = useCallback((clusterId: number) => runAction(async () => {
    await api.post(`/api/meetings/${meetingId}/review/ignore`, { cluster_id: clusterId });
    resetPanels(); onUpdated();
  }, "Falha ao ignorar voz"), [meetingId, onUpdated, resetPanels, runAction]);

  const mergeVoice = useCallback((intoClusterId: number) => {
    if (!current) return;
    void runAction(async () => {
      await api.post(`/api/meetings/${meetingId}/review/merge`, { cluster_id: current.cluster_id, into_cluster_id: intoClusterId });
      resetPanels(); onUpdated();
    }, "Falha ao mesclar vozes");
  }, [current, meetingId, onUpdated, resetPanels, runAction]);

  const saveEditedPerson = useCallback(() => {
    if (!current?.person_id || !editForm.name.trim()) return;
    void runAction(async () => {
      await api.patch(`/api/people/${current.person_id}`, { name: editForm.name.trim(), role: editForm.role.trim(), company: editForm.company.trim() });
      resetPanels(); onUpdated();
    }, "Falha ao salvar pessoa");
  }, [current, editForm, onUpdated, resetPanels, runAction]);

  const finishAll = useCallback(() => void runAction(async () => {
    await api.post(`/api/meetings/${meetingId}/review/finish`, undefined, NO_TIMEOUT); onUpdated(); onClose();
  }, "Falha ao concluir revisão"), [meetingId, onClose, onUpdated, runAction]);

  return { busy, error, playSample, confirm, ignoreVoice, mergeVoice, saveEditedPerson, finishAll };
}

export function buildEditPersonSeed(current: ReviewVoiceItem | null, people: PersonItem[]): EditPersonForm {
  if (!current?.person_id) return { name: "", role: "", company: "" };
  const person = people.find((p) => p.id === current.person_id);
  return person
    ? { name: person.name, role: person.role || "", company: person.company || "" }
    : { name: current.person_name || "", role: "", company: "" };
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
