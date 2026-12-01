import { useCallback, useEffect, useRef, useState } from "react";
import { api, NO_TIMEOUT } from "../../api/client";
import type { ActionProposalItem, ChatMessageRow, MeetingDetail, PersonItem } from "../../api/types";
import { EnrollRangeModal } from "../../components/EnrollRangeModal";
import { InlineReviewPanel } from "../../components/InlineReviewPanel";
import { PlayerDock } from "../../components/PlayerDock";
import { SplitPane } from "../../components/Primitives";
import { formatStamp } from "../../lib/format";
import { MeetingChatTab, MeetingMarkersTab, MeetingStateView, RightTabHeader } from "./MeetingAuxTabs";
import { MeetingDocPanel } from "./MeetingDocPanel";
import { MeetingHeader } from "./MeetingHeader";
import { playerTimeStore } from "./playerTimeStore";
import { type EnrollDraft, TranscriptPanel } from "./TranscriptPanel";
import { useMeetingData } from "./useMeetingData";

export interface MeetingDetailViewProps {
  meetingId: number;
  people: PersonItem[];
  playbackRate: number;
  onChangeRate: (r: number) => void;
  onBack: () => void;
  onDeleted: () => void;
  initialSeekMs?: number | null;
}

function useContainerCompact(ref: React.RefObject<HTMLDivElement | null>, thresholdPx: number): boolean {
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width ?? 0;
      if (w > 0) setCompact(w < thresholdPx);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref, thresholdPx]);
  return compact;
}

function useMinutesEditor(meetingId: number, serverText: string) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(serverText);
  const dirtyRef = useRef(false);

  useEffect(() => { dirtyRef.current = false; setEditing(false); setDraft(serverText); }, [meetingId]);
  useEffect(() => { if (!editing && !dirtyRef.current) setDraft(serverText); }, [editing, serverText]);

  return {
    editing, draft,
    startEdit: useCallback(() => { dirtyRef.current = false; setDraft(serverText); setEditing(true); }, [serverText]),
    cancelEdit: useCallback(() => { dirtyRef.current = false; setDraft(serverText); setEditing(false); }, [serverText]),
    changeDraft: useCallback((next: string) => { dirtyRef.current = true; setDraft(next); }, []),
    markSaved: useCallback(() => { dirtyRef.current = false; setEditing(false); }, []),
  };
}

function useMeetingCrudActions(
  meetingId: number, detail: MeetingDetail | null, reloadAll: () => void,
  flash: (msg: string) => void, onDeleted: () => void,
) {
  const saveTitle = useCallback(async (nextTitle: string) => {
    if (!detail || nextTitle === detail.title) return;
    await api.patch(`/api/meetings/${meetingId}`, { title: nextTitle });
    flash("Título salvo");
    reloadAll();
  }, [detail, flash, meetingId, reloadAll]);

  const requestGen = useCallback(async (species: "minutes" | "summary") => {
    const mode = detail && detail.pending_voices > 0 ? "names" : "now";
    const res = await api.post<{ outcome: string; refused?: string }>(`/api/meetings/${meetingId}/generate`, { species, mode });
    flash(res.refused || `Pedido registrado (${res.outcome})`);
    reloadAll();
  }, [detail, flash, meetingId, reloadAll]);

  const reprocess = useCallback(async () => {
    const res = await api.post<{ message: string }>(`/api/meetings/${meetingId}/reprocess`);
    flash(res.message || "Reprocessamento enfileirado");
  }, [flash, meetingId]);

  const deleteScreen = useCallback(async () => {
    await api.del(`/api/meetings/${meetingId}/screen`, NO_TIMEOUT);
    flash("Gravação de tela removida");
    reloadAll();
  }, [flash, meetingId, reloadAll]);

  const deleteMeeting = useCallback(async () => {
    if (!detail || !window.confirm(`Excluir permanentemente “${detail.title}”? Perfis de voz serão mantidos.`)) return;
    await api.del(`/api/meetings/${meetingId}`, NO_TIMEOUT);
    onDeleted();
  }, [detail, meetingId, onDeleted]);

  return { saveTitle, requestGen, reprocess, deleteScreen, deleteMeeting };
}

