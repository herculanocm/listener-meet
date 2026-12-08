import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, X } from "lucide-react";
import type { PersonItem, ReviewVoiceItem } from "../api/types";
import { plural } from "../lib/format";
import { isTypingTarget } from "../lib/keyboard";
import { Badge, Button, InlineError } from "./Primitives";
import type { EditPersonForm, NewPersonForm, ReviewSubPanel } from "./review/types";
import { pickInitialSubPanel, useReviewActions, useReviewShortcutListener } from "./review/useReviewActions";
import { VoiceDetailCard } from "./review/VoiceDetailCard";
import { VoiceList } from "./review/VoiceList";

interface ShortcutHandlers {
  current: ReviewVoiceItem | null;
  mergeCount: number;
  subPanel: ReviewSubPanel;
  busy: boolean;
  onClose: () => void;
  onCloseSubPanel: () => void;
  onMove: (delta: number) => void;
  onPlay: (clusterId: number) => void;
  onConfirm: (payload: Record<string, unknown>) => void;
  onOpenPanel: (panel: Exclude<ReviewSubPanel, null>) => void;
  onIgnore: (clusterId: number) => void;
}

function dispatchReviewShortcut(e: KeyboardEvent, h: ShortcutHandlers): void {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "Escape") { e.preventDefault(); if (h.subPanel) h.onCloseSubPanel(); else h.onClose(); return; }
  if (isTypingTarget(e.target) || h.busy || !h.current || h.subPanel) return;

  const key = e.key.toLowerCase();
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); h.onMove(e.key === "ArrowDown" ? 1 : -1); }
  else if (e.key === " ") { e.preventDefault(); h.onPlay(h.current.cluster_id); }
  else if (e.key === "Enter" && h.current.merged_into == null && h.current.status !== "confirmado") {
    e.preventDefault();
    if (h.current.person_id) h.onConfirm({ cluster_id: h.current.cluster_id, person_id: h.current.person_id });
    else h.onOpenPanel("picker");
  } else if (key === "l" && h.current.llm_name && h.current.merged_into == null && h.current.status !== "confirmado") {
    e.preventDefault(); h.onConfirm({ cluster_id: h.current.cluster_id, mode: "llm" });
  } else if (key === "o") { e.preventDefault(); h.onOpenPanel("picker"); }
  else if (key === "n") { e.preventDefault(); h.onOpenPanel("new"); }
  else if (key === "m" && h.mergeCount > 0) { e.preventDefault(); h.onOpenPanel("merge"); }
  else if (key === "i") { e.preventDefault(); h.onIgnore(h.current.cluster_id); }
  else if (key === "e" && h.current.person_id != null) { e.preventDefault(); h.onOpenPanel("edit"); }
}

interface InlineReviewPanelProps {
  meetingId: number;
  items: ReviewVoiceItem[];
  people: PersonItem[];
  focusClusterId?: number | null;
  focusOpenPicker?: boolean;
  focusNonce?: number;
  onUpdated: (startedAt?: number) => void;
  onClose: () => void;
}

