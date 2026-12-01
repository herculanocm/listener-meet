import { useCallback, useEffect, useState } from "react";
import { Database, MessageSquarePlus, Send, Sparkles, ThumbsDown, ThumbsUp } from "lucide-react";
import { api, NO_TIMEOUT } from "../api/client";
import type { ChatMessageRow } from "../api/types";
import { Badge, Button, EmptyState, InlineError, MarkdownView, Skeleton } from "../components/Primitives";
import { formatDate, formatUsd, plural } from "../lib/format";

interface ThreadSummary { id: number; title: string | null; created_at: string; messages: number; }
interface SqlResultState { key: string; columns: string[]; rows: unknown[][]; error?: string | null; }
interface PendingAskState { question: string; error: string | null; }

const STARTERS = [
  "Quais ações estão atrasadas por responsável?",
  "Quantas reuniões fiz este mês e qual foi o custo da IA?",
  "Quais decisões importantes foram tomadas nas últimas reuniões?",
];

function extractSqlQueries(m: ChatMessageRow) {
  const rodadas = m.trace?.rodadas || [];
  const fromRodadas = rodadas.flatMap((r, ri) =>
    (r.itens || []).map((item, ii) => ({ item, ri, ii })).filter(({ item }) => item.tipo === "consulta" && item.sql && item.status === "ok"),
  );
  if (fromRodadas.length > 0) return { queries: fromRodadas, rodadas };
  const legacy = (m.trace?.rounds || []).flatMap((r, ri) =>
    (r.queries || []).map((q, qi) => ({ item: { sql: q.sql, params: q.params, linhas: q.rows }, ri, ii: qi })),
  );
  return { queries: legacy, rodadas };
}

function AskThreadsSidebar({ threads, activeId, loading, error, onSelect, onNew, onRetry }: {
  threads: ThreadSummary[]; activeId: number | null; loading: boolean; error: string;
  onSelect: (id: number) => void; onNew: () => void; onRetry: () => void;
}) {
  return (
    <aside className="flex max-h-44 flex-col border-b border-[var(--border)] bg-[var(--bg-layer-alt)] md:col-span-4 md:max-h-none md:border-r md:border-b-0 lg:col-span-3">
      <div className="flex items-center justify-between border-b border-[var(--border)] p-3">
        <span className="text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--text-muted)]">Conversas</span>
        <Button size="sm" onClick={onNew}><MessageSquarePlus className="h-3.5 w-3.5" /> Nova</Button>
      </div>
      <div className="flex-1 space-y-1 overflow-y-auto p-2">
        {error && <InlineError message={error} onRetry={onRetry} />}
        {loading && threads.length === 0 && <Skeleton lines={4} className="p-2" />}
        {threads.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => onSelect(t.id)}
            className={`block w-full rounded-[4px] px-3 py-2 text-left transition-colors cursor-pointer ${
              activeId === t.id ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            <div className="truncate text-sm leading-5 font-medium">{t.title || `Conversa #${t.id}`}</div>
            <div className="text-xs leading-4 text-[var(--text-muted)]">{formatDate(t.created_at)}</div>
          </button>
        ))}
      </div>
    </aside>
  );
}

