import { useEffect, useState } from "react";
import { Database, MessageSquarePlus, Send, Sparkles, ThumbsDown, ThumbsUp } from "lucide-react";
import { api } from "../api/client";
import type { ChatMessageRow } from "../api/types";
import { Badge, Button, EmptyState, MarkdownView } from "../components/Primitives";
import { formatDate, formatUsd } from "../lib/format";

interface ThreadSummary {
  id: number;
  title: string | null;
  created_at: string;
  messages: number;
}

const STARTERS = [
  "Quais ações estão atrasadas por responsável?",
  "Quantas reuniões fiz este mês e qual foi o custo da IA?",
  "Quais decisões importantes foram tomadas nas últimas reuniões?",
];

export function AskBasePage({
  onOpenMeeting,
}: {
  onOpenMeeting: (meetingId: number, seekMs?: number | null) => void;
}) {
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessageRow[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [sqlResult, setSqlResult] = useState<{ key: string; columns: string[]; rows: unknown[][]; error?: string | null } | null>(null);

  const loadThreads = async () => {
    const res = await api.get<{ threads: ThreadSummary[] }>("/api/ask/threads");
    setThreads(res.threads);
    if (activeId === null && res.threads.length > 0) {
      setActiveId(res.threads[0].id);
    }
  };

  const loadMessages = async (tid: number) => {
    const res = await api.get<{ messages: ChatMessageRow[] }>(`/api/ask/threads/${tid}`);
    setMessages(res.messages);
  };

  useEffect(() => {
    loadThreads();
  }, []);

  useEffect(() => {
    if (activeId !== null) loadMessages(activeId);
    else setMessages([]);
  }, [activeId]);

  const newThread = async (initialTitle?: string) => {
    const res = await api.post<{ id: number }>("/api/ask/threads", { title: initialTitle || "Nova conversa" });
    await loadThreads();
    setActiveId(res.id);
    return res.id;
  };

  const ask = async (questionText?: string) => {
    const q = (questionText ?? input).trim();
    if (!q || sending) return;
    setSending(true);
    setInput("");
    try {
      const tid = activeId ?? (await newThread(q.slice(0, 70)));
      const res = await api.post<{ thread: { messages: ChatMessageRow[] } }>(`/api/ask/threads/${tid}/messages`, {
        question: q,
      });
      setMessages(res.thread.messages);
      await loadThreads();
    } finally {
      setSending(false);
    }
  };

  const rate = async (msgId: number, rating: number) => {
    await api.patch(`/api/ask/messages/${msgId}/rating`, { rating });
    if (activeId !== null) loadMessages(activeId);
  };

  const inspectSql = async (key: string, sql: string, params?: unknown[]) => {
    if (sqlResult?.key === key) {
      setSqlResult(null);
      return;
    }
    const res = await api.post<{ columns: string[]; rows: unknown[][]; error?: string | null }>("/api/ask/query", {
      sql,
      params: params || [],
    });
    setSqlResult({ key, ...res });
  };

  return (
    <div className="grid h-full grid-cols-1 overflow-hidden md:grid-cols-12">
      {/* Conversas */}
      <aside className="flex flex-col border-r border-[var(--border)] bg-[var(--bg-surface)]/60 md:col-span-4 lg:col-span-3">
        <div className="flex items-center justify-between border-b border-[var(--border)] p-3">
          <span className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">Conversas</span>
          <Button size="sm" onClick={() => newThread()}>
            <MessageSquarePlus className="h-3.5 w-3.5" /> Nova
          </Button>
        </div>
        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {threads.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveId(t.id)}
              className={`block w-full rounded-lg px-3 py-2 text-left transition-colors cursor-pointer ${
                activeId === t.id
                  ? "bg-[var(--bg-selected)] text-[var(--accent)]"
                  : "hover:bg-[var(--bg-hover)] text-[var(--text)]"
              }`}
            >
              <div className="truncate text-sm font-medium">{t.title || `Conversa #${t.id}`}</div>
              <div className="text-[11px] text-[var(--text-muted)]">{formatDate(t.created_at)}</div>
            </button>
          ))}
        </div>
      </aside>

      {/* Área do chat */}
      <section className="flex min-h-0 flex-col md:col-span-8 lg:col-span-9">
        <div className="min-h-0 flex-1 overflow-y-auto p-6 space-y-4">
          {messages.length === 0 ? (
            <div className="mx-auto max-w-2xl space-y-5 pt-10">
              <EmptyState
                icon={<Sparkles className="h-5 w-5" />}
                title="Pergunte à sua base de reuniões"
                description="O assistente combina consultas SQL somente leitura com busca semântica e cita os trechos exatos."
              />
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                {STARTERS.map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => ask(s)}
                    className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-3 text-left text-xs text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--text)] cursor-pointer"
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-4">
              {messages.map((m) => (
                <div
                  key={m.id}
                  className={`rounded-2xl px-4 py-3 ${
                    m.role === "user"
                      ? "ml-12 bg-[var(--accent)] text-[var(--on-accent)]"
                      : "border border-[var(--border)] bg-[var(--bg-surface)]"
                  }`}
                >
                  {m.role === "user" ? (
                    <p className="m-0 text-sm">{m.text}</p>
                  ) : (
                    <div className="space-y-3">
                      <MarkdownView text={m.text} />

                      {/* Citações clicáveis */}
                      {m.citations.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {m.citations.map((c, idx) =>
                            c.meeting_id ? (
                              <button
                                key={idx}
                                type="button"
                                onClick={() => onOpenMeeting(c.meeting_id!, c.t_ms)}
                                className="rounded-md bg-[var(--accent-soft)] px-2 py-0.5 text-xs font-medium text-[var(--accent)] hover:underline cursor-pointer"
                              >
                                {c.alias || `Reunião #${c.meeting_id}`}
                              </button>
                            ) : null,
                          )}
                        </div>
                      )}

                      {/* Ver dados SQL inline (U-097) + aviso lexical (U-194) */}
                      {(() => {
                        const rodadas = m.trace?.rodadas || [];
                        const queriesFromRodadas = rodadas.flatMap((r, ri) =>
                          (r.itens || [])
                            .map((item, ii) => ({ item, ri, ii }))
                            .filter(({ item }) => item.tipo === "consulta" && item.sql && item.status === "ok"),
                        );
                        const legacyQueries = (m.trace?.rounds || []).flatMap((r, ri) =>
                          (r.queries || []).map((q, qi) => ({
                            item: { sql: q.sql, params: q.params, linhas: q.rows },
                            ri,
                            ii: qi,
                          })),
                        );
                        const queries = queriesFromRodadas.length > 0 ? queriesFromRodadas : legacyQueries;
                        const lexicalOnly = rodadas.some((r) =>
                          (r.itens || []).some((item) => item.tipo === "busca" && item.status === "ok" && item.hibrida === false),
                        );
                        if (queries.length === 0 && !lexicalOnly) return null;
                        return (
                          <div className="space-y-2">
                            <div className="flex flex-wrap items-center gap-1.5">
                              {lexicalOnly && <Badge tone="warning">Busca só por palavras</Badge>}
                              {queries.map(({ item, ri, ii }) => {
                                const key = `${m.id}-${ri}-${ii}`;
                                return (
                                  <Button key={key} size="sm" variant="ghost" onClick={() => inspectSql(key, item.sql!, item.params)}>
                                    <Database className="h-3.5 w-3.5" /> Ver dados ({item.linhas ?? 0} linhas)
                                  </Button>
                                );
                              })}
                            </div>
                            {sqlResult && sqlResult.key.startsWith(`${m.id}-`) && (
                              <div className="overflow-x-auto rounded-lg border border-[var(--border)] bg-[var(--bg-app)] p-2">
                                {sqlResult.error ? (
                                  <p className="text-xs text-[var(--danger)]">{sqlResult.error}</p>
                                ) : (
                                  <table className="w-full text-left text-xs">
                                    <thead>
                                      <tr className="border-b border-[var(--border)] text-[var(--text-muted)]">
                                        {sqlResult.columns.map((col) => (
                                          <th key={col} className="px-2 py-1 font-medium">{col}</th>
                                        ))}
                                      </tr>
                                    </thead>
                                    <tbody>
                                      {sqlResult.rows.slice(0, 30).map((row, rIdx) => (
                                        <tr key={rIdx} className="border-b border-[var(--border)]/50">
                                          {row.map((cell, cIdx) => (
                                            <td key={cIdx} className="px-2 py-1 text-[var(--text-secondary)]">
                                              {String(cell ?? "")}
                                            </td>
                                          ))}
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })()}

                      {/* Rodapé da resposta: custo + Citação certa? (U-027) */}
                      <div className="flex items-center justify-between border-t border-[var(--border)] pt-2 text-[11px] text-[var(--text-muted)]">
                        <span>
                          {m.model || ""} {m.cost_usd ? `· ${formatUsd(m.cost_usd)}` : ""}
                        </span>
                        <div className="flex items-center gap-1.5">
                          <span>Citação certa?</span>
                          <button
                            type="button"
                            onClick={() => rate(m.id, 1)}
                            className={`rounded p-1 cursor-pointer ${m.rating === 1 ? "bg-[var(--success-bg)] text-[var(--success)]" : "hover:bg-[var(--bg-hover)]"}`}
                          >
                            <ThumbsUp className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => rate(m.id, 0)}
                            className={`rounded p-1 cursor-pointer ${m.rating === 0 ? "bg-[var(--danger-bg)] text-[var(--danger)]" : "hover:bg-[var(--bg-hover)]"}`}
                          >
                            <ThumbsDown className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              ))}
              {sending && <Badge tone="info">Consultando reuniões…</Badge>}
            </div>
          )}
        </div>

        <div className="border-t border-[var(--border)] bg-[var(--bg-surface)] p-4">
          <div className="mx-auto flex max-w-3xl gap-2">
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && ask()}
              placeholder="Pergunte sobre qualquer reunião, decisão, pessoa ou custo…"
              className="h-10 flex-1 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-app)] px-3.5 text-sm"
            />
            <Button variant="primary" disabled={sending || !input.trim()} onClick={() => ask()} className="h-10 px-4">
              <Send className="h-4 w-4" /> Perguntar
            </Button>
          </div>
        </div>
      </section>
    </div>
  );
}