function useMeetingInteractionActions(
  meetingId: number, reloadAll: () => void, flash: (msg: string) => void,
  setChatOverride: (msgs: ChatMessageRow[] | null) => void,
) {
  const [chatBusy, setChatBusy] = useState(false);

  const setActionStatus = useCallback(async (id: number, status: "aberta" | "feita" | "descartada") => {
    await api.patch(`/api/actions/${id}`, { status });
    reloadAll();
  }, [reloadAll]);

  const acceptProposal = useCallback(async (p: ActionProposalItem) => {
    await api.post(`/api/meetings/${meetingId}/proposals/${p.action_id}/accept`, { status: p.status });
    flash(p.status === "descartada" ? "Ação anterior marcada como descartada" : "Ação anterior marcada como feita");
    reloadAll();
  }, [flash, meetingId, reloadAll]);

  const ignoreProposal = useCallback(async (p: ActionProposalItem) => {
    await api.post(`/api/meetings/${meetingId}/proposals/${p.action_id}/ignore`, {});
    flash("Sugestão de reconciliação ignorada");
    reloadAll();
  }, [flash, meetingId, reloadAll]);

  const sendChat = useCallback(async (question: string): Promise<boolean> => {
    setChatBusy(true);
    try {
      const res = await api.post<{ messages: ChatMessageRow[]; error?: string }>(`/api/meetings/${meetingId}/chat`, { question }, NO_TIMEOUT);
      setChatOverride(res.messages);
      if (res.error) flash(res.error);
      return true;
    } catch (e) {
      flash(e instanceof Error ? e.message : "Erro ao enviar pergunta");
      return false;
    } finally { setChatBusy(false); }
  }, [flash, meetingId, setChatOverride]);

  const addMarker = useCallback(async (tMs: number, note: string) => {
    await api.post(`/api/meetings/${meetingId}/markers`, { t_ms: tMs, note });
    reloadAll();
    flash(`Marcador salvo em [${formatStamp(tMs)}]`);
  }, [flash, meetingId, reloadAll]);

  return { chatBusy, setActionStatus, acceptProposal, ignoreProposal, sendChat, addMarker };
}

function MeetingWorkspaceBody(props: {
  isCompact: boolean; splitRatio: number; onSplitChange: (next: number) => void;
  leftPane: React.ReactNode; rightPane: React.ReactNode;
}) {
  if (props.isCompact) {
    return (
      <div className="flex min-h-0 flex-1 flex-col divide-y divide-[var(--border)] overflow-y-auto">
        <div className="min-h-64">{props.leftPane}</div>
        <div className="min-h-64">{props.rightPane}</div>
      </div>
    );
  }
  return <SplitPane ratio={props.splitRatio} min={0.35} max={0.75} onChange={props.onSplitChange} left={props.leftPane} right={props.rightPane} />;
}

function MeetingRightPane(props: {
  rightTab: "transcript" | "chat" | "markers"; transcriptMode: "revised" | "original";
  data: ReturnType<typeof useMeetingData>; chatBusy: boolean;
  onTabChange: (tab: "transcript" | "chat" | "markers") => void; onToggleMode: () => void;
  onSendChat: (q: string) => Promise<boolean>; onAddMarker: (tMs: number, note: string) => Promise<void>;
  onSeek: (ms: number) => void; onEnroll: (draft: EnrollDraft) => void;
}) {
  return (
    <aside className="flex h-full min-h-0 flex-col bg-[var(--bg-app)]">
      <RightTabHeader
        rightTab={props.rightTab} markersCount={props.data.detail?.markers.length ?? 0}
        hasRevised={props.data.hasRevised} transcriptMode={props.transcriptMode}
        onTabChange={props.onTabChange} onToggleMode={props.onToggleMode}
      />
      {props.rightTab === "transcript" && (
        <TranscriptPanel
          transcript={props.data.transcript} speakerColors={props.data.speakerColors}
          loading={props.data.transcriptLoading} error={props.data.transcriptError}
          onRetry={props.data.reloadTranscript} onSeek={props.onSeek} onEnroll={props.onEnroll}
        />
      )}
      {props.rightTab === "chat" && (
        <MeetingChatTab chat={props.data.chat} chatBusy={props.chatBusy} onSendChat={props.onSendChat} onSeek={props.onSeek} />
      )}
      {props.rightTab === "markers" && props.data.detail && (
        <MeetingMarkersTab markers={props.data.detail.markers} onAddMarker={props.onAddMarker} onSeek={props.onSeek} />
      )}
    </aside>
  );
}

