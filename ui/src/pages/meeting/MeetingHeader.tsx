import { useEffect, useRef, useState } from "react";
import { ArrowLeft, AudioLines, ExternalLink, MoreHorizontal, RefreshCw, Trash2, Users } from "lucide-react";
import { invokeTauri } from "../../api/client";
import type { MeetingDetail } from "../../api/types";
import { MeetingExportMenu } from "../../components/MeetingExportMenu";
import { Badge, Button } from "../../components/Primitives";
import { formatDate, formatDuration, formatUsd, plural } from "../../lib/format";
import { playerTimeStore } from "./playerTimeStore";

function useDismissMenu(open: boolean, boxRef: React.RefObject<HTMLDivElement | null>, onClose: () => void): void {
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (boxRef.current && !boxRef.current.contains(e.target as Node)) onClose(); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); window.removeEventListener("keydown", onKey); };
  }, [boxRef, onClose, open]);
}

function MoreActionsMenu({
  hasScreen, onOpenEnroll, onReprocess, onDeleteScreen, onDeleteMeeting,
}: {
  hasScreen: boolean; onOpenEnroll: (startSec: number) => void;
  onReprocess: () => void; onDeleteScreen: () => void; onDeleteMeeting: () => void;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement | null>(null);
  useDismissMenu(open, boxRef, () => setOpen(false));

  return (
    <div ref={boxRef} className="relative">
      <Button size="icon" variant="ghost" onClick={() => setOpen((v) => !v)} title="Mais ações" aria-expanded={open}>
        <MoreHorizontal className="h-4 w-4" />
      </Button>
      {open && (
        <div className="absolute right-0 top-10 z-30 w-56 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] p-1 shadow-[var(--shadow-md)]">
          <button
            type="button" onClick={() => { setOpen(false); onOpenEnroll(Math.max(0, Math.floor(playerTimeStore.get().currentMs / 1000))); }}
            className="flex w-full items-center gap-2 rounded-[4px] px-2.5 py-2 text-xs leading-4 text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer"
          >
            <AudioLines className="h-4 w-4" /> Cadastrar voz de trecho livre…
          </button>
          <button
            type="button" onClick={() => { setOpen(false); onReprocess(); }}
            className="flex w-full items-center gap-2 rounded-[4px] px-2.5 py-2 text-xs leading-4 text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer"
          >
            <RefreshCw className="h-4 w-4" /> Reprocessar reunião
          </button>
          {hasScreen && (
            <button
              type="button" onClick={() => { setOpen(false); onDeleteScreen(); }}
              className="flex w-full items-center gap-2 rounded-[4px] px-2.5 py-2 text-xs leading-4 text-[var(--warning)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <Trash2 className="h-4 w-4" /> Apagar tela desta reunião
            </button>
          )}
          <button
            type="button" onClick={() => { setOpen(false); onDeleteMeeting(); }}
            className="flex w-full items-center gap-2 rounded-[4px] px-2.5 py-2 text-xs leading-4 text-[var(--danger-text)] hover:bg-[var(--danger-bg)] cursor-pointer"
          >
            <Trash2 className="h-4 w-4" /> Excluir reunião
          </button>
        </div>
      )}
    </div>
  );
}

function HeaderMetadata({ detail, onToggleReview }: { detail: MeetingDetail; onToggleReview: () => void }) {
  return (
    <div className="mt-0.5 flex flex-wrap items-center gap-2 px-1 text-xs leading-4 text-[var(--text-muted)]">
      <span>{formatDate(detail.started_at)}</span>
      <span>·</span>
      <span className="tabular-nums">{formatDuration(detail.duration_ms)}</span>
      <span>·</span>
      <span>{detail.language}</span>
      {detail.cost_usd > 0 && (
        <><span>·</span><span className="tabular-nums">{formatUsd(detail.cost_usd)}</span></>
      )}
      {detail.pending_voices > 0 && (
        <button type="button" onClick={onToggleReview} className="cursor-pointer">
          <Badge tone="warning">{plural(detail.pending_voices, "voz", "vozes")} para confirmar</Badge>
        </button>
      )}
    </div>
  );
}

function TitleBlock({
  meetingId, detail, onSaveTitle, onToggleReview,
}: {
  meetingId: number; detail: MeetingDetail; onSaveTitle: (nextTitle: string) => Promise<boolean>; onToggleReview: () => void;
}) {
  const [draft, setDraft] = useState(detail.title);
  const dirtyRef = useRef(false);
  useEffect(() => { dirtyRef.current = false; setDraft(detail.title); }, [meetingId]);
  useEffect(() => { if (!dirtyRef.current) setDraft(detail.title); }, [detail.title]);

  const commitTitle = async () => {
    const clean = draft.trim();
    if (!clean || clean === detail.title) { dirtyRef.current = false; setDraft(detail.title); return; }
    try {
      const ok = await onSaveTitle(clean);
      if (!ok) setDraft(detail.title);
    } finally { dirtyRef.current = false; }
  };

  return (
    <div className="min-w-0 flex-1">
      <input
        value={draft} aria-label="Título da reunião"
        onChange={(e) => { dirtyRef.current = true; setDraft(e.target.value); }}
        onBlur={() => { void commitTitle(); }}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          if (e.key === "Escape") { dirtyRef.current = false; setDraft(detail.title); e.currentTarget.blur(); }
        }}
        className="type-subtitle w-full min-w-0 truncate rounded-[4px] bg-transparent px-1 text-[var(--text)] hover:bg-[var(--bg-hover)] focus:bg-[var(--bg-app)]"
      />
      <HeaderMetadata detail={detail} onToggleReview={onToggleReview} />
    </div>
  );
}

