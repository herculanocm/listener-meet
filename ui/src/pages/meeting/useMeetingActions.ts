import { useCallback, useState } from "react";
import { api } from "../../api/client";
import type { ActionProposalItem, ChatMessageRow, MeetingDetail, ScreenSelection } from "../../api/types";
import { formatStamp } from "../../lib/format";

export interface ActionErrorState {
  message: string;
  retry?: () => void;
}

export type ReportActionError = (action: string, err: unknown, retry?: () => void) => void;

export interface RequestGenOptions {
  template?: string;
  include_screen?: boolean;
  screen_selection?: ScreenSelection;
  previewOnly?: boolean;
  reviewAgain?: () => boolean;
  mode?: "now" | "names";
}

function buildGeneratePayload(
  species: "minutes" | "summary", detail: MeetingDetail | null, opts?: RequestGenOptions,
): Record<string, unknown> {
  const defaultMode = detail && detail.status !== "revisada" && detail.pending_voices > 0 ? "names" : "now";
  const mode = opts?.mode ?? defaultMode;
  const payload: Record<string, unknown> = { species, mode };
  if (species === "minutes" && opts?.template) payload.template = opts.template;
  if (typeof opts?.include_screen === "boolean") payload.include_screen = opts.include_screen;
  if (opts?.include_screen && opts.screen_selection) payload.screen_selection = opts.screen_selection;
  return payload;
}

function useMeetingDangerActions(
  meetingId: number, reloadAll: (startedAt?: number) => void,
  flash: (msg: string) => void, onDeleted: () => void,
  run: (label: string, fn: () => Promise<void>, retry: () => void) => Promise<void>,
) {
  const reprocess = useCallback(() => run("reprocessar a reunião", async () => {
    const res = await api.post<{ message: string }>(`/api/meetings/${meetingId}/reprocess`);
    flash(res.message || "Reprocessamento enfileirado");
  }, () => void reprocess()), [flash, meetingId, run]);

  const deleteScreen = useCallback(() => run("apagar a gravação de tela", async () => {
    const startedAt = Date.now();
    await api.del(`/api/meetings/${meetingId}/screen`);
    flash("Gravação de tela removida"); reloadAll(startedAt);
  }, () => void deleteScreen()), [flash, meetingId, reloadAll, run]);

  const runDelete = useCallback(() => run("excluir a reunião", async () => {
    await api.del(`/api/meetings/${meetingId}`); onDeleted();
  }, () => void runDelete()), [meetingId, onDeleted, run]);

  const deleteMeeting = useCallback(async () => {
    await runDelete();
  }, [runDelete]);

  return { reprocess, deleteScreen, deleteMeeting };
}

// Ações de edição e ciclo de vida da reunião com reporte de erro U-220 (F6.7)
export function useMeetingCrudActions(
  meetingId: number, detail: MeetingDetail | null, reloadAll: (startedAt?: number) => void,
  flash: (msg: string) => void, onDeleted: () => void,
  reportError: ReportActionError, clearError: () => void,
) {
  const run = useCallback(async (label: string, fn: () => Promise<void>, retry: () => void) => {
    clearError();
    try { await fn(); }
    catch (e) { reportError(label, e, retry); }
  }, [clearError, reportError]);

  const saveTitle = useCallback(async (nextTitle: string): Promise<boolean> => {
    if (!detail || nextTitle === detail.title) return true;
    clearError();
    try {
      const startedAt = Date.now();
      await api.patch(`/api/meetings/${meetingId}`, { title: nextTitle });
      flash("Título salvo"); reloadAll(startedAt); return true;
    } catch (e) { reportError("salvar o título", e, () => void saveTitle(nextTitle)); return false; }
  }, [clearError, detail, flash, meetingId, reloadAll, reportError]);

  const saveSeries = useCallback((nextSeriesId: number | null) => run("atualizar a série da reunião", async () => {
    const startedAt = Date.now();
    await api.patch(`/api/meetings/${meetingId}`, { series_id: nextSeriesId });
    flash(nextSeriesId != null ? "Série atualizada" : "Série removida");
    reloadAll(startedAt);
  }, () => void saveSeries(nextSeriesId)), [flash, meetingId, reloadAll, run]);

  const saveLanguage = useCallback((nextLang: string) => run("trocar o idioma da reunião", async () => {
    const startedAt = Date.now();
    const undoing = Boolean(detail && nextLang === detail.language && detail.pending_language);
    await api.patch(`/api/meetings/${meetingId}`, { language: nextLang });
    flash(undoing ? "Troca de idioma cancelada" : `Reprocessamento em ${nextLang} na fila`);
    reloadAll(startedAt);
  }, () => void saveLanguage(nextLang)), [detail, flash, meetingId, reloadAll, run]);

  const requestGen = useCallback((species: "minutes" | "summary", opts?: RequestGenOptions) => run(
    species === "minutes" ? "gerar a ata" : "gerar o resumo",
    async () => {
      const startedAt = Date.now();
      const payload = buildGeneratePayload(species, detail, opts);
      const res = await api.post<{ outcome: string; refused?: string }>(`/api/meetings/${meetingId}/generate`, payload);
      flash(res.refused || `Pedido registrado (${res.outcome})`); reloadAll(startedAt);
    }, () => {
      if (opts?.include_screen && opts.reviewAgain?.()) return;
      void requestGen(species, { ...opts, include_screen: false, screen_selection: undefined });
    },
  ), [detail, flash, meetingId, reloadAll, run]);

  const danger = useMeetingDangerActions(meetingId, reloadAll, flash, onDeleted, run);
  return { saveTitle, saveSeries, saveLanguage, requestGen, ...danger };
}