function SqlResultTable({ sqlResult }: { sqlResult: SqlResultState }) {
  return (
    <div className="overflow-x-auto rounded-[8px] border border-[var(--border)] bg-[var(--bg-app)] p-2">
      {sqlResult.error ? (
        <p className="m-0 text-xs leading-4 text-[var(--danger-text)]">{sqlResult.error}</p>
      ) : (
        <table className="w-full text-left text-xs leading-4">
          <thead>
            <tr className="border-b border-[var(--border)] text-[var(--text-muted)]">
              {sqlResult.columns.map((col) => <th key={col} className="px-2 py-1 font-medium">{col}</th>)}
            </tr>
          </thead>
          <tbody>
            {sqlResult.rows.slice(0, 30).map((row, rIdx) => (
              <tr key={rIdx} className="border-b border-[var(--border)]">
                {row.map((cell, cIdx) => <td key={cIdx} className="px-2 py-1 text-[var(--text-secondary)]">{String(cell ?? "")}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function SqlTraceSection({ message, sqlResult, onInspect }: {
  message: ChatMessageRow; sqlResult: SqlResultState | null; onInspect: (key: string, sql: string, params?: unknown[]) => void;
}) {
  const { queries, rodadas } = extractSqlQueries(message);
  const lexicalOnly = rodadas.some((r) => (r.itens || []).some((item) => item.tipo === "busca" && item.status === "ok" && item.hibrida === false));
  if (queries.length === 0 && !lexicalOnly) return null;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        {lexicalOnly && <Badge tone="warning">Busca só por palavras</Badge>}
        {queries.map(({ item, ri, ii }) => {
          const key = `${message.id}-${ri}-${ii}`;
          return (
            <Button key={key} size="sm" variant="ghost" onClick={() => onInspect(key, item.sql!, item.params)}>
              <Database className="h-3.5 w-3.5" /> Ver dados ({plural(item.linhas ?? 0, "linha", "linhas")})
            </Button>
          );
        })}
      </div>
      {sqlResult && sqlResult.key.startsWith(`${message.id}-`) && <SqlResultTable sqlResult={sqlResult} />}
    </div>
  );
}

function MessageRatingFooter({ m, onRate }: { m: ChatMessageRow; onRate: (msgId: number, rating: number) => void }) {
  return (
    <div className="flex items-center justify-between border-t border-[var(--border)] pt-2 text-xs leading-4 text-[var(--text-muted)]">
      <span>{m.model || ""} {m.cost_usd ? `· ${formatUsd(m.cost_usd)}` : ""}</span>
      <div className="flex items-center gap-1.5">
        <span>Citação certa?</span>
        <button
          type="button" aria-label="Citação útil" onClick={() => onRate(m.id, 1)}
          className={`rounded-[4px] p-1 cursor-pointer ${m.rating === 1 ? "bg-[var(--success-bg)] text-[var(--success)]" : "hover:bg-[var(--bg-hover)]"}`}
        >
          <ThumbsUp className="h-3.5 w-3.5" />
        </button>
        <button
          type="button" aria-label="Citação incorreta" onClick={() => onRate(m.id, 0)}
          className={`rounded-[4px] p-1 cursor-pointer ${m.rating === 0 ? "bg-[var(--danger-bg)] text-[var(--danger-text)]" : "hover:bg-[var(--bg-hover)]"}`}
        >
          <ThumbsDown className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}

function AssistantMessageCard({ m, sqlResult, onOpenMeeting, onInspectSql, onRate }: {
  m: ChatMessageRow; sqlResult: SqlResultState | null;
  onOpenMeeting: (meetingId: number, seekMs?: number | null) => void;
  onInspectSql: (key: string, sql: string, params?: unknown[]) => void;
  onRate: (msgId: number, rating: number) => void;
}) {
  return (
    <div className="space-y-3">
      {/* U-215: prosa da resposta limitada a 72ch para leitura confortável */}
      <div className="max-w-[72ch]"><MarkdownView text={m.text} /></div>
      {m.citations.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {m.citations.map((c, idx) =>
            c.meeting_id ? (
              <button
                key={idx} type="button" onClick={() => onOpenMeeting(c.meeting_id!, c.t_ms)}
                className="rounded-[4px] bg-[var(--accent-soft)] px-2 py-0.5 text-xs leading-4 font-medium text-[var(--accent)] hover:underline cursor-pointer"
              >
                {c.alias || `Reunião #${c.meeting_id}`}
              </button>
            ) : null,
          )}
        </div>
      )}
      <SqlTraceSection message={m} sqlResult={sqlResult} onInspect={onInspectSql} />
      <MessageRatingFooter m={m} onRate={onRate} />
    </div>
  );
}

// Pergunta pendente mantida na conversa com o erro ao lado e botão Tentar de novo (1K.1, U-213)
function PendingAttemptView({ pending, sending, onRetry }: { pending: PendingAskState; sending: boolean; onRetry: () => void }) {
  return (
    <div className="space-y-2" data-testid="ask-pending-attempt">
      <div className="ml-6 rounded-[8px] bg-[var(--accent)] px-4 py-3 text-[var(--on-accent)] sm:ml-12">
        <p className="m-0 text-sm leading-5">{pending.question}</p>
      </div>
      {sending && <Badge tone="info">Consultando reuniões…</Badge>}
      {pending.error && <InlineError message={pending.error} onRetry={onRetry} />}
    </div>
  );
}

function AskEmptyView({ onStarter }: { onStarter: (question: string) => void }) {
  return (
    <div className="mx-auto max-w-4xl space-y-4 pt-4">
      <EmptyState
        icon={<Sparkles className="h-5 w-5" />}
        title="Pergunte à sua base de reuniões"
        description="O assistente combina consultas SQL somente leitura com busca semântica e cita os trechos exatos."
      />
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        {STARTERS.map((s) => (
          <button
            key={s} type="button" onClick={() => onStarter(s)}
            className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-3 text-left text-xs leading-4 text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--text)] cursor-pointer"
          >
            {s}
          </button>
        ))}
      </div>
    </div>
  );
}

function AskInputBar({ input, sending, onChange, onSubmit }: {
  input: string; sending: boolean; onChange: (next: string) => void; onSubmit: () => void;
}) {
  return (
    <div className="border-t border-[var(--border)] bg-[var(--bg-surface)] p-4">
      <div className="mx-auto flex max-w-4xl gap-2">
        <input
          value={input} onChange={(e) => onChange(e.target.value)} onKeyDown={(e) => e.key === "Enter" && onSubmit()}
          placeholder="Pergunte sobre qualquer reunião, decisão, pessoa ou custo…"
          className="h-10 min-w-0 flex-1 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3.5 text-sm leading-5"
        />
        <Button size="lg" variant="primary" disabled={sending || !input.trim()} onClick={onSubmit}>
          <Send className="h-4 w-4" /> Perguntar
        </Button>
      </div>
    </div>
  );
}

function useAskThreads() {
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [loadingThreads, setLoadingThreads] = useState(true);
  const [threadsError, setThreadsError] = useState("");

  const loadThreads = useCallback(async () => {
    setLoadingThreads(true);
    setThreadsError("");
    try {
      const res = await api.get<{ threads: ThreadSummary[] }>("/api/ask/threads");
      setThreads(res.threads);
      setActiveId((prev) => (prev === null && res.threads.length > 0 ? res.threads[0].id : prev));
    } catch (e) {
      setThreadsError(e instanceof Error ? e.message : "Erro ao carregar conversas");
    } finally { setLoadingThreads(false); }
  }, []);

  const createThread = useCallback(async (initialTitle?: string) => {
    const res = await api.post<{ id: number }>("/api/ask/threads", { title: initialTitle || "Nova conversa" });
    await loadThreads();
    setActiveId(res.id);
    return res.id;
  }, [loadThreads]);

  useEffect(() => { void loadThreads(); }, [loadThreads]);

  return { threads, activeId, setActiveId, loadingThreads, threadsError, loadThreads, createThread };
}

function useAskConversation(activeId: number | null, createThread: (title?: string) => Promise<number>, loadThreads: () => Promise<void>) {
  const [messages, setMessages] = useState<ChatMessageRow[]>([]);
  const [loadingMsgs, setLoadingMsgs] = useState(false);
  const [msgsError, setMsgsError] = useState("");
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [pendingAsk, setPendingAsk] = useState<PendingAskState | null>(null);

  const loadMessages = useCallback(async (tid: number) => {
    setLoadingMsgs(true);
    setMsgsError("");
    try {
      const res = await api.get<{ messages: ChatMessageRow[] }>(`/api/ask/threads/${tid}`);
      setMessages(res.messages);
    } catch (e) { setMsgsError(e instanceof Error ? e.message : "Erro ao carregar mensagens"); }
    finally { setLoadingMsgs(false); }
  }, []);

  useEffect(() => { if (activeId !== null) void loadMessages(activeId); else setMessages([]); }, [activeId, loadMessages]);

  const ask = async (questionText?: string) => {
    const q = (questionText ?? input).trim();
    if (!q || sending) return;
    setSending(true);
    setPendingAsk({ question: q, error: null });
    try {
      const tid = activeId ?? (await createThread(q.slice(0, 70)));
      const res = await api.post<{ thread: { messages: ChatMessageRow[] } }>(`/api/ask/threads/${tid}/messages`, { question: q }, NO_TIMEOUT);
      setMessages(res.thread.messages);
      setPendingAsk(null);
      if (questionText === undefined || input.trim() === q) setInput("");
      await loadThreads();
    } catch (e) {
      setPendingAsk({ question: q, error: e instanceof Error ? e.message : "Erro ao consultar a base" });
    } finally { setSending(false); }
  };

  return { messages, loadingMsgs, msgsError, input, setInput, sending, pendingAsk, setPendingAsk, loadMessages, ask };
}

function useAskExtras(activeId: number | null, loadMessages: (tid: number) => Promise<void>, createThread: (title?: string) => Promise<number>, clearPending: () => void) {
  const [sqlResult, setSqlResult] = useState<SqlResultState | null>(null);
  const [actionError, setActionError] = useState("");

  const handleNewThread = async () => {
    setActionError(""); clearPending();
    try { await createThread(); }
    catch (e) { setActionError(e instanceof Error ? e.message : "Não foi possível criar nova conversa"); }
  };

  const handleRate = async (msgId: number, rating: number) => {
    setActionError("");
    try { await api.patch(`/api/ask/messages/${msgId}/rating`, { rating }); if (activeId !== null) await loadMessages(activeId); }
    catch (e) { setActionError(e instanceof Error ? e.message : "Não foi possível registrar avaliação"); }
  };

  const handleInspectSql = async (key: string, sql: string, params?: unknown[]) => {
    if (sqlResult?.key === key) { setSqlResult(null); return; }
    try {
      const res = await api.post<{ columns: string[]; rows: unknown[][]; error?: string | null }>("/api/ask/query", { sql, params: params || [] }, NO_TIMEOUT);
      setSqlResult({ key, ...res });
    } catch (e) { setSqlResult({ key, columns: [], rows: [], error: e instanceof Error ? e.message : "Erro ao consultar dados SQL" }); }
  };

  return { sqlResult, actionError, handleNewThread, handleRate, handleInspectSql };
}

// Perguntar à base: preserva pergunta e exibe erro via InlineError + largura de leitura 72ch (F6.3, 1K.1, U-213, U-215)
export function AskBasePage({ onOpenMeeting }: { onOpenMeeting: (meetingId: number, seekMs?: number | null) => void }) {
  const th = useAskThreads();
  const conv = useAskConversation(th.activeId, th.createThread, th.loadThreads);
  const ext = useAskExtras(th.activeId, conv.loadMessages, th.createThread, () => conv.setPendingAsk(null));

  return (
    <div className="grid h-full grid-cols-1 overflow-hidden md:grid-cols-12">
      <AskThreadsSidebar
        threads={th.threads} activeId={th.activeId} loading={th.loadingThreads} error={th.threadsError}
        onSelect={(id) => { conv.setPendingAsk(null); th.setActiveId(id); }}
        onNew={() => void ext.handleNewThread()} onRetry={() => void th.loadThreads()}
      />
      <section className="flex min-h-0 flex-1 flex-col md:col-span-8 lg:col-span-9">
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          {ext.actionError && <InlineError message={ext.actionError} />}
          {conv.msgsError && th.activeId !== null && <InlineError message={conv.msgsError} onRetry={() => void conv.loadMessages(th.activeId!)} />}
          {conv.loadingMsgs && conv.messages.length === 0 ? (
            <Skeleton lines={5} className="mx-auto max-w-4xl" />
          ) : conv.messages.length === 0 && !conv.pendingAsk ? (
            <AskEmptyView onStarter={(s) => void conv.ask(s)} />
          ) : (
            <div className="mx-auto max-w-4xl space-y-4">
              {conv.messages.map((m) => (
                <div key={m.id} className={`rounded-[8px] px-4 py-3 ${m.role === "user" ? "ml-6 bg-[var(--accent)] text-[var(--on-accent)] sm:ml-12" : "border border-[var(--stroke-card)] bg-[var(--bg-surface)]"}`}>
                  {m.role === "user" ? <p className="m-0 text-sm leading-5">{m.text}</p> : (
                    <AssistantMessageCard m={m} sqlResult={ext.sqlResult} onOpenMeeting={onOpenMeeting} onInspectSql={(k, sql, p) => void ext.handleInspectSql(k, sql, p)} onRate={(id, r) => void ext.handleRate(id, r)} />
                  )}
                </div>
              ))}
              {conv.pendingAsk && <PendingAttemptView pending={conv.pendingAsk} sending={conv.sending} onRetry={() => void conv.ask(conv.pendingAsk!.question)} />}
            </div>
          )}
        </div>
        <AskInputBar input={conv.input} sending={conv.sending} onChange={conv.setInput} onSubmit={() => void conv.ask()} />
      </section>
    </div>
  );
}