function useFlashToast(meetingId: number) {
  const [toast, setToast] = useState("");
  const timerRef = useRef<number | null>(null);
  useEffect(() => () => {
    playerTimeStore.reset();
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
  }, [meetingId]);

  const flash = useCallback((msg: string) => {
    setToast(msg);
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => setToast(""), 3200);
  }, []);
  return { toast, flash };
}

function MeetingLoadedModals({
  meetingId, detail, people, reviewOpen, reviewItems, enrollDraft, onReload, onCloseReview, onCloseEnroll, onFlash,
}: {
  meetingId: number; detail: MeetingDetail; people: PersonItem[]; reviewOpen: boolean;
  reviewItems: ReturnType<typeof useMeetingData>["reviewItems"]; enrollDraft: EnrollDraft | null;
  onReload: () => void; onCloseReview: () => void; onCloseEnroll: () => void; onFlash: (m: string) => void;
}) {
  return (
    <>
      {reviewOpen && <InlineReviewPanel meetingId={meetingId} items={reviewItems} people={people} onUpdated={onReload} onClose={onCloseReview} />}
      {enrollDraft && (
        <EnrollRangeModal
          people={people} fixedMeeting={{ id: meetingId, title: detail.title, duration_ms: detail.duration_ms }}
          initialStartSec={enrollDraft.startSec} initialEndSec={enrollDraft.endSec} initialChannel={enrollDraft.channel}
          onClose={onCloseEnroll} onEnqueued={(msg) => { onCloseEnroll(); onFlash(msg); }}
        />
      )}
    </>
  );
}

interface MeetingLoadedShellProps {
  rootRef: React.RefObject<HTMLDivElement | null>; meetingId: number; people: PersonItem[]; playbackRate: number;
  onChangeRate: (r: number) => void; onBack: () => void; isCompact: boolean; toast: string; flash: (msg: string) => void;
  transcriptMode: "revised" | "original"; onToggleTranscriptMode: () => void;
  data: ReturnType<typeof useMeetingData>; minutes: ReturnType<typeof useMinutesEditor>;
  crud: ReturnType<typeof useMeetingCrudActions>; inter: ReturnType<typeof useMeetingInteractionActions>;
  seekTarget: { ms: number | null; nonce: number }; seek: (ms: number) => void;
  saveMinutes: () => Promise<void>; kickQueue: () => Promise<void>;
}

function MeetingLoadedShell(p: MeetingLoadedShellProps) {
  const [leftTab, setLeftTab] = useState<"doc" | "timeline" | "suggestions">("doc");
  const [rightTab, setRightTab] = useState<"transcript" | "chat" | "markers">("transcript");
  const [reviewOpen, setReviewOpen] = useState(false);
  const [enrollDraft, setEnrollDraft] = useState<EnrollDraft | null>(null);
  const detail = p.data.detail!;

  return (
    <div ref={p.rootRef} className="flex h-full min-w-0 flex-col overflow-hidden">
      <MeetingHeader
        meetingId={p.meetingId} detail={detail} isCompact={p.isCompact} reviewOpen={reviewOpen} toast={p.toast}
        onBack={p.onBack} onToggleReview={() => setReviewOpen((v) => !v)} onOpenReview={() => setReviewOpen(true)}
        onFlash={p.flash} onSaveTitle={p.crud.saveTitle}
        onOpenEnroll={(startSec) => setEnrollDraft({ startSec, endSec: startSec + 5, channel: "R" })}
        onReprocess={() => void p.crud.reprocess()} onDeleteScreen={() => void p.crud.deleteScreen()} onDeleteMeeting={() => void p.crud.deleteMeeting()}
      />
      <MeetingLoadedModals
        meetingId={p.meetingId} detail={detail} people={p.people} reviewOpen={reviewOpen} reviewItems={p.data.reviewItems}
        enrollDraft={enrollDraft} onReload={p.data.reloadAll} onCloseReview={() => setReviewOpen(false)}
        onCloseEnroll={() => setEnrollDraft(null)} onFlash={p.flash}
      />
      <MeetingWorkspaceBody
        isCompact={p.isCompact} splitRatio={p.data.splitRatio} onSplitChange={p.data.onSplitChange}
        leftPane={
          <MeetingDocPanel
            leftTab={leftTab} onTabChange={setLeftTab} detail={detail} transcriptCount={p.data.transcript.length}
            timeline={p.data.timeline} speakerColors={p.data.speakerColors} suggestions={p.data.suggestions}
            editingMinutes={p.minutes.editing} minutesDraft={p.minutes.draft} onStartEdit={p.minutes.startEdit}
            onCancelEdit={p.minutes.cancelEdit} onChangeMinutesDraft={p.minutes.changeDraft} onSaveMinutes={() => void p.saveMinutes()}
            onRequestGen={(sp) => void p.crud.requestGen(sp)} onKickQueue={() => void p.kickQueue()} onAcceptProposal={p.inter.acceptProposal}
            onIgnoreProposal={p.inter.ignoreProposal} onSetActionStatus={(id, st) => void p.inter.setActionStatus(id, st)} onSeek={p.seek}
          />
        }
        rightPane={
          <MeetingRightPane
            rightTab={rightTab} transcriptMode={p.transcriptMode} data={p.data} chatBusy={p.inter.chatBusy}
            onTabChange={setRightTab} onToggleMode={p.onToggleTranscriptMode} onSendChat={p.inter.sendChat}
            onAddMarker={p.inter.addMarker} onSeek={p.seek} onEnroll={setEnrollDraft}
          />
        }
      />
      <PlayerDock
        meetingId={p.meetingId} durationMs={detail.duration_ms || 0} seekToMs={p.seekTarget.ms} seekNonce={p.seekTarget.nonce}
        playbackRate={p.playbackRate} onChangeRate={p.onChangeRate} shortcutsEnabled={!reviewOpen && !p.minutes.editing && !enrollDraft}
      />
    </div>
  );
}