// Cabeçalho responsivo da reunião com dirty guard no título e empilhamento < 760 px (F6.3, 1F.1, U-209, U-215)
export function MeetingHeader(props: {
  meetingId: number; detail: MeetingDetail; isCompact: boolean; reviewOpen: boolean; toast: string;
  onBack: () => void; onToggleReview: () => void; onOpenReview: () => void; onFlash: (msg: string) => void;
  onSaveTitle: (nextTitle: string) => Promise<boolean>; onOpenEnroll: (startSec: number) => void;
  onReprocess: () => void; onDeleteScreen: () => void; onDeleteMeeting: () => void;
}) {
  return (
    <header
      data-meeting-header="true"
      data-compact={props.isCompact ? "true" : "false"}
      className={`flex gap-3 border-b border-[var(--border)] bg-[var(--bg-surface)] px-4 py-3 ${props.isCompact ? "flex-col items-stretch" : "flex-wrap items-center justify-between"}`}
    >
      <div className="flex min-w-0 flex-1 items-center gap-2.5">
        <Button size="icon" variant="ghost" onClick={props.onBack} title="Voltar para reuniões"><ArrowLeft className="h-4 w-4" /></Button>
        <TitleBlock meetingId={props.meetingId} detail={props.detail} onSaveTitle={props.onSaveTitle} onToggleReview={props.onToggleReview} />
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2">
        {props.toast && <Badge tone="info">{props.toast}</Badge>}
        {props.detail.total_voices > 0 && (
          <Button size="sm" variant={!props.reviewOpen && props.detail.pending_voices > 0 ? "primary" : "secondary"} onClick={props.onToggleReview}>
            <Users className="h-4 w-4" /> {props.reviewOpen ? "Ocultar revisão" : "Revisar vozes"}
          </Button>
        )}
        <MeetingExportMenu meetingId={props.meetingId} onOpenReview={props.onOpenReview} onFlash={props.onFlash} />
        <Button
          size="icon" variant="ghost" title="Abrir em nova janela"
          onClick={() => {
            void invokeTauri("open_meeting_window", { meetingId: props.meetingId })
              .then((res) => { if (res === null) window.open(`${window.location.origin}/#/meeting/${props.meetingId}`, "_blank"); })
              .catch(() => { window.open(`${window.location.origin}/#/meeting/${props.meetingId}`, "_blank"); });
          }}
        >
          <ExternalLink className="h-4 w-4" />
        </Button>
        <MoreActionsMenu
          hasScreen={props.detail.has_screen} onOpenEnroll={props.onOpenEnroll}
          onReprocess={props.onReprocess} onDeleteScreen={props.onDeleteScreen} onDeleteMeeting={props.onDeleteMeeting}
        />
      </div>
    </header>
  );
}
