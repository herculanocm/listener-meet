import { useEffect, useRef, useState } from "react";
import { Check, CheckCircle2, Edit3, GitMerge, Play, Search, Sparkles, UserPlus, VolumeX, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { PersonItem, ReviewVoiceItem } from "../api/types";
import { isTypingTarget } from "../lib/keyboard";
import { Badge, Button } from "./Primitives";

export function InlineReviewPanel({
  meetingId,
  items,
  people,
  onUpdated,
  onClose,
}: {
  meetingId: number;
  items: ReviewVoiceItem[];
  people: PersonItem[];
  onUpdated: () => void;
  onClose: () => void;
}) {
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerQuery, setPickerQuery] = useState("");
  const [newName, setNewName] = useState("");
  const [newRole, setNewRole] = useState("");
  const [creatingNew, setCreatingNew] = useState(false);
  const [merging, setMerging] = useState(false);
  const [mergeTargetId, setMergeTargetId] = useState("");
  const [editingPerson, setEditingPerson] = useState(false);
  const [editForm, setEditForm] = useState({ name: "", role: "", company: "" });
  const [busy, setBusy] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const current = items[selectedIdx] || items[0] || null;
  const pendingCount = items.filter((i) => i.pending).length;
  const mergeCandidates = current
    ? items.filter((i) => i.cluster_id !== current.cluster_id && i.merged_into == null)
    : [];

  useEffect(() => {
    const firstPending = items.findIndex((i) => i.pending);
    if (firstPending >= 0) setSelectedIdx(firstPending);
  }, [meetingId]);

  useEffect(() => {
    if (items.length > 0 && selectedIdx >= items.length) {
      setSelectedIdx(Math.max(0, items.length - 1));
    }
  }, [items.length, selectedIdx]);

  useEffect(() => {
    return () => {
      audioRef.current?.pause();
    };
  }, []);

  const closeSubPanels = () => {
    setPickerOpen(false);
    setCreatingNew(false);
    setMerging(false);
    setEditingPerson(false);
  };

  const openPanel = (panel: "picker" | "new" | "merge" | "edit") => {
    setPickerOpen(panel === "picker");
    setCreatingNew(panel === "new");
    setMerging(panel === "merge");
    setEditingPerson(panel === "edit");
    if (panel === "merge") {
      setMergeTargetId(mergeCandidates[0] ? String(mergeCandidates[0].cluster_id) : "");
    }
    if (panel === "edit" && current?.person_id != null) {
      const person = people.find((p) => p.id === current.person_id);
      if (person) {
        setEditForm({ name: person.name, role: person.role || "", company: person.company || "" });
      } else {
        setEditForm({ name: current.person_name || "", role: "", company: "" });
      }
    }
  };

  const playSample = async (clusterId: number) => {
    const url = await authMediaUrl(`/api/meetings/${meetingId}/review/sample/${clusterId}`);
    if (!audioRef.current) audioRef.current = new Audio();
    audioRef.current.pause();
    audioRef.current.src = url;
    audioRef.current.play().catch(() => {});
  };

  const confirm = async (payload: Record<string, unknown>) => {
    setBusy(true);
    try {
      await api.post(`/api/meetings/${meetingId}/review/confirm`, payload);
      closeSubPanels();
      setPickerQuery("");
      setNewName("");
      setNewRole("");
      onUpdated();
    } finally {
      setBusy(false);
    }
  };

  const ignoreVoice = async (clusterId: number) => {
    setBusy(true);
    try {
      await api.post(`/api/meetings/${meetingId}/review/ignore`, { cluster_id: clusterId });
      closeSubPanels();
      onUpdated();
    } finally {
      setBusy(false);
    }
  };

  const mergeVoice = async (intoClusterId: number) => {
    if (!current) return;
    setBusy(true);
    try {
      await api.post(`/api/meetings/${meetingId}/review/merge`, {
        cluster_id: current.cluster_id,
        into_cluster_id: intoClusterId,
      });
      closeSubPanels();
      onUpdated();
    } finally {
      setBusy(false);
    }
  };

  const saveEditedPerson = async () => {
    if (!current?.person_id || !editForm.name.trim()) return;
    setBusy(true);
    try {
      await api.patch(`/api/people/${current.person_id}`, {
        name: editForm.name.trim(),
        role: editForm.role.trim(),
        company: editForm.company.trim(),
      });
      closeSubPanels();
      onUpdated();
    } finally {
      setBusy(false);
    }
  };

  const finishAll = async () => {
    setBusy(true);
    try {
      await api.post(`/api/meetings/${meetingId}/review/finish`);
      onUpdated();
      onClose();
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "Escape") {
        e.preventDefault();
        if (pickerOpen || creatingNew || merging || editingPerson) {
          closeSubPanels();
        } else {
          onClose();
        }
        return;
      }
      if (isTypingTarget(e.target) || busy || !current) return;
      if (pickerOpen || creatingNew || merging || editingPerson) return;

      const key = e.key.toLowerCase();
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSelectedIdx((i) => Math.min(items.length - 1, i + 1));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setSelectedIdx((i) => Math.max(0, i - 1));
      } else if (e.key === " ") {
        e.preventDefault();
        void playSample(current.cluster_id);
      } else if (e.key === "Enter") {
        if (current.merged_into != null || current.status === "confirmado") return;
        e.preventDefault();
        if (current.person_id) {
          void confirm({ cluster_id: current.cluster_id, person_id: current.person_id });
        } else {
          openPanel("picker");
        }
      } else if (key === "l") {
        if (current.llm_name && current.merged_into == null && current.status !== "confirmado") {
          e.preventDefault();
          void confirm({ cluster_id: current.cluster_id, mode: "llm" });
        }
      } else if (key === "o") {
        e.preventDefault();
        openPanel("picker");
      } else if (key === "n") {
        e.preventDefault();
        openPanel("new");
      } else if (key === "m") {
        if (mergeCandidates.length > 0) {
          e.preventDefault();
          openPanel("merge");
        }
      } else if (key === "i") {
        e.preventDefault();
        void ignoreVoice(current.cluster_id);
      } else if (key === "e") {
        if (current.person_id != null) {
          e.preventDefault();
          openPanel("edit");
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const filteredPeople = people.filter((p) => {
    const q = pickerQuery.trim().toLowerCase();
    if (!q) return true;
    return `${p.name} ${p.role} ${p.company}`.toLowerCase().includes(q);
  });

  return (
    <div className="border-b border-[var(--border)] bg-[var(--bg-elevated)] px-5 py-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={pendingCount > 0 ? "warning" : "success"}>
            {pendingCount > 0 ? `${pendingCount} voz(es) para confirmar` : "Tudo confirmado"}
          </Badge>
          <span className="text-xs text-[var(--text-muted)]">
            ↑/↓ troca voz · Espaço ouve 5 s · Enter confirma · L/O/N/M/I/E atalhos
          </span>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="primary" disabled={busy} onClick={finishAll}>
            <CheckCircle2 className="h-3.5 w-3.5" /> Concluir revisão
          </Button>
          <Button size="icon" variant="ghost" onClick={onClose} title="Fechar painel de revisão (Esc)">
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Lista de vozes */}
        <div className="space-y-1.5 lg:col-span-5 max-h-56 overflow-y-auto pr-1">
          {items.map((item, idx) => {
            const active = idx === selectedIdx;
            return (
              <button
                key={item.cluster_id}
                type="button"
                onClick={() => {
                  setSelectedIdx(idx);
                  closeSubPanels();
                }}
                className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left transition-colors cursor-pointer ${
                  active
                    ? "border-[var(--accent)] bg-[var(--bg-selected)]"
                    : "border-[var(--border)] bg-[var(--bg-surface)] hover:bg-[var(--bg-hover)]"
                }`}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-[var(--text)]">{item.display_name}</span>
                    <span className="text-[11px] text-[var(--text-muted)] tabular-nums">{item.minutes_text}</span>
                  </div>
                  <div className="truncate text-xs text-[var(--text-secondary)]">{item.summary}</div>
                </div>
                <Badge tone={item.pending ? "warning" : item.status === "ignorado" ? "neutral" : "success"}>
                  {item.pending ? "Pendente" : item.status}
                </Badge>
              </button>
            );
          })}
        </div>

        {/* Cartão da voz selecionada */}
        {current && (
          <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 lg:col-span-7 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-sm font-semibold text-[var(--text)]">{current.display_name}</div>
                <div className="text-xs text-[var(--text-muted)]">
                  {current.person_name ? `Pela voz: ${current.person_name}` : "Sem candidato automático pela voz"}
                  {current.similarity != null && ` (${Math.round(current.similarity * 100)}%)`}
                </div>
              </div>
              <Button size="sm" onClick={() => playSample(current.cluster_id)} title="Atalho: Espaço">
                <Play className="h-3.5 w-3.5" /> Ouvir 5 s <kbd className="ml-1 rounded bg-[var(--bg-app)] px-1 text-[10px]">Espaço</kbd>
              </Button>
            </div>

            {current.llm_text && (
              <div className="flex items-start gap-2 rounded-lg bg-[var(--info-bg)]/70 px-3 py-2 text-xs text-[var(--info)]">
                <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{current.llm_text}</span>
              </div>
            )}

            <div className="flex flex-wrap gap-2">
              {current.person_id && (
                <Button
                  size="sm"
                  variant="primary"
                  disabled={busy}
                  onClick={() => confirm({ cluster_id: current.cluster_id, person_id: current.person_id })}
                  title="Atalho: Enter"
                >
                  <Check className="h-3.5 w-3.5" /> É {current.person_name}
                </Button>
              )}
              {current.llm_name && (
                <Button
                  size="sm"
                  variant={current.person_id ? "secondary" : "primary"}
                  disabled={busy}
                  onClick={() => confirm({ cluster_id: current.cluster_id, mode: "llm" })}
                  title="Atalho: L"
                >
                  <Sparkles className="h-3.5 w-3.5" /> Aceitar “{current.llm_name}” <kbd className="ml-1 text-[10px] opacity-75">L</kbd>
                </Button>
              )}
              <Button
                size="sm"
                onClick={() => (pickerOpen ? closeSubPanels() : openPanel("picker"))}
                title="Atalho: O"
              >
                <Search className="h-3.5 w-3.5" /> Outra pessoa… <kbd className="ml-1 text-[10px] opacity-75">O</kbd>
              </Button>
              <Button
                size="sm"
                onClick={() => (creatingNew ? closeSubPanels() : openPanel("new"))}
                title="Atalho: N"
              >
                <UserPlus className="h-3.5 w-3.5" /> Nova pessoa <kbd className="ml-1 text-[10px] opacity-75">N</kbd>
              </Button>
              {mergeCandidates.length > 0 && (
                <Button
                  size="sm"
                  onClick={() => (merging ? closeSubPanels() : openPanel("merge"))}
                  title="Atalho: M"
                >
                  <GitMerge className="h-3.5 w-3.5" /> Mesclar <kbd className="ml-1 text-[10px] opacity-75">M</kbd>
                </Button>
              )}
              {current.person_id != null && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => (editingPerson ? closeSubPanels() : openPanel("edit"))}
                  title="Atalho: E"
                >
                  <Edit3 className="h-3.5 w-3.5" /> Editar <kbd className="ml-1 text-[10px] opacity-75">E</kbd>
                </Button>
              )}
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => ignoreVoice(current.cluster_id)} title="Atalho: I">
                <VolumeX className="h-3.5 w-3.5" /> Ignorar <kbd className="ml-1 text-[10px] opacity-75">I</kbd>
              </Button>
            </div>

            {/* Busca typeahead (F5.25) */}
            {pickerOpen && (
              <div className="rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] p-2.5 space-y-2">
                <input
                  autoFocus
                  value={pickerQuery}
                  onChange={(e) => setPickerQuery(e.target.value)}
                  placeholder="Filtrar por nome, cargo ou empresa…"
                  className="h-8 w-full rounded-md border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-xs"
                />
                <div className="max-h-32 overflow-y-auto space-y-1">
                  {filteredPeople.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => confirm({ cluster_id: current.cluster_id, person_id: p.id })}
                      className="flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-left text-xs hover:bg-[var(--bg-hover)] cursor-pointer"
                    >
                      <span className="font-medium text-[var(--text)]">{p.name}</span>
                      <span className="text-[var(--text-muted)]">{[p.role, p.company].filter(Boolean).join(" · ")}</span>
                    </button>
                  ))}
                  {filteredPeople.length === 0 && (
                    <button
                      type="button"
                      onClick={() => confirm({ cluster_id: current.cluster_id, mode: "new", name: pickerQuery })}
                      className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent-soft)] cursor-pointer"
                    >
                      <UserPlus className="h-3.5 w-3.5" /> Criar nova pessoa “{pickerQuery}”
                    </button>
                  )}
                </div>
              </div>
            )}

            {creatingNew && (
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] p-2.5">
                <input
                  autoFocus
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="Nome completo"
                  className="h-8 flex-1 rounded-md border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-xs"
                />
                <input
                  value={newRole}
                  onChange={(e) => setNewRole(e.target.value)}
                  placeholder="Cargo (opcional)"
                  className="h-8 w-40 rounded-md border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-xs"
                />
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!newName.trim() || busy}
                  onClick={() => confirm({ cluster_id: current.cluster_id, mode: "new", name: newName, role: newRole })}
                >
                  Confirmar
                </Button>
              </div>
            )}

            {merging && (
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] p-2.5">
                <span className="text-xs text-[var(--text-secondary)]">Mesclar esta voz com:</span>
                <select
                  value={mergeTargetId}
                  onChange={(e) => setMergeTargetId(e.target.value)}
                  className="h-8 flex-1 rounded-md border border-[var(--border)] bg-[var(--bg-surface)] px-2 text-xs"
                >
                  {mergeCandidates.map((cand) => (
                    <option key={cand.cluster_id} value={String(cand.cluster_id)}>
                      {cand.display_name} ({cand.minutes_text})
                    </option>
                  ))}
                </select>
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!mergeTargetId || busy}
                  onClick={() => void mergeVoice(Number(mergeTargetId))}
                >
                  Confirmar mescla
                </Button>
              </div>
            )}

            {editingPerson && current.person_id != null && (
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] p-2.5">
                <input
                  autoFocus
                  value={editForm.name}
                  onChange={(e) => setEditForm((f) => ({ ...f, name: e.target.value }))}
                  placeholder="Nome completo"
                  className="h-8 flex-1 rounded-md border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-xs"
                />
                <input
                  value={editForm.role}
                  onChange={(e) => setEditForm((f) => ({ ...f, role: e.target.value }))}
                  placeholder="Cargo"
                  className="h-8 w-36 rounded-md border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-xs"
                />
                <input
                  value={editForm.company}
                  onChange={(e) => setEditForm((f) => ({ ...f, company: e.target.value }))}
                  placeholder="Empresa"
                  className="h-8 w-36 rounded-md border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-xs"
                />
                <Button size="sm" variant="primary" disabled={!editForm.name.trim() || busy} onClick={saveEditedPerson}>
                  Salvar pessoa
                </Button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
