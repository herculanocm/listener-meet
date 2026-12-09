import { useCallback, useState } from "react";
import { api } from "../../api/client";
import type { MeetingBulkAction, MeetingBulkResponse, MeetingItem } from "../../api/types";
import { formatActionError } from "../../lib/actionError";
import { plural } from "../../lib/format";
import { invalidate } from "../../lib/useResource";

export type ConfirmTarget = {
  kind: "delete" | "delete_screen";
  meetings: MeetingItem[];
  single: boolean;
};

export interface BulkNotice {
  tone: "info" | "warning";
  message: string;
}

export interface BulkActionError {
  message: string;
  retry?: () => void;
}

function bulkActionLabel(action: MeetingBulkAction): string {
  if (action === "delete") return "excluir as reuniões";
  if (action === "delete_screen") return "apagar as gravações de tela";
  if (action === "reprocess") return "reprocessar as reuniões";
  return "atualizar a série das reuniões";
}

function summarizeBulkResult(action: MeetingBulkAction, res: MeetingBulkResponse): BulkNotice {
  const firstFail = res.results.find((r) => !r.ok)?.message;
  const verbs: Record<MeetingBulkAction, [string, string]> = {
    delete: ["reunião excluída", "reuniões excluídas"],
    set_series: ["reunião atualizada na série", "reuniões atualizadas na série"],
    reprocess: ["reunião enfileirada para reprocessar", "reuniões enfileiradas para reprocessar"],
    delete_screen: ["gravação de tela apagada", "gravações de tela apagadas"],
  };
  const okText = plural(res.succeeded, verbs[action][0], verbs[action][1]);
  if (res.failed === 0) return { tone: "info", message: `${okText}.${action === "delete" ? " Perfis de voz mantidos." : ""}` };
  const failText = plural(res.failed, "falhou", "falharam");
  return { tone: "warning", message: `${res.succeeded > 0 ? `${okText} · ` : ""}${failText}${firstFail ? `: ${firstFail}` : "."}` };
}

async function submitBulkRequest(action: MeetingBulkAction, ids: number[], seriesId?: number | null): Promise<MeetingBulkResponse> {
  const payload: Record<string, unknown> = { action, meeting_ids: ids };
  if (action === "set_series") payload.series_id = seriesId ?? null;
  return api.post<MeetingBulkResponse>("/api/meetings/bulk", payload);
}

function useBulkRunners(
  onRefresh: () => void,
  clearSelection: () => void,
  retainFailedIds: (ids: number[]) => void,
  setConfirmTarget: (t: ConfirmTarget | null) => void,
  setBusy: (b: boolean) => void,
  setModalError: (m: string | null) => void,
  setNotice: (n: BulkNotice | null) => void,
  setActionError: (e: BulkActionError | null) => void,
) {
  const finishMutation = useCallback(() => {
    invalidate("meetings:"); invalidate("actions"); invalidate("queue"); onRefresh();
  }, [onRefresh]);

  const executeSingleDelete = useCallback(async (meeting: MeetingItem) => {
    setBusy(true); setModalError(null); setActionError(null);
    try {
      await api.del(`/api/meetings/${meeting.id}`);
      setConfirmTarget(null); setNotice({ tone: "info", message: "Reunião excluída. Perfis de voz mantidos." });
      finishMutation();
    } catch (e) { setModalError(formatActionError("excluir a reunião", e)); }
    finally { setBusy(false); }
  }, [finishMutation, setActionError, setBusy, setConfirmTarget, setModalError, setNotice]);

  const executeBulk = useCallback(async (
    action: MeetingBulkAction, meetings: MeetingItem[], seriesId?: number | null, fromModal = false,
  ) => {
    const ids = meetings.map((m) => m.id);
    if (ids.length === 0) return;
    setBusy(true); setModalError(null); setActionError(null);
    try {
      const res = await submitBulkRequest(action, ids, seriesId);
      setConfirmTarget(null); setNotice(summarizeBulkResult(action, res));
      const failedIds = res.results.filter((r) => !r.ok).map((r) => r.meeting_id);
      if (failedIds.length > 0) retainFailedIds(failedIds);
      else clearSelection();
      finishMutation();
    } catch (e) {
      const msg = formatActionError(bulkActionLabel(action), e);
      if (fromModal) setModalError(msg);
      else setActionError({ message: msg, retry: () => void executeBulk(action, meetings, seriesId, false) });
    } finally { setBusy(false); }
  }, [clearSelection, finishMutation, retainFailedIds, setActionError, setBusy, setConfirmTarget, setModalError, setNotice]);

  return { executeSingleDelete, executeBulk };
}

// Execução de exclusão rápida e ações em massa com tratamento U-220 e retenção de falhas parciais (F6.15)
export function useMeetingsBulkActions(
  onRefresh: () => void,
  clearSelection: () => void,
  retainFailedIds: (ids: number[]) => void,
) {
  const [confirmTarget, setConfirmTarget] = useState<ConfirmTarget | null>(null);
  const [busy, setBusy] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const [notice, setNotice] = useState<BulkNotice | null>(null);
  const [actionError, setActionError] = useState<BulkActionError | null>(null);
  const { executeSingleDelete, executeBulk } = useBulkRunners(
    onRefresh, clearSelection, retainFailedIds, setConfirmTarget, setBusy, setModalError, setNotice, setActionError,
  );

  const confirmModal = useCallback(() => {
    if (!confirmTarget) return;
    if (confirmTarget.kind === "delete" && confirmTarget.single) void executeSingleDelete(confirmTarget.meetings[0]);
    else void executeBulk(confirmTarget.kind, confirmTarget.meetings, undefined, true);
  }, [confirmTarget, executeBulk, executeSingleDelete]);

  const openDeleteConfirm = useCallback((meetings: MeetingItem[], single: boolean) => {
    if (meetings.length === 0) return;
    setModalError(null); setConfirmTarget({ kind: "delete", meetings, single });
  }, []);

  const openDeleteScreenConfirm = useCallback((meetings: MeetingItem[]) => {
    const withScreen = meetings.filter((m) => m.has_screen);
    if (withScreen.length === 0) return;
    setModalError(null); setConfirmTarget({ kind: "delete_screen", meetings: withScreen, single: false });
  }, []);

  const closeConfirm = useCallback(() => {
    if (!busy) { setModalError(null); setConfirmTarget(null); }
  }, [busy]);

  return {
    confirmTarget, busy, modalError, notice, setNotice, actionError,
    clearActionError: () => setActionError(null),
    openDeleteConfirm, openDeleteScreenConfirm, closeConfirm, confirmModal, executeBulk,
  };
}