function ReviewHeader({ pendingCount, busy, onFinish, onClose }: {
  pendingCount: number; busy: boolean; onFinish: () => void; onClose: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={pendingCount > 0 ? "warning" : "success"}>
          {pendingCount > 0 ? `${plural(pendingCount, "voz", "vozes")} para confirmar` : "Tudo confirmado"}
        </Badge>
        <span className="text-xs text-[var(--text-muted)]">↑/↓ troca voz · Espaço ouve 5 s · Enter confirma · L/O/N/M/I/E atalhos</span>
      </div>
      <div className="flex items-center gap-2">
        <Button size="sm" variant="secondary" disabled={busy} onClick={onFinish}>
          <CheckCircle2 className="h-4 w-4" /> Concluir revisão
        </Button>
        <Button size="icon" variant="ghost" onClick={onClose} title="Fechar painel de revisão (Esc)">
          <X className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}

function resolveReviewFocusIndex(items: ReviewVoiceItem[], clusterId: number): number {
  const byId = new Map(items.map((it, idx) => [it.cluster_id, { it, idx }]));
  let cur = byId.get(clusterId);
  const seen = new Set<number>();
  while (cur && cur.it.merged_into != null && !seen.has(cur.it.cluster_id)) {
    seen.add(cur.it.cluster_id);
    const next = byId.get(cur.it.merged_into);
    if (!next) break;
    cur = next;
  }
  return cur ? cur.idx : -1;
}

const EMPTY_NEW_FORM: NewPersonForm = { name: "", nickname: "", role: "" };
const EMPTY_EDIT_FORM: EditPersonForm = { name: "", nickname: "", role: "", company: "" };

function useReviewSelectionSync(
  meetingId: number,
  items: ReviewVoiceItem[],
  selectedIdx: number,
  setSelectedIdx: (idx: number) => void,
  setPickerQuery: (q: string) => void,
  setSubPanel: (panel: ReviewSubPanel) => void,
  focusClusterId?: number | null,
  focusOpenPicker?: boolean,
  focusNonce?: number,
) {
  const advanceAfterActionRef = useRef(false);
  const itemsRef = useRef(items);
  itemsRef.current = items;

  useEffect(() => {
    if (focusClusterId != null) return;
    const idx = itemsRef.current.findIndex((i) => i.pending);
    if (idx >= 0) setSelectedIdx(idx);
  }, [meetingId, focusClusterId, setSelectedIdx]);

  useEffect(() => {
    if (focusClusterId == null) return;
    const idx = resolveReviewFocusIndex(itemsRef.current, focusClusterId);
    if (idx < 0) return;
    setSelectedIdx(idx);
    setPickerQuery("");
    setSubPanel(focusOpenPicker ? "picker" : null);
  }, [focusClusterId, focusOpenPicker, focusNonce, setPickerQuery, setSelectedIdx, setSubPanel]);

  useEffect(() => {
    if (items.length > 0 && selectedIdx >= items.length) setSelectedIdx(Math.max(0, items.length - 1));
  }, [items.length, selectedIdx, setSelectedIdx]);

  useEffect(() => {
    if (!advanceAfterActionRef.current) return;
    advanceAfterActionRef.current = false;
    const nextPending = items.findIndex((i) => i.pending);
    if (nextPending >= 0) setSelectedIdx(nextPending);
  }, [items, setSelectedIdx]);

  return useCallback(() => { advanceAfterActionRef.current = true; }, []);
}

// Painel inline de revisão de vozes por reunião (F6.3, 1G, U-207, U-213, U-214, F6.14)
function useReviewPanelState(
  meetingId: number, items: ReviewVoiceItem[], people: PersonItem[],
  focusClusterId?: number | null, focusOpenPicker?: boolean, focusNonce?: number,
) {
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [subPanel, setSubPanel] = useState<ReviewSubPanel>(null);
  const [pickerQuery, setPickerQuery] = useState("");
  const [newForm, setNewForm] = useState<NewPersonForm>(EMPTY_NEW_FORM);
  const [mergeTargetId, setMergeTargetId] = useState("");
  const [editForm, setEditForm] = useState<EditPersonForm>(EMPTY_EDIT_FORM);

  const current = items[selectedIdx] || items[0] || null;
  const pendingCount = items.filter((i) => i.pending).length;
  const mergeCandidates = current ? items.filter((i) => i.cluster_id !== current.cluster_id && i.merged_into == null) : [];
  const markAdvance = useReviewSelectionSync(
    meetingId, items, selectedIdx, setSelectedIdx, setPickerQuery, setSubPanel,
    focusClusterId, focusOpenPicker, focusNonce,
  );

  const resetPanels = useCallback(() => { setSubPanel(null); setPickerQuery(""); setNewForm(EMPTY_NEW_FORM); }, []);
  const openPanel = useCallback((panel: Exclude<ReviewSubPanel, null>) => {
    setSubPanel(panel);
    pickInitialSubPanel(panel, current, mergeCandidates, people, setMergeTargetId, setEditForm);
  }, [current, mergeCandidates, people]);

  return {
    selectedIdx, setSelectedIdx, subPanel, setSubPanel, pickerQuery, setPickerQuery,
    newForm, setNewForm, mergeTargetId, setMergeTargetId,
    editForm, setEditForm, current, pendingCount, mergeCandidates, resetPanels, openPanel, markAdvance,
  };
}

export function InlineReviewPanel({
  meetingId, items, people, focusClusterId, focusOpenPicker, focusNonce, onUpdated, onClose,
}: InlineReviewPanelProps) {
  const st = useReviewPanelState(meetingId, items, people, focusClusterId, focusOpenPicker, focusNonce);
  const actions = useReviewActions(meetingId, st.current, st.editForm, onUpdated, onClose, st.resetPanels, st.markAdvance);

  useReviewShortcutListener(true, (e) => dispatchReviewShortcut(e, {
    current: st.current, mergeCount: st.mergeCandidates.length, subPanel: st.subPanel, busy: actions.busy,
    onClose, onCloseSubPanel: () => st.setSubPanel(null),
    onMove: (delta) => st.setSelectedIdx((i) => Math.min(items.length - 1, Math.max(0, i + delta))),
    onPlay: actions.playSample, onConfirm: (payload) => void actions.confirm(payload),
    onOpenPanel: st.openPanel, onIgnore: (id) => void actions.ignoreVoice(id),
  }));

  return (
    <div className="space-y-3 border-b border-[var(--border)] bg-[var(--bg-elevated)] px-5 py-4">
      <ReviewHeader pendingCount={st.pendingCount} busy={actions.busy} onFinish={actions.finishAll} onClose={onClose} />
      {actions.error && <InlineError message={actions.error} />}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <VoiceList items={items} selectedIdx={st.selectedIdx} onSelect={(idx) => { st.setSelectedIdx(idx); st.setSubPanel(null); }} />
        {st.current && (
          <VoiceDetailCard
            current={st.current} people={people} mergeCandidates={st.mergeCandidates} subPanel={st.subPanel}
            pickerQuery={st.pickerQuery} onPickerQueryChange={st.setPickerQuery} newForm={st.newForm} onNewFormChange={st.setNewForm}
            mergeTargetId={st.mergeTargetId} onMergeTargetChange={st.setMergeTargetId}
            editForm={st.editForm} onEditFormChange={st.setEditForm} busy={actions.busy} onPlaySample={actions.playSample}
            onTogglePanel={(panel) => (st.subPanel === panel ? st.setSubPanel(null) : st.openPanel(panel))}
            onConfirm={(payload) => void actions.confirm(payload)} onIgnore={(id) => void actions.ignoreVoice(id)}
            onMerge={actions.mergeVoice} onSaveEdit={actions.saveEditedPerson}
          />
        )}
      </div>
    </div>
  );
}