// Ações de interação da reunião: tarefas, propostas, chat e marcadores (F6.7)
export function useMeetingInteractionActions(
  meetingId: number, reloadAll: (startedAt?: number) => void, flash: (msg: string) => void,
  setChatOverride: (msgs: ChatMessageRow[] | null) => void,
  reportError: ReportActionError, clearError: () => void,
) {
  const [chatBusy, setChatBusy] = useState(false);

  const setActionStatus = useCallback(async (id: number, status: "aberta" | "feita" | "descartada") => {
    clearError();
    try { const startedAt = Date.now(); await api.patch(`/api/actions/${id}`, { status }); reloadAll(startedAt); }
    catch (e) { reportError("atualizar a ação", e, () => void setActionStatus(id, status)); }
  }, [clearError, reloadAll, reportError]);

  const acceptProposal = useCallback(async (p: ActionProposalItem) => {
    const startedAt = Date.now();
    await api.post(`/api/meetings/${meetingId}/proposals/${p.action_id}/accept`, { status: p.status });
    flash(p.status === "descartada" ? "Ação anterior marcada como descartada" : "Ação anterior marcada como feita");
    reloadAll(startedAt);
  }, [flash, meetingId, reloadAll]);

  const ignoreProposal = useCallback(async (p: ActionProposalItem) => {
    const startedAt = Date.now();
    await api.post(`/api/meetings/${meetingId}/proposals/${p.action_id}/ignore`, {});
    flash("Sugestão de reconciliação ignorada"); reloadAll(startedAt);
  }, [flash, meetingId, reloadAll]);

  const sendChat = useCallback(async (question: string): Promise<boolean> => {
    clearError(); setChatBusy(true);
    try {
      const res = await api.post<{ messages: ChatMessageRow[]; error?: string }>(`/api/meetings/${meetingId}/chat`, { question });
      setChatOverride(res.messages);
      if (res.error) reportError("responder no chat", res.error);
      return true;
    } catch (e) { reportError("enviar a pergunta", e); return false; }
    finally { setChatBusy(false); }
  }, [clearError, meetingId, reportError, setChatOverride]);

  const addMarker = useCallback(async (tMs: number, note: string): Promise<boolean> => {
    clearError();
    try {
      const startedAt = Date.now();
      await api.post(`/api/meetings/${meetingId}/markers`, { t_ms: tMs, note });
      reloadAll(startedAt); flash(`Marcador salvo em [${formatStamp(tMs)}]`); return true;
    } catch (e) { reportError("salvar o marcador", e, () => void addMarker(tMs, note)); return false; }
  }, [clearError, flash, meetingId, reloadAll, reportError]);

  return { chatBusy, setActionStatus, acceptProposal, ignoreProposal, sendChat, addMarker };
}