// Visão principal da reunião aberta com SplitPane persistente e player desacoplado (F6.3, 1F.1–1F.5)
export function MeetingDetailContent(props: MeetingDetailViewProps) {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const isCompact = useContainerCompact(rootRef, 760);
  const { toast, flash } = useFlashToast(props.meetingId);
  const [transcriptMode, setTranscriptMode] = useState<"revised" | "original">("revised");
  const [seekTarget, setSeekTarget] = useState<{ ms: number | null; nonce: number }>({
    ms: props.initialSeekMs ?? null, nonce: props.initialSeekMs != null ? 1 : 0,
  });
  const data = useMeetingData(props.meetingId, transcriptMode);
  const minutes = useMinutesEditor(props.meetingId, data.detail?.summaries.minutes?.text || "");
  const crud = useMeetingCrudActions(props.meetingId, data.detail, data.reloadAll, flash, props.onDeleted);
  const inter = useMeetingInteractionActions(props.meetingId, data.reloadAll, flash, data.setChatOverride);
  const seek = useCallback((ms: number) => setSeekTarget((prev) => ({ ms, nonce: prev.nonce + 1 })), []);
  const reloadAll = data.reloadAll;
  const saveMinutes = useCallback(async () => {
    await api.put(`/api/meetings/${props.meetingId}/summaries/minutes`, { text: minutes.draft });
    minutes.markSaved(); flash("Ata atualizada"); reloadAll();
  }, [flash, minutes, props.meetingId, reloadAll]);
  const kickQueue = useCallback(async () => { await api.post("/api/queue/kick"); flash("Processamento disparado na fila"); }, [flash]);

  if (data.isDeleted) return <MeetingStateView mode="deleted" onRetry={reloadAll} onBack={props.onBack} />;
  if (data.detailError && !data.detail) {
    return <MeetingStateView mode="error" errorMessage={data.detailError.message} onRetry={reloadAll} onBack={props.onBack} />;
  }
  if (!data.detail) return <MeetingStateView mode="loading" onRetry={reloadAll} onBack={props.onBack} />;

  return (
    <MeetingLoadedShell
      rootRef={rootRef} meetingId={props.meetingId} people={props.people} playbackRate={props.playbackRate}
      onChangeRate={props.onChangeRate} onBack={props.onBack} isCompact={isCompact} toast={toast} flash={flash}
      transcriptMode={transcriptMode} onToggleTranscriptMode={() => setTranscriptMode((m) => (m === "revised" ? "original" : "revised"))}
      data={data} minutes={minutes} crud={crud} inter={inter}
      seekTarget={seekTarget} seek={seek} saveMinutes={saveMinutes} kickQueue={kickQueue}
    />
  );
}
