import { useCallback, useEffect, useRef, useState } from "react";
import { api, authMediaUrl, onEvent } from "../../api/client";
import type { PersonItem, UnknownVoiceGroup, VoiceHealthResponse } from "../../api/types";
import { playAudioClip } from "../../lib/audioOutput";
import { plural } from "../../lib/format";
import { invalidate, useResource } from "../../lib/useResource";

export interface PersonFormState {
  name: string;
  nickname: string;
  role: string;
  company: string;
  email: string;
}

export const EMPTY_PERSON_FORM: PersonFormState = { name: "", nickname: "", role: "", company: "", email: "" };

function errMsg(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

function usePeopleEventSync(): void {
  useEffect(() => {
    const offPeople = onEvent("people.changed", () => invalidate("people:"));
    const offResync = onEvent("resync", () => invalidate("people:"));
    return () => {
      offPeople();
      offResync();
    };
  }, []);
}

function useVoiceClipPlayer(onError: (msg: string) => void) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => audioRef.current?.pause(), []);

  return useCallback(async (meetingId: number, clusterId: number) => {
    onError("");
    try {
      const url = await authMediaUrl(`/api/meetings/${meetingId}/review/sample/${clusterId}`);
      await playAudioClip(audioRef, url);
    } catch {
      onError("Não foi possível reproduzir a amostra de voz.");
    }
  }, [onError]);
}

// Estado e operações da seção Pessoas & Vozes com busca preguiçosa de desconhecidas (F6.3, 1J.1, U-213)
export function usePeopleData(initialPeople: PersonItem[], onChanged: () => void) {
  const [tab, setTab] = useState<"profiles" | "unknown">("profiles");
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<PersonItem | null>(null);
  const [mergeSource, setMergeSource] = useState<PersonItem | null>(null);
  const [mergeTargetId, setMergeTargetId] = useState("");
  const [splitTarget, setSplitTarget] = useState<PersonItem | null>(null);
  const [enrollTarget, setEnrollTarget] = useState<PersonItem | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<PersonItem | null>(null);
  const [retroOpen, setRetroOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const [actionError, setActionError] = useState("");
  const [form, setForm] = useState<PersonFormState>(EMPTY_PERSON_FORM);

  usePeopleEventSync();
  const playClip = useVoiceClipPlayer(setActionError);
  const peopleRes = useResource<{ people: PersonItem[] }>("people:list", (signal) => api.get<{ people: PersonItem[] }>("/api/people", { signal }));
  const healthRes = useResource<VoiceHealthResponse>("people:health", (signal) => api.get<VoiceHealthResponse>("/api/people/voice-health", { signal }));
  // 1J.1: só busca /api/people/unknown quando a aba "Vozes desconhecidas" está aberta
  const unknownRes = useResource<{ groups: UnknownVoiceGroup[] }>(
    tab === "unknown" ? "people:unknown" : null,
    (signal) => api.get<{ groups: UnknownVoiceGroup[] }>("/api/people/unknown", { signal }),
  );
  const notifyMutation = useCallback(() => { invalidate("people:"); onChanged(); }, [onChanged]);

  return {
    tab, setTab, query, setQuery, adding, setAdding, editing, setEditing, mergeSource, setMergeSource,
    mergeTargetId, setMergeTargetId, splitTarget, setSplitTarget, enrollTarget, setEnrollTarget,
    deleteTarget, setDeleteTarget, retroOpen, setRetroOpen, notice, setNotice, actionError, setActionError,
    form, setForm, people: peopleRes.data?.people ?? initialPeople, healthCounts: healthRes.data?.counts_by_person ?? {},
    peopleLoading: peopleRes.loading, peopleError: peopleRes.error, reloadPeople: peopleRes.reload,
    unknownGroups: unknownRes.data?.groups ?? [], unknownLoaded: unknownRes.data !== undefined,
    unknownLoading: unknownRes.loading, unknownError: unknownRes.error, reloadUnknown: unknownRes.reload,
    playClip, notifyMutation,
  };
}

export async function submitPersonForm(
  form: PersonFormState,
  editing: PersonItem | null,
  onSuccess: () => void,
  onError: (msg: string) => void,
): Promise<void> {
  if (!form.name.trim()) return;
  onError("");
  const payload: PersonFormState = { ...form, nickname: form.nickname.trim() };
  try {
    if (editing) await api.patch(`/api/people/${editing.id}`, payload);
    else await api.post("/api/people", payload);
    onSuccess();
  } catch (e) {
    onError(errMsg(e, "Erro ao salvar pessoa"));
  }
}

export async function runDeletePerson(
  person: PersonItem,
  keepNames: boolean,
  onSuccess: (msg: string) => void,
  onError: (msg: string) => void,
): Promise<void> {
  onError("");
  try {
    await api.del(`/api/people/${person.id}${keepNames ? "?keep_names=1" : ""}`);
    onSuccess(keepNames ? `Perfil de voz de ${person.name} removido (nomes mantidos).` : `${person.name} apagado(a) das reuniões.`);
  } catch (e) {
    onError(errMsg(e, "Erro ao apagar pessoa"));
  }
}

export async function runMergePerson(
  source: PersonItem,
  targetId: string,
  onSuccess: (msg: string) => void,
  onError: (msg: string) => void,
): Promise<void> {
  if (!targetId) return;
  onError("");
  try {
    await api.post("/api/people/merge", { source_id: source.id, target_id: Number(targetId) });
    onSuccess(`Perfil de ${source.name} mesclado.`);
  } catch (e) {
    onError(errMsg(e, "Erro ao mesclar perfis"));
  }
}

export async function runAssignUnknownGroup(
  group: UnknownVoiceGroup,
  personId: number,
  onSuccess: (msg: string) => void,
  onError: (msg: string) => void,
): Promise<void> {
  onError("");
  try {
    for (const c of group.clusters) {
      await api.post(`/api/meetings/${c.meeting_id}/review/confirm`, { cluster_id: c.cluster_id, person_id: personId });
    }
    onSuccess(`${plural(group.clusters.length, "ocorrência atribuída", "ocorrências atribuídas")}.`);
  } catch (e) {
    onError(errMsg(e, "Erro ao atribuir grupo de voz"));
  }
}
