import { useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  AudioLines,
  CheckSquare,
  Edit3,
  ExternalLink,
  Flag,
  Lightbulb,
  MessageSquare,
  MoreHorizontal,
  Play,
  RefreshCw,
  Save,
  Search,
  Send,
  Sparkles,
  Trash2,
  Users,
} from "lucide-react";
import { api, invokeTauri, subscribeEvents } from "../api/client";
import type {
  ActionProposalItem,
  ChatMessageRow,
  MeetingDetail,
  PersonItem,
  ReviewVoiceItem,
  TimelineData,
  TranscriptRow,
} from "../api/types";
import { ActionProposalsBanner } from "../components/ActionProposalsBanner";
import { EnrollRangeModal } from "../components/EnrollRangeModal";
import { InlineReviewPanel } from "../components/InlineReviewPanel";
import { MeetingExportMenu } from "../components/MeetingExportMenu";
import { PlayerDock } from "../components/PlayerDock";
import { Badge, Button, EmptyState, MarkdownView } from "../components/Primitives";
import { TimelineView } from "../components/TimelineView";
import { formatDate, formatDuration, formatShortDate, formatStamp, formatUsd, speakerColor } from "../lib/format";

export function MeetingDetailView({
  meetingId,
  people,
  playbackRate,
  onChangeRate,
  onBack,
  onDeleted,
  initialSeekMs,
}: {
  meetingId: number;
  people: PersonItem[];
  playbackRate: number;
  onChangeRate: (r: number) => void;
  onBack: () => void;
  onDeleted: () => void;
  initialSeekMs?: number | null;
}) {
  const [detail, setDetail] = useState<MeetingDetail | null>(null);
  const [transcript, setTranscript] = useState<TranscriptRow[]>([]);
  const [hasRevised, setHasRevised] = useState(false);
  const [transcriptMode, setTranscriptMode] = useState<"revised" | "original">("revised");
  const [timeline, setTimeline] = useState<TimelineData | null>(null);
  const [reviewItems, setReviewItems] = useState<ReviewVoiceItem[]>([]);
  const [chat, setChat] = useState<ChatMessageRow[]>([]);
  const [suggestions, setSuggestions] = useState<Record<string, unknown>[]>([]);
  const [leftTab, setLeftTab] = useState<"doc" | "timeline" | "suggestions">("doc");
  const [rightTab, setRightTab] = useState<"transcript" | "chat" | "markers">("transcript");
  const [reviewOpen, setReviewOpen] = useState(false);
  const [editingMinutes, setEditingMinutes] = useState(false);
  const [minutesDraft, setMinutesDraft] = useState("");
  const [titleDraft, setTitleDraft] = useState("");
  const [trQuery, setTrQuery] = useState("");
  const [speakerFilter, setSpeakerFilter] = useState("");
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [markerNote, setMarkerNote] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [enrollDraft, setEnrollDraft] = useState<{ startSec: number; endSec: number; channel: "R" | "L" } | null>(null);
  const [toast, setToast] = useState("");
  const [cursorMs, setCursorMs] = useState(0);
  const [seekTarget, setSeekTarget] = useState<{ ms: number | null; nonce: number }>({
    ms: initialSeekMs ?? null,
    nonce: initialSeekMs != null ? 1 : 0,
  });

  const loadAll = async () => {
    const [d, tr, tl, rev, ch, sg] = await Promise.all([
      api.get<MeetingDetail>(`/api/meetings/${meetingId}`),
      api.get<{ has_revised: boolean; rows: TranscriptRow[] }>(`/api/meetings/${meetingId}/transcript?mode=${transcriptMode}`),
      api.get<TimelineData>(`/api/meetings/${meetingId}/timeline`),
      api.get<{ items: ReviewVoiceItem[] }>(`/api/meetings/${meetingId}/review`),
      api.get<{ messages: ChatMessageRow[] }>(`/api/meetings/${meetingId}/chat`),
      api.get<{ suggestions: Record<string, unknown>[] }>(`/api/meetings/${meetingId}/suggestions`),
    ]);
    setDetail(d);
    setTitleDraft(d.title);
    setMinutesDraft(d.summaries.minutes?.text || "");
    setTranscript(tr.rows);
    setHasRevised(tr.has_revised);
    setTimeline(tl);
    setReviewItems(rev.items);
    setChat(ch.messages);
    setSuggestions(sg.suggestions);
  };

  useEffect(() => {
    loadAll();
  }, [meetingId, transcriptMode]);

  useEffect(() => {
    let unsub: (() => void) | null = null;
    subscribeEvents((name, data) => {
      if (name === "meetings.changed" && (data.meeting_id == null || Number(data.meeting_id) === meetingId)) {
        void loadAll();
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => unsub?.();
  }, [meetingId, transcriptMode]);

  const seek = (ms: number) => setSeekTarget((prev) => ({ ms, nonce: prev.nonce + 1 }));

  const flash = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast(""), 3200);
  };

  const saveTitle = async () => {
    if (!detail || titleDraft.trim() === detail.title) return;
    const updated = await api.patch<MeetingDetail>(`/api/meetings/${meetingId}`, { title: titleDraft.trim() });
    setDetail(updated);
    flash("Título salvo");
  };

  const saveMinutes = async () => {
    const updated = await api.put<MeetingDetail>(`/api/meetings/${meetingId}/summaries/minutes`, { text: minutesDraft });
    setDetail(updated);
    setEditingMinutes(false);
    flash("Ata atualizada");
  };

  const requestGen = async (species: "minutes" | "summary") => {
    const res = await api.post<{ outcome: string; refused?: string }>(`/api/meetings/${meetingId}/generate`, {
      species,
      mode: detail && detail.pending_voices > 0 ? "names" : "now",
    });
    flash(res.refused || `Pedido registrado (${res.outcome})`);
    loadAll();
  };

  const setActionStatus = async (actionId: number, status: "aberta" | "feita" | "descartada") => {
    await api.patch(`/api/actions/${actionId}`, { status });
    await loadAll();
  };

  const acceptProposal = async (proposal: ActionProposalItem) => {
    await api.post(`/api/meetings/${meetingId}/proposals/${proposal.action_id}/accept`, {
      status: proposal.status,
    });
    flash(proposal.status === "descartada" ? "Ação anterior marcada como descartada" : "Ação anterior marcada como feita");
    await loadAll();
  };

  const ignoreProposal = async (proposal: ActionProposalItem) => {
    await api.post(`/api/meetings/${meetingId}/proposals/${proposal.action_id}/ignore`, {});
    flash("Sugestão de reconciliação ignorada");
    await loadAll();
  };

  const sendChat = async () => {
    if (!chatInput.trim() || chatBusy) return;
    setChatBusy(true);
    try {
      const res = await api.post<{ messages: ChatMessageRow[]; error?: string }>(`/api/meetings/${meetingId}/chat`, {
        question: chatInput.trim(),
      });
      setChat(res.messages);
      setChatInput("");
      if (res.error) flash(res.error);
    } finally {
      setChatBusy(false);
    }
  };

  const addMarker = async () => {
    if (!markerNote.trim()) return;
    await api.post(`/api/meetings/${meetingId}/markers`, { t_ms: cursorMs, note: markerNote.trim() });
    setMarkerNote("");
    loadAll();
    flash(`Marcador salvo em [${formatStamp(cursorMs)}]`);
  };

  const speakers = useMemo(() => Array.from(new Set(transcript.map((r) => r.name))), [transcript]);
  const filteredTranscript = useMemo(() => {
    const q = trQuery.trim().toLowerCase();
    return transcript.filter((r) => {
      if (speakerFilter && r.name !== speakerFilter) return false;
      if (q && !`${r.name} ${r.text}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [speakerFilter, trQuery, transcript]);

  if (!detail) {
    return <div className="p-8 text-sm text-[var(--text-muted)]">Carregando reunião…</div>;
  }

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Cabeçalho compacto */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] bg-[var(--bg-surface)] px-5 py-3">
        <div className="flex min-w-0 flex-1 items-center gap-3">
          <Button size="icon" variant="ghost" onClick={onBack} title="Voltar para reuniões">
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div className="min-w-0 flex-1">
            <input
              value={titleDraft}
              onChange={(e) => setTitleDraft(e.target.value)}
              onBlur={saveTitle}
              onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
              className="w-full truncate rounded-md bg-transparent px-1 text-base font-semibold text-[var(--text)] hover:bg-[var(--bg-hover)] focus:bg-[var(--bg-app)]"
            />
            <div className="mt-0.5 flex flex-wrap items-center gap-2 px-1 text-xs text-[var(--text-muted)]">
              <span>{formatDate(detail.started_at)}</span>
              <span>·</span>
              <span className="tabular-nums">{formatDuration(detail.duration_ms)}</span>
              <span>·</span>
              <span>{detail.language}</span>
              {detail.cost_usd > 0 && (
                <>
                  <span>·</span>
                  <span className="tabular-nums">{formatUsd(detail.cost_usd)}</span>
                </>
              )}
              {detail.pending_voices > 0 && (
                <button type="button" onClick={() => setReviewOpen((v) => !v)} className="cursor-pointer">
                  <Badge tone="warning">{detail.pending_voices} voz(es) para confirmar</Badge>
                </button>
              )}
            </div>
          </div>
        </div>

        <div className="relative flex items-center gap-2">
          {toast && <Badge tone="info">{toast}</Badge>}
          {detail.total_voices > 0 && (
            <Button size="sm" variant={detail.pending_voices > 0 ? "primary" : "secondary"} onClick={() => setReviewOpen((v) => !v)}>
              <Users className="h-3.5 w-3.5" /> {reviewOpen ? "Ocultar revisão" : "Revisar vozes"}
            </Button>
          )}
          <MeetingExportMenu meetingId={meetingId} onOpenReview={() => setReviewOpen(true)} onFlash={flash} />
          <Button
            size="icon"
            variant="ghost"
            title="Abrir em nova janela"
            onClick={() => {
              invokeTauri("open_meeting_window", { meetingId }).then((res) => {
                if (res === null) window.open(`${window.location.origin}/#/meeting/${meetingId}`, "_blank");
              });
            }}
          >
            <ExternalLink className="h-4 w-4" />
          </Button>
          <Button size="icon" variant="ghost" onClick={() => setMenuOpen((v) => !v)} title="Mais ações">
            <MoreHorizontal className="h-4 w-4" />
          </Button>
          {menuOpen && (
            <div className="absolute right-0 top-10 z-30 w-56 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-1.5 shadow-[var(--shadow-md)]">
              <button
                type="button"
                onClick={() => {
                  setMenuOpen(false);
                  const start = Math.max(0, Math.floor(cursorMs / 1000));
                  setEnrollDraft({ startSec: start, endSec: start + 5, channel: "R" });
                }}
                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs hover:bg-[var(--bg-hover)] cursor-pointer"
              >
                <AudioLines className="h-3.5 w-3.5" /> Cadastrar voz de trecho livre…
              </button>
              <button
                type="button"
                onClick={async () => {
                  setMenuOpen(false);
                  const res = await api.post<{ message: string }>(`/api/meetings/${meetingId}/reprocess`);
                  flash(res.message || "Reprocessamento enfileirado");
                }}
                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs hover:bg-[var(--bg-hover)] cursor-pointer"
              >
                <RefreshCw className="h-3.5 w-3.5" /> Reprocessar reunião
              </button>
              {detail.has_screen && (
                <button
                  type="button"
                  onClick={async () => {
                    setMenuOpen(false);
                    await api.del(`/api/meetings/${meetingId}/screen`);
                    flash("Gravação de tela removida");
                    loadAll();
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs text-[var(--warning)] hover:bg-[var(--bg-hover)] cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" /> Apagar tela desta reunião
                </button>
              )}
              <button
                type="button"
                onClick={async () => {
                  setMenuOpen(false);
                  if (!window.confirm(`Excluir permanentemente “${detail.title}”? Perfis de voz serão mantidos.`)) return;
                  await api.del(`/api/meetings/${meetingId}`);
                  onDeleted();
                }}
                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs text-[var(--danger)] hover:bg-[var(--danger-bg)] cursor-pointer"
              >
                <Trash2 className="h-3.5 w-3.5" /> Excluir reunião
              </button>
            </div>
          )}
        </div>
      </header>

      {/* Revisão inline de falantes (U-199) */}
      {reviewOpen && (
        <InlineReviewPanel
          meetingId={meetingId}
          items={reviewItems}
          people={people}
          onUpdated={loadAll}
          onClose={() => setReviewOpen(false)}
        />
      )}

      {/* Split View (U-198) */}
      <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-[var(--border)] lg:grid-cols-12 lg:divide-x lg:divide-y-0">
        {/* Painel Esquerdo: Documento (Ata/Resumo/Ações), Linha do Tempo, Sugestões */}
        <section className="flex min-h-0 flex-col lg:col-span-7">
          <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-2">
            <div className="flex gap-1">
              {([
                { id: "doc", label: "Resumo & Ata" },
                { id: "timeline", label: "Linha do tempo" },
                { id: "suggestions", label: `Sugestões (${suggestions.length})` },
              ] as const).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setLeftTab(t.id)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                    leftTab === t.id
                      ? "bg-[var(--bg-selected)] text-[var(--accent)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            {leftTab === "doc" && (
              <div className="flex items-center gap-1.5">
                {detail.summaries.minutes ? (
                  editingMinutes ? (
                    <Button size="sm" variant="primary" onClick={saveMinutes}>
                      <Save className="h-3.5 w-3.5" /> Salvar ata
                    </Button>
                  ) : (
                    <Button size="sm" variant="ghost" onClick={() => setEditingMinutes(true)}>
                      <Edit3 className="h-3.5 w-3.5" /> Editar
                    </Button>
                  )
                ) : (
                  <Button size="sm" variant="primary" onClick={() => requestGen("minutes")}>
                    <Sparkles className="h-3.5 w-3.5" /> Gerar ata e ações
                  </Button>
                )}
                {!detail.summaries.executive && (
                  <Button size="sm" variant="ghost" onClick={() => requestGen("summary")}>
                    Gerar resumo
                  </Button>
                )}
              </div>
            )}
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-4">
            {leftTab === "doc" && (
              <>
                {(detail.status === "gravada" || detail.status === "interrompida") && transcript.length === 0 && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border-strong)] bg-[var(--info-bg)]/60 px-4 py-3 text-xs">
                    <span className="text-[var(--text)]">
                      Aguardando processamento na fila (diarização, vozes e transcrição).
                    </span>
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={async () => {
                        await api.post("/api/queue/kick");
                        flash("Processamento disparado na fila");
                      }}
                    >
                      <Play className="h-3.5 w-3.5" /> Processar agora
                    </Button>
                  </div>
                )}
                {detail.summaries.pre_summary && (
                  <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-4">
                    <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">Pré-resumo</div>
                    <MarkdownView text={detail.summaries.pre_summary.text} onSeek={seek} />
                  </div>
                )}

                {detail.summaries.executive && (
                  <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-4">
                    <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">Resumo executivo</div>
                    <MarkdownView text={detail.summaries.executive.text} onSeek={seek} />
                  </div>
                )}

                {detail.summaries.minutes ? (
                  <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-5">
                    <div className="mb-3 flex items-center justify-between">
                      <span className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">Ata da reunião</span>
                      {detail.summaries.minutes.model && (
                        <span className="text-[11px] text-[var(--text-muted)]">{detail.summaries.minutes.model}</span>
                      )}
                    </div>
                    {editingMinutes ? (
                      <textarea
                        value={minutesDraft}
                        onChange={(e) => setMinutesDraft(e.target.value)}
                        rows={14}
                        className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] p-3 font-mono text-xs leading-relaxed"
                      />
                    ) : (
                      <MarkdownView text={detail.summaries.minutes.text} onSeek={seek} />
                    )}
                  </div>
                ) : (
                  <EmptyState
                    icon={<Sparkles className="h-5 w-5" />}
                    title="Ata ainda não gerada"
                    description="Atas e ações saem sob demanda para você controlar o custo da IA e esperar a revisão de vozes."
                    action={
                      <Button variant="primary" onClick={() => requestGen("minutes")}>
                        <Sparkles className="h-4 w-4" /> Gerar ata e ações
                      </Button>
                    }
                  />
                )}

                {/* Propostas de reconciliação de ações anteriores (U-193) */}
                <ActionProposalsBanner
                  proposals={detail.action_proposals || []}
                  onAccept={acceptProposal}
                  onIgnore={ignoreProposal}
                  onSeek={seek}
                />

                {/* Ações da reunião */}
                {detail.actions.length > 0 && (
                  <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-4">
                    <div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                      <CheckSquare className="h-3.5 w-3.5" /> Ações ({detail.actions.length})
                    </div>
                    <div className="space-y-2">
                      {detail.actions.map((a) => {
                        const done = a.status === "feita";
                        const struck = a.status === "feita" || a.status === "descartada";
                        return (
                          <div
                            key={a.id}
                            className="flex items-start justify-between gap-3 rounded-lg border border-[var(--border)] px-3 py-2"
                          >
                            <label className="flex flex-1 items-start gap-2.5 cursor-pointer">
                              <input
                                type="checkbox"
                                checked={done}
                                onChange={() => setActionStatus(a.id, done ? "aberta" : "feita")}
                                className="mt-1 h-4 w-4 accent-[var(--accent)]"
                              />
                              <span className={`text-sm ${struck ? "line-through text-[var(--text-muted)]" : "text-[var(--text)]"}`}>
                                {a.text}
                                <span className="mt-0.5 block text-xs text-[var(--text-muted)]">
                                  {a.owner || a.owner_text || "Sem dono"} · {formatShortDate(a.due)}
                                </span>
                              </span>
                            </label>
                            <div className="flex shrink-0 items-center gap-1.5">
                              <select
                                value={a.status}
                                onChange={(e) => setActionStatus(a.id, e.target.value as "aberta" | "feita" | "descartada")}
                                aria-label="Estado da ação"
                                className="h-7 rounded-md border border-[var(--border)] bg-[var(--bg-app)] px-2 text-xs text-[var(--text-secondary)]"
                              >
                                <option value="aberta">aberta</option>
                                <option value="feita">feita</option>
                                <option value="descartada">descartada</option>
                              </select>
                              {a.t_ms != null && (
                                <button
                                  type="button"
                                  onClick={() => seek(a.t_ms!)}
                                  className="rounded bg-[var(--accent-soft)] px-2 py-0.5 font-mono text-xs text-[var(--accent)] cursor-pointer tabular-nums"
                                >
                                  [{formatStamp(a.t_ms)}]
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </>
            )}

            {leftTab === "timeline" && <TimelineView data={timeline} cursorMs={cursorMs} onSeek={seek} />}

            {leftTab === "suggestions" &&
              (suggestions.length === 0 ? (
                <EmptyState
                  icon={<Lightbulb className="h-5 w-5" />}
                  title="Nenhuma sugestão ao vivo nesta reunião"
                  description="As sugestões pedidas durante a gravação ficam registradas aqui com suas avaliações."
                />
              ) : (
                <div className="space-y-3">
                  {suggestions.map((sg) => (
                    <div key={String(sg.id)} className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-4">
                      <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
                        <span>Modo: {String(sg.mode)} · até [{formatStamp(Number(sg.t_until_ms || 0))}]</span>
                        <span>{formatUsd(Number(sg.cost_usd || 0))}</span>
                      </div>
                      <div className="mt-2 space-y-2">
                        {((sg.options as Record<string, unknown>[]) || []).map((opt) => (
                          <div key={String(opt.id)} className="rounded-lg bg-[var(--bg-app)] p-2.5 text-sm">
                            <Badge tone="accent" className="mb-1">{String(opt.kind)}</Badge>
                            <p className="m-0 text-[var(--text)]">{String(opt.text)}</p>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              ))}
          </div>
        </section>

        {/* Painel Direito: Transcrição, Chat da Reunião, Marcadores */}
        <aside className="flex min-h-0 flex-col bg-[var(--bg-app)]/50 lg:col-span-5">
          <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-2">
            <div className="flex gap-1">
              {([
                { id: "transcript", label: "Transcrição", icon: Play },
                { id: "chat", label: "Chat", icon: MessageSquare },
                { id: "markers", label: `Marcadores (${detail.markers.length})`, icon: Flag },
              ] as const).map(({ id, label, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setRightTab(id)}
                  className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer ${
                    rightTab === id
                      ? "bg-[var(--bg-selected)] text-[var(--accent)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" /> {label}
                </button>
              ))}
            </div>
            {rightTab === "transcript" && hasRevised && (
              <button
                type="button"
                onClick={() => setTranscriptMode((m) => (m === "revised" ? "original" : "revised"))}
                className="text-xs font-medium text-[var(--accent)] hover:underline cursor-pointer"
              >
                {transcriptMode === "revised" ? "Ver original" : "Ver revisada"}
              </button>
            )}
          </div>

          {rightTab === "transcript" && (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="flex items-center gap-2 border-b border-[var(--border)] px-4 py-2">
                <div className="relative flex-1">
                  <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                  <input
                    value={trQuery}
                    onChange={(e) => setTrQuery(e.target.value)}
                    placeholder="Filtrar falas…"
                    className="h-7 w-full rounded-md border border-[var(--border)] bg-[var(--bg-surface)] pl-8 pr-2 text-xs"
                  />
                </div>
                <select
                  value={speakerFilter}
                  onChange={(e) => setSpeakerFilter(e.target.value)}
                  className="h-7 rounded-md border border-[var(--border)] bg-[var(--bg-surface)] px-2 text-xs"
                >
                  <option value="">Todos os falantes</option>
                  {speakers.map((s) => (
                    <option key={s} value={s}>{s}</option>
                  ))}
                </select>
              </div>

              <div className="min-h-0 flex-1 overflow-y-auto p-3 space-y-1.5">
                {filteredTranscript.length === 0 ? (
                  <p className="p-4 text-center text-xs text-[var(--text-muted)]">Nenhuma fala encontrada.</p>
                ) : (
                  filteredTranscript.map((row) => {
                    const active = cursorMs >= row.t_start_ms && cursorMs <= row.t_end_ms;
                    const startSec = Math.max(0, Math.floor(row.t_start_ms / 1000));
                    const endSec = Math.max(startSec + 1, Math.ceil(row.t_end_ms / 1000));
                    return (
                      <div
                        key={row.segment_id}
                        role="button"
                        tabIndex={0}
                        onClick={() => seek(row.play_from_ms)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") seek(row.play_from_ms);
                        }}
                        className={`block w-full rounded-xl border px-3 py-2 text-left transition-colors cursor-pointer ${
                          active
                            ? "border-[var(--accent)] bg-[var(--bg-selected)]"
                            : "border-transparent bg-[var(--bg-surface)]/80 hover:border-[var(--border)] hover:bg-[var(--bg-surface)]"
                        }`}
                      >
                        <div className="mb-0.5 flex items-center justify-between gap-2 text-xs">
                          <span className="flex items-center gap-1.5 font-semibold text-[var(--text)]">
                            <span className="h-2 w-2 rounded-full" style={{ background: speakerColor(row.name) }} />
                            {row.name}
                            {row.role && <span className="font-normal text-[var(--text-muted)]">· {row.role}</span>}
                          </span>
                          <span className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setEnrollDraft({
                                  startSec,
                                  endSec,
                                  channel: row.channel === "L" ? "L" : "R",
                                });
                              }}
                              title="Cadastrar voz deste trecho livre"
                              className="rounded px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--accent)] cursor-pointer"
                            >
                              Cadastrar voz
                            </button>
                            <span className="font-mono text-[11px] text-[var(--text-muted)] tabular-nums">{row.stamp}</span>
                          </span>
                        </div>
                        <p className="m-0 text-sm text-[var(--text-secondary)]">{row.text}</p>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          )}

          {rightTab === "chat" && (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-3">
                {chat.length === 0 ? (
                  <EmptyState
                    icon={<MessageSquare className="h-5 w-5" />}
                    title="Converse com esta reunião"
                    description="Pergunte decisões, objeções ou detalhes citados — as respostas trazem links [mm:ss] clicáveis."
                  />
                ) : (
                  chat.map((m) => (
                    <div
                      key={m.id}
                      className={`rounded-xl px-3.5 py-2.5 text-sm ${
                        m.role === "user"
                          ? "ml-8 bg-[var(--accent)] text-[var(--on-accent)]"
                          : "mr-4 border border-[var(--border)] bg-[var(--bg-surface)]"
                      }`}
                    >
                      {m.role === "user" ? m.text : <MarkdownView text={m.text} onSeek={seek} />}
                    </div>
                  ))
                )}
              </div>
              <div className="flex gap-2 border-t border-[var(--border)] p-3">
                <input
                  value={chatInput}
                  onChange={(e) => setChatInput(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && sendChat()}
                  placeholder="Pergunte sobre esta reunião…"
                  className="h-9 flex-1 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm"
                />
                <Button variant="primary" disabled={chatBusy || !chatInput.trim()} onClick={sendChat}>
                  <Send className="h-4 w-4" />
                </Button>
              </div>
            </div>
          )}

          {rightTab === "markers" && (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-2">
                {detail.markers.length === 0 ? (
                  <EmptyState
                    icon={<Flag className="h-5 w-5" />}
                    title="Sem marcadores"
                    description="Crie marcadores durante a gravação ou abaixo no instante atual do player."
                  />
                ) : (
                  detail.markers.map((mk) => (
                    <button
                      key={mk.id}
                      type="button"
                      onClick={() => seek(Math.max(0, mk.t_ms - 150))}
                      className="flex w-full items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-left hover:border-[var(--accent)] cursor-pointer"
                    >
                      <span className="text-sm text-[var(--text)]">{mk.note || "(sem nota)"}</span>
                      <Badge tone="warning" className="font-mono tabular-nums">[{formatStamp(mk.t_ms)}]</Badge>
                    </button>
                  ))
                )}
              </div>
              <div className="flex gap-2 border-t border-[var(--border)] p-3">
                <input
                  value={markerNote}
                  onChange={(e) => setMarkerNote(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && addMarker()}
                  placeholder={`Novo marcador em [${formatStamp(cursorMs)}]…`}
                  className="h-9 flex-1 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm"
                />
                <Button variant="primary" disabled={!markerNote.trim()} onClick={addMarker}>
                  <Flag className="h-3.5 w-3.5" /> Marcar
                </Button>
              </div>
            </div>
          )}
        </aside>
      </div>

      <PlayerDock
        meetingId={meetingId}
        durationMs={detail.duration_ms || 0}
        seekToMs={seekTarget.ms}
        seekNonce={seekTarget.nonce}
        playbackRate={playbackRate}
        onChangeRate={onChangeRate}
        onTimeUpdate={setCursorMs}
        shortcutsEnabled={!reviewOpen && !editingMinutes && !enrollDraft}
      />

      {enrollDraft && (
        <EnrollRangeModal
          people={people}
          fixedMeeting={{ id: meetingId, title: detail.title, duration_ms: detail.duration_ms }}
          initialStartSec={enrollDraft.startSec}
          initialEndSec={enrollDraft.endSec}
          initialChannel={enrollDraft.channel}
          onClose={() => setEnrollDraft(null)}
          onEnqueued={(msg) => {
            setEnrollDraft(null);
            flash(msg);
          }}
        />
      )}
    </div>
  );
}
