import { useEffect, useRef, useState } from "react";
import { ArrowLeft, AudioLines, ExternalLink, MoreHorizontal, RefreshCw, Trash2, Users } from "lucide-react";
import { invokeTauri } from "../../api/client";
import type { MeetingDetail, SeriesItem } from "../../api/types";
import { MeetingExportMenu } from "../../components/MeetingExportMenu";
import { Badge, Button } from "../../components/Primitives";
import { SeriesSelect } from "../../components/SeriesSelect";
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

function LanguageMetadataControl({ detail, onSaveLanguage }: {
  detail: MeetingDetail; onSaveLanguage?: (lang: string) => void;
}) {
  const recordingActive = detail.status === "gravando" || detail.status === "pausada";
  const shownLang = detail.pending_language || detail.language;
  return (
    <>
      {onSaveLanguage ? (
        <select
          data-testid="meeting-language-select" aria-label="Idioma da reunião"
          value={shownLang} disabled={recordingActive} onChange={(e) => onSaveLanguage(e.target.value)}
          className="h-6 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-1.5 text-xs text-[var(--text)]"
        >
          <option value="pt-BR">Português (pt-BR)</option>
          <option value="en">Inglês (en)</option>
        </select>
      ) : (
        <span>{detail.language}</span>
      )}
      {detail.pending_language && detail.pending_language !== detail.language && (
        <span data-testid="meeting-pending-language" className="inline-flex flex-wrap items-center gap-1.5">
          <Badge tone="info">reprocessando para {detail.pending_language}…</Badge>
          {onSaveLanguage && (
            <button
              type="button" data-testid="meeting-cancel-language-btn" onClick={() => onSaveLanguage(detail.language)}
              className="text-xs font-medium text-[var(--accent)] hover:underline cursor-pointer"
            >
              Cancelar troca
            </button>
          )}
        </span>
      )}
    </>
  );
}

function HeaderMetadata({
  detail, series, onSaveSeries, onSaveLanguage, onToggleReview,
}: {
  detail: MeetingDetail; series: SeriesItem[];
  onSaveSeries: (sid: number | null) => void; onSaveLanguage?: (lang: string) => void; onToggleReview: () => void;
}) {
  return (
    <div className="mt-0.5 flex flex-wrap items-center gap-2 px-1 text-xs leading-4 text-[var(--text-muted)]">
      <span>{formatDate(detail.started_at)}</span>
      <span>·</span>
      <span className="tabular-nums">{formatDuration(detail.duration_ms)}</span>
      <span>·</span>
      <LanguageMetadataControl detail={detail} onSaveLanguage={onSaveLanguage} />
      {detail.cost_usd > 0 && (
        <><span>·</span><span className="tabular-nums">{formatUsd(detail.cost_usd)}</span></>
      )}
      {series.length > 0 && (
        <SeriesSelect
          value={detail.series_id != null ? String(detail.series_id) : ""}
          onChange={(v) => onSaveSeries(v ? Number(v) : null)}
          series={series} emptyLabel="Sem série" testId="meeting-series-select" ariaLabel="Série da reunião"
          className="h-6 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-1.5 text-xs text-[var(--text)]"
        />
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
  meetingId, detail, series, onSaveTitle, onSaveSeries, onSaveLanguage, onToggleReview,
}: {
  meetingId: number; detail: MeetingDetail; series: SeriesItem[];
  onSaveTitle: (nextTitle: string) => Promise<boolean>; onSaveSeries: (sid: number | null) => void;
  onSaveLanguage?: (lang: string) => void; onToggleReview: () => void;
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
      <HeaderMetadata detail={detail} series={series} onSaveSeries={onSaveSeries} onSaveLanguage={onSaveLanguage} onToggleReview={onToggleReview} />
    </div>
  );
}

// Cabeçalho responsivo da reunião com dirty guard no título e empilhamento < 760 px (F6.3, 1F.1, U-209, U-215, F6.11)
export function MeetingHeader(props: {
  meetingId: number; detail: MeetingDetail; series?: SeriesItem[]; isCompact: boolean; reviewOpen: boolean; toast: string;
  onReviewMinutes: () => void; editing: boolean;
  onBack: () => void; onToggleReview: () => void; onOpenReview: () => void; onFlash: (msg: string) => void;
  onSaveTitle: (nextTitle: string) => Promise<boolean>; onSaveSeries?: (sid: number | null) => void;
  onSaveLanguage?: (lang: string) => void;
  onOpenEnroll: (startSec: number) => void;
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
        <TitleBlock
          meetingId={props.meetingId} detail={props.detail} series={props.series ?? []}
          onSaveTitle={props.onSaveTitle} onSaveSeries={props.onSaveSeries ?? (() => {})}
          onSaveLanguage={props.onSaveLanguage} onToggleReview={props.onToggleReview}
        />
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2">
        {props.toast && <Badge tone="info">{props.toast}</Badge>}
        {props.detail.total_voices > 0 && (
          <Button size="sm" variant={!props.reviewOpen && props.detail.pending_voices > 0 ? "primary" : "secondary"} onClick={props.onToggleReview}>
            <Users className="h-4 w-4" /> {props.reviewOpen ? "Ocultar revisão" : "Revisar vozes"}
          </Button>
        )}
        <MeetingExportMenu key={props.meetingId} meetingId={props.meetingId} onReviewMinutes={props.onReviewMinutes}
          editing={props.editing} onOpenReview={props.onOpenReview} onFlash={props.onFlash} />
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
