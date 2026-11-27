import { useEffect, useRef, useState } from "react";
import { Check, CheckCircle2, Play, Search, Sparkles, UserPlus, VolumeX, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { PersonItem, ReviewVoiceItem } from "../api/types";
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
  const [busy, setBusy] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const current = items[selectedIdx] || items[0] || null;
  const pendingCount = items.filter((i) => i.pending).length;

  useEffect(() => {
    const firstPending = items.findIndex((i) => i.pending);
    if (firstPending >= 0) setSelectedIdx(firstPending);
  }, [meetingId]);

  const playSample = async (clusterId: number) => {
    const url = await authMediaUrl(`/api/meetings/${meetingId}/review/sample/${clusterId}`);
    if (!audioRef.current) audioRef.current = new Audio();
    audioRef.current.src = url;
    audioRef.current.play().catch(() => {});
  };

  const confirm = async (payload: Record<string, unknown>) => {
    setBusy(true);
    try {
      await api.post(`/api/meetings/${meetingId}/review/confirm`, payload);
      setPickerOpen(false);
      setCreatingNew(false);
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

  const filteredPeople = people.filter((p) => {
    const q = pickerQuery.trim().toLowerCase();
    if (!q) return true;
    return `${p.name} ${p.role} ${p.company}`.toLowerCase().includes(q);
  });

  return (
    <div className="border-b border-[var(--border)] bg-[var(--bg-elevated)] px-5 py-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Badge tone={pendingCount > 0 ? "warning" : "success"}>
            {pendingCount > 0 ? `${pendingCount} voz(es) para confirmar` : "Tudo confirmado"}
          </Badge>
          <span className="text-xs text-[var(--text-muted)]">
            Confirme as vozes para reforçar os perfis do pyannote e liberar a ata com nomes certos.
          </span>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="primary" disabled={busy} onClick={finishAll}>
            <CheckCircle2 className="h-3.5 w-3.5" /> Concluir revisão
          </Button>
          <Button size="icon" variant="ghost" onClick={onClose} title="Fechar painel de revisão">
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
                  setPickerOpen(false);
                  setCreatingNew(false);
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
              <Button size="sm" onClick={() => playSample(current.cluster_id)}>
                <Play className="h-3.5 w-3.5" /> Ouvir 5 s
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
                >
                  <Sparkles className="h-3.5 w-3.5" /> Aceitar “{current.llm_name}”
                </Button>
              )}
              <Button
                size="sm"
                onClick={() => {
                  setPickerOpen((v) => !v);
                  setCreatingNew(false);
                }}
              >
                <Search className="h-3.5 w-3.5" /> Outra pessoa…
              </Button>
              <Button
                size="sm"
                onClick={() => {
                  setCreatingNew((v) => !v);
                  setPickerOpen(false);
                }}
              >
                <UserPlus className="h-3.5 w-3.5" /> Nova pessoa
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => ignoreVoice(current.cluster_id)}>
                <VolumeX className="h-3.5 w-3.5" /> Ignorar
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
          </div>
        )}
      </div>
    </div>
  );
}
