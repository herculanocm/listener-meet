import { useEffect, useState } from "react";
import { FolderClock, Monitor, Plus, Search, Sparkles } from "lucide-react";
import { api } from "../api/client";
import type { MeetingItem, PersonItem, SearchResponse } from "../api/types";
import { Badge, Button, EmptyState } from "../components/Primitives";
import { formatDate, formatDuration, formatStamp, formatUsd, initials, speakerColor } from "../lib/format";
import { MeetingDetailView } from "./MeetingDetailView";

const STATUS_TONE: Record<string, "neutral" | "info" | "warning" | "success" | "danger"> = {
  gravando: "danger",
  pausada: "warning",
  gravada: "info",
  processada: "warning",
  revisada: "success",
  interrompida: "danger",
};

export function MeetingsPage({
  meetings,
  people,
  selectedId,
  initialSeekMs,
  playbackRate,
  onChangeRate,
  onSelectMeeting,
  onNewRecording,
  onRefresh,
}: {
  meetings: MeetingItem[];
  people: PersonItem[];
  selectedId: number | null;
  initialSeekMs: number | null;
  playbackRate: number;
  onChangeRate: (r: number) => void;
  onSelectMeeting: (id: number | null, seekMs?: number | null) => void;
  onNewRecording: () => void;
  onRefresh: () => void;
}) {
  const [query, setQuery] = useState("");
  const [personId, setPersonId] = useState("");
  const [period, setPeriod] = useState("all");
  const [searchRes, setSearchRes] = useState<SearchResponse | null>(null);
  const [searching, setSearching] = useState(false);

  useEffect(() => {
    const q = query.trim();
    if (!q) {
      setSearchRes(null);
      return;
    }
    const timer = window.setTimeout(async () => {
      setSearching(true);
      try {
        const qs = new URLSearchParams({ q, period });
        if (personId) qs.set("person_id", personId);
        const res = await api.get<SearchResponse>(`/api/search?${qs.toString()}`);
        setSearchRes(res);
      } finally {
        setSearching(false);
      }
    }, 260);
    return () => window.clearTimeout(timer);
  }, [period, personId, query]);

  if (selectedId !== null) {
    return (
      <MeetingDetailView
        meetingId={selectedId}
        people={people}
        playbackRate={playbackRate}
        onChangeRate={onChangeRate}
        initialSeekMs={initialSeekMs}
        onBack={() => {
          onSelectMeeting(null);
          onRefresh();
        }}
        onDeleted={() => {
          onSelectMeeting(null);
          onRefresh();
        }}
      />
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text)]">Reuniões</h1>
          <p className="text-xs text-[var(--text-muted)]">
            {meetings.length} {meetings.length === 1 ? "reunião guardada" : "reuniões guardadas"} no banco local
          </p>
        </div>
        <Button variant="primary" onClick={onNewRecording}>
          <Plus className="h-4 w-4" /> Nova gravação
        </Button>
      </div>

      {/* Barra de busca + filtros em chips */}
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="relative min-w-60 flex-1">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--text-muted)]" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Buscar em todas as reuniões (palavras ou sentido)…"
            className="h-9 w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] pl-9 pr-3 text-sm"
          />
        </div>
        <select
          value={personId}
          onChange={(e) => setPersonId(e.target.value)}
          className="h-9 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-xs text-[var(--text)]"
        >
          <option value="">Todas as pessoas</option>
          {people.map((p) => (
            <option key={p.id} value={String(p.id)}>
              {p.name} {p.is_me ? "(você)" : ""}
            </option>
          ))}
        </select>
        <div className="flex rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-0.5 text-xs">
          {[
            { id: "all", label: "Tudo" },
            { id: "7d", label: "7 dias" },
            { id: "30d", label: "30 dias" },
            { id: "90d", label: "90 dias" },
          ].map((opt) => (
            <button
              key={opt.id}
              type="button"
              onClick={() => setPeriod(opt.id)}
              className={`rounded-lg px-2.5 py-1 font-medium cursor-pointer ${
                period === opt.id ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)]"
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      {/* Resultados de busca agrupados (U-024) */}
      {query.trim() ? (
        <div className="space-y-4">
          <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
            <Badge tone={searchRes?.hybrid ? "accent" : "neutral"}>
              {searching ? "Buscando…" : searchRes?.label || "busca"}
            </Badge>
            {searchRes && (
              <span>
                {searchRes.total_hits} trecho(s) encontrado(s){searchRes.reason ? ` · ${searchRes.reason}` : ""}
              </span>
            )}
          </div>
          {searchRes && searchRes.groups.length === 0 ? (
            <EmptyState
              icon={<Sparkles className="h-5 w-5" />}
              title="Nenhum trecho encontrado"
              description="Tente outros termos ou remova o filtro de pessoa e período."
            />
          ) : (
            searchRes?.groups.map((grp) => (
              <div key={grp.meeting_id} className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 space-y-2.5">
                <div className="flex items-center justify-between">
                  <button
                    type="button"
                    onClick={() => onSelectMeeting(grp.meeting_id)}
                    className="text-sm font-semibold text-[var(--accent)] hover:underline cursor-pointer"
                  >
                    {grp.meeting_title}
                  </button>
                  <span className="text-xs text-[var(--text-muted)]">{grp.meeting_date}</span>
                </div>
                <div className="space-y-1.5">
                  {grp.hits.map((h) => (
                    <button
                      key={h.chunk_id}
                      type="button"
                      onClick={() => onSelectMeeting(grp.meeting_id, h.t_start_ms)}
                      className="block w-full rounded-lg bg-[var(--bg-app)] px-3 py-2 text-left hover:bg-[var(--bg-hover)] cursor-pointer"
                    >
                      <div className="mb-0.5 flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
                        <Badge tone="neutral">{h.kind_label}</Badge>
                        {h.t_start_ms != null && <span className="font-mono tabular-nums">[{formatStamp(h.t_start_ms)}]</span>}
                        {h.speakers && <span className="truncate">{h.speakers}</span>}
                      </div>
                      <p className="m-0 text-xs text-[var(--text-secondary)] line-clamp-2">{h.text}</p>
                    </button>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      ) : meetings.length === 0 ? (
        <EmptyState
          icon={<FolderClock className="h-5 w-5" />}
          title="Nenhuma reunião gravada ainda"
          description="Clique em Nova gravação para escolher o microfone e o app da sua chamada. Tudo fica guardado localmente no SQLite."
          action={
            <Button variant="primary" onClick={onNewRecording}>
              <Plus className="h-4 w-4" /> Começar primeira gravação
            </Button>
          }
        />
      ) : (
        <div className="space-y-2">
          {meetings.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => onSelectMeeting(m.id)}
              className="group flex w-full items-center justify-between gap-4 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-4 py-3.5 text-left shadow-[var(--shadow-sm)] transition-all hover:border-[var(--accent)]/60 hover:bg-[var(--bg-elevated)] cursor-pointer"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="truncate text-sm font-semibold text-[var(--text)] group-hover:text-[var(--accent)]">
                    {m.title}
                  </span>
                  <Badge tone={STATUS_TONE[m.status] || "neutral"}>{m.status}</Badge>
                  {m.pending_voices > 0 && <Badge tone="warning">{m.pending_voices} voz(es) pendente(s)</Badge>}
                  {m.has_screen && (
                    <Badge tone="info">
                      <Monitor className="h-3 w-3" /> Tela
                    </Badge>
                  )}
                </div>
                {m.pre_summary && <p className="m-0 truncate text-xs text-[var(--text-secondary)]">{m.pre_summary}</p>}
                <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
                  <span>{formatDate(m.started_at)}</span>
                  <span>·</span>
                  <span className="tabular-nums">{formatDuration(m.duration_ms)}</span>
                  {m.cost_usd > 0 && (
                    <>
                      <span>·</span>
                      <span className="tabular-nums">{formatUsd(m.cost_usd)}</span>
                    </>
                  )}
                </div>
              </div>

              {/* Avatares dos participantes */}
              <div className="hidden items-center -space-x-1.5 sm:flex">
                {m.participants.slice(0, 4).map((p) => (
                  <span
                    key={p}
                    title={p}
                    className="flex h-7 w-7 items-center justify-center rounded-full border-2 border-[var(--bg-surface)] text-[10px] font-semibold text-white"
                    style={{ background: speakerColor(p) }}
                  >
                    {initials(p.split(" — ")[0])}
                  </span>
                ))}
                {m.participants.length > 4 && (
                  <span className="flex h-7 w-7 items-center justify-center rounded-full border-2 border-[var(--bg-surface)] bg-[var(--bg-subtle)] text-[10px] font-medium text-[var(--text-muted)]">
                    +{m.participants.length - 4}
                  </span>
                )}
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
