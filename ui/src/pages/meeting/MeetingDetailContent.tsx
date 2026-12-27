import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client";
import type { MeetingDetail, PersonItem, SeriesItem } from "../../api/types";
import { EnrollRangeModal } from "../../components/EnrollRangeModal";
import { ConfirmActionModal } from "../../components/ConfirmActionModal";
import { InlineReviewPanel } from "../../components/InlineReviewPanel";
import { PlayerDock } from "../../components/PlayerDock";
import { InlineError, SplitPane } from "../../components/Primitives";
import { ShareClipModal } from "../../components/ShareClipModal";
import { formatActionError } from "../../lib/actionError";
import { MeetingChatTab, MeetingMarkersTab, MeetingStateView, RightTabHeader } from "./MeetingAuxTabs";
import { MeetingDocPanel, type MeetingLeftTab } from "./MeetingDocPanel";
import { MinutesReview, useMinutesEditor } from "./MinutesReview";
import { MeetingHeader } from "./MeetingHeader";
import { playerTimeStore } from "./playerTimeStore";
import { type ClipDraft, type EnrollDraft, TranscriptPanel } from "./TranscriptPanel";
import {
  type ActionErrorState, type ReportActionError,
  useMeetingCrudActions, useMeetingInteractionActions,
} from "./useMeetingActions";
import { useMeetingData } from "./useMeetingData";

export interface MeetingDetailViewProps {
  meetingId: number;
  people: PersonItem[];
  series?: SeriesItem[];
  playbackRate: number;
  onChangeRate: (r: number) => void;
  onBack: () => void;
  onDeleted: () => void;
  initialSeekMs?: number | null;
}

function useContainerCompact(el: HTMLDivElement | null, thresholdPx: number): boolean {
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    if (!el) return;
    const sync = (w: number) => { if (w > 0) setCompact(w < thresholdPx); };
    sync(el.getBoundingClientRect().width);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => sync(entries[0]?.contentRect.width ?? el.getBoundingClientRect().width));
    ro.observe(el);
    return () => ro.disconnect();
  }, [el, thresholdPx]);
  return compact;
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
  data: ReturnType<typeof useMeetingData>; chatBusy: boolean; reviewableClusterIds: ReadonlySet<number>;
  onTabChange: (tab: "transcript" | "chat" | "markers") => void; onToggleMode: () => void;
  onSendChat: (q: string) => Promise<boolean>; onAddMarker: (tMs: number, note: string) => Promise<boolean>;
  onSeek: (ms: number) => void; onEnroll: (draft: EnrollDraft) => void; onShareClip: (draft: ClipDraft) => void;
  onIdentifyVoice: (clusterId: number, openPicker: boolean) => void;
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
          transcript={props.data.transcript} speakerColors={props.data.speakerColors} durationMs={props.data.detail?.duration_ms}
          reviewableClusterIds={props.reviewableClusterIds}
          loading={props.data.transcriptLoading} error={props.data.transcriptError}
          onRetry={props.data.reloadTranscript} onSeek={props.onSeek} onEnroll={props.onEnroll}
          onShareClip={props.onShareClip} onIdentifyVoice={props.onIdentifyVoice}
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

interface ReviewFocusState {
  clusterId: number;
  openPicker: boolean;
  nonce: number;
}

function MeetingLoadedModals({
  meetingId, detail, people, reviewOpen, reviewFocus, reviewItems, enrollDraft, clipDraft, onReload, onCloseReview, onCloseEnroll, onCloseClip, onFlash,
}: {
  meetingId: number; detail: MeetingDetail; people: PersonItem[]; reviewOpen: boolean; reviewFocus: ReviewFocusState | null;
  reviewItems: ReturnType<typeof useMeetingData>["reviewItems"]; enrollDraft: EnrollDraft | null; clipDraft: ClipDraft | null;
  onReload: (startedAt?: number) => void; onCloseReview: () => void; onCloseEnroll: () => void; onCloseClip: () => void; onFlash: (m: string) => void;
}) {
  return (
    <>
      {reviewOpen && (
        <InlineReviewPanel
          meetingId={meetingId} items={reviewItems} people={people}
          focusClusterId={reviewFocus?.clusterId} focusOpenPicker={reviewFocus?.openPicker} focusNonce={reviewFocus?.nonce}
          onUpdated={onReload} onClose={onCloseReview}
        />
      )}
      {enrollDraft && (
        <EnrollRangeModal
          people={people} fixedMeeting={{ id: meetingId, title: detail.title, duration_ms: detail.duration_ms }}
          initialStartSec={enrollDraft.startSec} initialEndSec={enrollDraft.endSec} initialChannel={enrollDraft.channel}
          onClose={onCloseEnroll} onEnqueued={(msg) => { onCloseEnroll(); onFlash(msg); }}
        />
      )}
      {clipDraft && (
        <ShareClipModal
          meetingId={meetingId} detail={detail} initialStartSec={clipDraft.startSec} initialEndSec={clipDraft.endSec}
          onClose={onCloseClip} onFlash={onFlash}
        />
      )}
    </>
  );
}

interface MeetingLoadedShellProps {
  onRootEl: (el: HTMLDivElement | null) => void; meetingId: number; people: PersonItem[]; series: SeriesItem[]; playbackRate: number;
  onChangeRate: (r: number) => void; onBack: () => void; isCompact: boolean; toast: string; flash: (msg: string) => void;
  actionError: ActionErrorState | null; onClearError: () => void;
  transcriptMode: "revised" | "original"; onToggleTranscriptMode: () => void;
  data: ReturnType<typeof useMeetingData>; minutes: ReturnType<typeof useMinutesEditor>;
  crud: ReturnType<typeof useMeetingCrudActions>; inter: ReturnType<typeof useMeetingInteractionActions>;
  seekTarget: { ms: number | null; nonce: number }; seek: (ms: number) => void;
  saveMinutes: () => Promise<void>; kickQueue: () => Promise<void>;
}

function useMeetingShellState(meetingId: number, hasScreen: boolean) {
  const [leftTab, setLeftTab] = useState<MeetingLeftTab>("doc");
  const [rightTab, setRightTab] = useState<"transcript" | "chat" | "markers">("transcript");
  const reviewRef = useRef<HTMLDivElement>(null);
  const [reveal, setReveal] = useState(0);
  const openChecks = () => {
    setLeftTab("doc");
    setReveal((n) => n + 1);
    requestAnimationFrame(() => {
      reviewRef.current?.scrollIntoView({ block: "nearest" });
      reviewRef.current?.querySelector<HTMLElement>("summary, input, button")?.focus();
    });
  };
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewFocus, setReviewFocus] = useState<ReviewFocusState | null>(null);
  const [enrollDraft, setEnrollDraft] = useState<EnrollDraft | null>(null);
  const [clipDraft, setClipDraft] = useState<ClipDraft | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  useEffect(() => { setLeftTab("doc"); setReviewFocus(null); setEnrollDraft(null); setClipDraft(null); setConfirmDeleteOpen(false); setDeleting(false); }, [meetingId]);
  useEffect(() => { if (!hasScreen) setLeftTab((cur) => (cur === "screen" ? "doc" : cur)); }, [hasScreen]);
  const openReviewForCluster = useCallback((clusterId: number, openPicker: boolean) => {
    setReviewOpen(true);
    setReviewFocus((prev) => ({ clusterId, openPicker, nonce: (prev?.nonce ?? 0) + 1 }));
  }, []);
  const closeReview = useCallback(() => { setReviewOpen(false); setReviewFocus(null); }, []);
  return {
    leftTab, setLeftTab, reviewRef, reveal, openChecks, rightTab, setRightTab, reviewOpen, setReviewOpen, reviewFocus,
    openReviewForCluster, closeReview, enrollDraft, setEnrollDraft, clipDraft, setClipDraft,
    confirmDeleteOpen, setConfirmDeleteOpen, deleting, setDeleting,
  };
}

function MeetingDeleteModal({
  open, title, busy, onCancel, onConfirm,
}: {
  open: boolean; title: string; busy: boolean; onCancel: () => void; onConfirm: () => void;
}) {
  return (
    <ConfirmActionModal
      open={open} title="Excluir reunião permanentemente?"
      description={`“${title}” será removida definitivamente (áudio, tela, falas, atas, ações e índice).`}
      note="Perfis de voz e histórico de custos serão mantidos." confirmLabel="Excluir reunião"
      busy={busy} onCancel={onCancel} onConfirm={onConfirm}
    />
  );
}

function MeetingDocument({ p, st }: { p: MeetingLoadedShellProps; st: ReturnType<typeof useMeetingShellState> }) {
  const detail = p.data.detail!;
  return (
    <MeetingDocPanel
      meetingId={p.meetingId} playbackRate={p.playbackRate} leftTab={st.leftTab} onTabChange={st.setLeftTab} detail={detail}
      transcriptCount={p.data.transcript.length} timeline={p.data.timeline} speakerColors={p.data.speakerColors}
      reviewPanel={<div ref={st.reviewRef} className="empty:hidden"><MinutesReview mid={p.meetingId} editor={p.minutes} reveal={st.reveal}
        onVoice={(id) => st.openReviewForCluster(id, true)} /></div>}
      editingMinutes={p.minutes.editing} minutesDraft={p.minutes.draft} onStartEdit={p.minutes.startEdit}
      onCancelEdit={() => { p.minutes.cancelEdit(); p.onClearError(); }} onChangeMinutesDraft={p.minutes.changeDraft} onSaveMinutes={() => void p.saveMinutes()}
      onRequestGen={(sp, opts) => void p.crud.requestGen(sp, opts)} onKickQueue={() => void p.kickQueue()}
      onOpenReview={() => st.setReviewOpen(true)} onAcceptProposal={p.inter.acceptProposal}
      onIgnoreProposal={p.inter.ignoreProposal} onSetActionStatus={(id, s) => void p.inter.setActionStatus(id, s)} onSeek={p.seek} onFlash={p.flash}
    />
  );
}

function MeetingLoadedShell(p: MeetingLoadedShellProps) {
  const detail = p.data.detail!;
  const st = useMeetingShellState(p.meetingId, detail.has_screen);
  const reviewableClusterIds = useMemo(() => new Set(p.data.reviewItems.map((i) => i.cluster_id)), [p.data.reviewItems]);
  const leftPane = <MeetingDocument p={p} st={st} />;
  const rightPane = (
    <MeetingRightPane
      rightTab={st.rightTab} transcriptMode={p.transcriptMode} data={p.data} chatBusy={p.inter.chatBusy} reviewableClusterIds={reviewableClusterIds}
      onTabChange={st.setRightTab} onToggleMode={p.onToggleTranscriptMode} onSendChat={p.inter.sendChat} onAddMarker={p.inter.addMarker}
      onSeek={p.seek} onEnroll={st.setEnrollDraft} onShareClip={st.setClipDraft} onIdentifyVoice={st.openReviewForCluster}
    />
  );
  return (
    <div ref={p.onRootEl} className="flex h-full min-w-0 flex-col overflow-hidden">
      <MeetingHeader
        meetingId={p.meetingId} detail={detail} series={p.series} isCompact={p.isCompact} reviewOpen={st.reviewOpen} toast={p.toast}
        onReviewMinutes={() => {
          if (!p.minutes.editing && p.minutes.server?.pending_review) {
            p.minutes.startEdit();
            p.minutes.setItems(p.minutes.server.items ?? []);
          }
          st.openChecks();
        }} editing={p.minutes.editing}
        onBack={p.onBack} onToggleReview={() => st.setReviewOpen((v) => !v)} onOpenReview={() => st.setReviewOpen(true)}
        onFlash={p.flash} onSaveTitle={p.crud.saveTitle} onSaveSeries={(sid) => void p.crud.saveSeries(sid)} onSaveLanguage={(lang) => void p.crud.saveLanguage(lang)}
        onOpenEnroll={(startSec) => st.setEnrollDraft({ startSec, endSec: startSec + 5, channel: "R" })}
        onReprocess={() => void p.crud.reprocess()} onDeleteScreen={() => void p.crud.deleteScreen()} onDeleteMeeting={() => st.setConfirmDeleteOpen(true)}
      />
      {p.actionError && <div className="border-b border-[var(--border)] bg-[var(--bg-layer)] px-4 py-2" data-testid="meeting-action-error"><InlineError message={p.actionError.message} onRetry={p.actionError.retry} /></div>}
      <MeetingLoadedModals
        meetingId={p.meetingId} detail={detail} people={p.people} reviewOpen={st.reviewOpen} reviewFocus={st.reviewFocus}
        reviewItems={p.data.reviewItems} enrollDraft={st.enrollDraft} clipDraft={st.clipDraft} onReload={p.data.reloadAfterReview}
        onCloseReview={st.closeReview} onCloseEnroll={() => st.setEnrollDraft(null)} onCloseClip={() => st.setClipDraft(null)} onFlash={p.flash}
      />
      <MeetingWorkspaceBody isCompact={p.isCompact} splitRatio={p.data.splitRatio} onSplitChange={p.data.onSplitChange} leftPane={leftPane} rightPane={rightPane} />
      <MeetingDeleteModal
        open={st.confirmDeleteOpen} title={detail.title} busy={st.deleting}
        onCancel={() => { if (!st.deleting) st.setConfirmDeleteOpen(false); }}
        onConfirm={() => { st.setDeleting(true); void p.crud.deleteMeeting().finally(() => { st.setDeleting(false); st.setConfirmDeleteOpen(false); }); }}
      />
      <PlayerDock
        meetingId={p.meetingId} durationMs={detail.duration_ms || 0} seekToMs={p.seekTarget.ms} seekNonce={p.seekTarget.nonce}
        playbackRate={p.playbackRate} onChangeRate={p.onChangeRate} shortcutsEnabled={!st.reviewOpen && !p.minutes.editing && !st.enrollDraft && !st.clipDraft && !st.confirmDeleteOpen}
      />
    </div>
  );
}

function useMeetingMinutesAndQueue(
  meetingId: number, minutes: ReturnType<typeof useMinutesEditor>, reloadAfterMutation: (startedAt?: number) => void,
  flash: (msg: string) => void, reportError: ReportActionError, clearError: () => void,
) {
  const retry = useRef<() => void>(() => {});
  const saveMinutes = useCallback(async () => {
    if (!minutes.editing || minutes.conflict || minutes.saving) return;
    minutes.setSaving(true);
    clearError();
    try {
      const startedAt = Date.now();
      await api.put(`/api/meetings/${meetingId}/summaries/minutes`, {
        text: minutes.draft, version: minutes.base?.version, items: minutes.items ?? undefined,
      });
      minutes.markSaved(); flash("Ata atualizada"); reloadAfterMutation(startedAt);
    } catch (e) {
      reportError("salvar a ata", e, () => retry.current());
      reloadAfterMutation();
    } finally { minutes.setSaving(false); }
  }, [clearError, flash, meetingId, minutes, reloadAfterMutation, reportError]);

  retry.current = saveMinutes;

  const kickQueue = useCallback(async () => {
    clearError();
    try { await api.post("/api/queue/kick"); flash("Processamento disparado na fila"); }
    catch (e) { reportError("disparar o processamento", e, () => void kickQueue()); }
  }, [clearError, flash, reportError]);

  return { saveMinutes, kickQueue };
}

// Visão principal da reunião aberta com SplitPane persistente e player desacoplado (F6.3, F6.7, U-209)
export function MeetingDetailContent(props: MeetingDetailViewProps) {
  const [rootEl, setRootEl] = useState<HTMLDivElement | null>(null);
  const isCompact = useContainerCompact(rootEl, 760);
  const { toast, flash } = useFlashToast(props.meetingId);
  const [actionError, setActionError] = useState<ActionErrorState | null>(null);
  useEffect(() => { setActionError(null); }, [props.meetingId]);
  const clearError = useCallback(() => setActionError(null), []);
  const reportError = useCallback<ReportActionError>((action, err, retry) => {
    setActionError({ message: formatActionError(action, err), retry });
  }, []);
  const [transcriptMode, setTranscriptMode] = useState<"revised" | "original">("revised");
  const [seekTarget, setSeekTarget] = useState<{ ms: number | null; nonce: number }>({
    ms: props.initialSeekMs ?? null, nonce: props.initialSeekMs != null ? 1 : 0,
  });
  const data = useMeetingData(props.meetingId, transcriptMode);
  const minutes = useMinutesEditor(props.meetingId, data.detail?.summaries.minutes);
  const crud = useMeetingCrudActions(props.meetingId, data.detail, data.reloadAfterMutation, flash, props.onDeleted, reportError, clearError);
  const inter = useMeetingInteractionActions(props.meetingId, data.reloadAfterMutation, flash, data.setChatOverride, reportError, clearError);
  const { saveMinutes, kickQueue } = useMeetingMinutesAndQueue(props.meetingId, minutes, data.reloadAfterMutation, flash, reportError, clearError);
  const seek = useCallback((ms: number) => setSeekTarget((prev) => ({ ms, nonce: prev.nonce + 1 })), []);

  if (data.isDeleted) return <MeetingStateView mode="deleted" onRetry={data.reloadAll} onBack={props.onBack} />;
  if (data.detailError && !data.detail) return <MeetingStateView mode="error" errorMessage={data.detailError.message} onRetry={data.reloadAll} onBack={props.onBack} />;
  if (!data.detail) return <MeetingStateView mode="loading" onRetry={data.reloadAll} onBack={props.onBack} />;

  return (
    <MeetingLoadedShell
      onRootEl={setRootEl} meetingId={props.meetingId} people={props.people} series={props.series ?? []} playbackRate={props.playbackRate}
      onChangeRate={props.onChangeRate} onBack={props.onBack} isCompact={isCompact} toast={toast} flash={flash}
      actionError={actionError} onClearError={clearError}
      transcriptMode={transcriptMode} onToggleTranscriptMode={() => setTranscriptMode((m) => (m === "revised" ? "original" : "revised"))}
      data={data} minutes={minutes} crud={crud} inter={inter}
      seekTarget={seekTarget} seek={seek} saveMinutes={saveMinutes} kickQueue={kickQueue}
    />
  );
}
