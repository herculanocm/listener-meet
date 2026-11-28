import { useEffect, useRef, useState } from "react";
import { AudioLines, GitMerge, Play, Scissors, Search, Trash2, UserPlus, Users, Volume2 } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { MeetingItem, PersonItem, UnknownVoiceGroup } from "../api/types";
import { EnrollRangeModal } from "../components/EnrollRangeModal";
import { Badge, Button, Card, EmptyState } from "../components/Primitives";
import { SplitProfileModal } from "../components/SplitProfileModal";
import { formatDuration, initials, speakerColor } from "../lib/format";

export function PeoplePage({
  people,
  meetings,
  onChanged,
  onOpenMeeting,
}: {
  people: PersonItem[];
  meetings?: MeetingItem[];
  onChanged: () => void;
  onOpenMeeting: (meetingId: number) => void;
}) {
  const [tab, setTab] = useState<"profiles" | "unknown">("profiles");
  const [query, setQuery] = useState("");
  const [unknownGroups, setUnknownGroups] = useState<UnknownVoiceGroup[]>([]);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<PersonItem | null>(null);
  const [mergeSource, setMergeSource] = useState<PersonItem | null>(null);
  const [mergeTargetId, setMergeTargetId] = useState("");
  const [splitTarget, setSplitTarget] = useState<PersonItem | null>(null);
  const [enrollTarget, setEnrollTarget] = useState<PersonItem | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<PersonItem | null>(null);
  const [notice, setNotice] = useState("");
  const [form, setForm] = useState({ name: "", role: "", company: "", email: "" });
  const [error, setError] = useState("");
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const loadUnknown = async () => {
    const res = await api.get<{ groups: UnknownVoiceGroup[] }>("/api/people/unknown");
    setUnknownGroups(res.groups);
  };

  useEffect(() => {
    loadUnknown();
  }, [people]);

  const playClip = async (meetingId: number, clusterId: number) => {
    const url = await authMediaUrl(`/api/meetings/${meetingId}/review/sample/${clusterId}`);
    if (!audioRef.current) audioRef.current = new Audio();
    audioRef.current.src = url;
    audioRef.current.play().catch(() => {});
  };

  const savePerson = async () => {
    if (!form.name.trim()) return;
    setError("");
    try {
      if (editing) {
        await api.patch(`/api/people/${editing.id}`, form);
      } else {
        await api.post("/api/people", form);
      }
      setAdding(false);
      setEditing(null);
      setForm({ name: "", role: "", company: "", email: "" });
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Erro ao salvar pessoa");
    }
  };

  const confirmDelete = async (p: PersonItem, keepNames: boolean) => {
    await api.del(`/api/people/${p.id}${keepNames ? "?keep_names=1" : ""}`);
    setDeleteTarget(null);
    setNotice(keepNames ? `Perfil de voz de ${p.name} removido (nomes mantidos).` : `${p.name} apagado(a) das reuniões.`);
    onChanged();
  };

  const confirmMerge = async () => {
    if (!mergeSource || !mergeTargetId) return;
    await api.post("/api/people/merge", { source_id: mergeSource.id, target_id: Number(mergeTargetId) });
    setMergeSource(null);
    setMergeTargetId("");
    onChanged();
  };

  const assignGroup = async (group: UnknownVoiceGroup, personId: number) => {
    for (const c of group.clusters) {
      await api.post(`/api/meetings/${c.meeting_id}/review/confirm`, { cluster_id: c.cluster_id, person_id: personId });
    }
    onChanged();
    loadUnknown();
  };

  const filtered = people.filter((p) => {
    const q = query.trim().toLowerCase();
    if (!q) return true;
    return `${p.name} ${p.role} ${p.company} ${p.email}`.toLowerCase().includes(q);
  });

  return (
    <div className="w-full space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text)]">Pessoas & Perfis de voz</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Perfis aprendidos pelo pyannote (CP5), amostras de áudio e caixa de vozes desconhecidas.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setTab("profiles")}
              className={`rounded-lg px-3 py-1.5 font-medium cursor-pointer ${
                tab === "profiles" ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)]"
              }`}
            >
              Perfis ({people.length})
            </button>
            <button
              type="button"
              onClick={() => setTab("unknown")}
              className={`rounded-lg px-3 py-1.5 font-medium cursor-pointer ${
                tab === "unknown" ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)]"
              }`}
            >
              Vozes desconhecidas ({unknownGroups.length})
            </button>
          </div>
          <Button
            variant="primary"
            onClick={() => {
              setEditing(null);
              setForm({ name: "", role: "", company: "", email: "" });
              setAdding((v) => !v);
            }}
          >
            <UserPlus className="h-4 w-4" /> Nova pessoa
          </Button>
        </div>
      </div>

      {error && <div className="rounded-xl bg-[var(--danger-bg)] px-4 py-2.5 text-xs text-[var(--danger)]">{error}</div>}
      {notice && <div className="rounded-xl bg-[var(--info-bg)] px-4 py-2.5 text-xs text-[var(--info)]">{notice}</div>}

      {deleteTarget && (
        <Card title={`Apagar ${deleteTarget.name}?`} subtitle="Escolha conforme a política de retenção e privacidade (CP3)">
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button variant="ghost" onClick={() => setDeleteTarget(null)}>
              Cancelar
            </Button>
            <Button variant="secondary" onClick={() => confirmDelete(deleteTarget, true)}>
              Manter nome nas reuniões (apagar só a voz)
            </Button>
            <Button
              variant="primary"
              className="!bg-[var(--danger)] !text-white"
              onClick={() => confirmDelete(deleteTarget, false)}
            >
              Apagar tudo (LGPD)
            </Button>
          </div>
        </Card>
      )}

      {(adding || editing) && (
        <Card title={editing ? `Editar ${editing.name}` : "Cadastrar pessoa"}>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
            <input
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="Nome *"
              className="h-9 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
            />
            <input
              value={form.role}
              onChange={(e) => setForm({ ...form, role: e.target.value })}
              placeholder="Cargo"
              className="h-9 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
            />
            <input
              value={form.company}
              onChange={(e) => setForm({ ...form, company: e.target.value })}
              placeholder="Empresa"
              className="h-9 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
            />
            <input
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
              placeholder="E-mail (local)"
              className="h-9 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
            />
          </div>
          <div className="mt-3 flex justify-end gap-2">
            <Button
              variant="ghost"
              onClick={() => {
                setAdding(false);
                setEditing(null);
              }}
            >
              Cancelar
            </Button>
            <Button variant="primary" onClick={savePerson}>
              Salvar
            </Button>
          </div>
        </Card>
      )}

      {mergeSource && (
        <Card title={`Mesclar “${mergeSource.name}” em outro perfil`}>
          <div className="flex flex-wrap items-center gap-3">
            <select
              value={mergeTargetId}
              onChange={(e) => setMergeTargetId(e.target.value)}
              className="h-9 flex-1 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
            >
              <option value="">Escolha a pessoa de destino…</option>
              {people
                .filter((p) => p.id !== mergeSource.id)
                .map((p) => (
                  <option key={p.id} value={String(p.id)}>
                    {p.name} {p.role ? `— ${p.role}` : ""}
                  </option>
                ))}
            </select>
            <Button variant="ghost" onClick={() => setMergeSource(null)}>
              Cancelar
            </Button>
            <Button variant="primary" disabled={!mergeTargetId} onClick={confirmMerge}>
              <GitMerge className="h-4 w-4" /> Confirmar mescla
            </Button>
          </div>
        </Card>
      )}

      {tab === "profiles" ? (
        <div className="space-y-4">
          <div className="relative max-w-md">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--text-muted)]" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filtrar pessoas por nome, cargo ou empresa…"
              className="h-9 w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] pl-9 pr-3 text-sm"
            />
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {filtered.map((p) => (
              <div
                key={p.id}
                className="flex flex-col justify-between rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-sm)]"
              >
                <div className="flex items-start gap-3">
                  <div
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-xs font-semibold text-white"
                    style={{ background: speakerColor(p.name) }}
                  >
                    {initials(p.name)}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-sm font-semibold text-[var(--text)]">{p.name}</span>
                      {p.is_me && <Badge tone="accent">Você</Badge>}
                    </div>
                    <div className="truncate text-xs text-[var(--text-muted)]">
                      {[p.role, p.company].filter(Boolean).join(" · ") || "Sem cargo cadastrado"}
                    </div>
                    <div className="mt-2 flex flex-wrap gap-1.5 text-[11px] text-[var(--text-secondary)]">
                      <Badge tone="neutral">{p.meetings_count} reunião(ões)</Badge>
                      <Badge tone={p.samples_count > 0 ? "success" : "neutral"}>{p.samples_count} amostra(s) de voz</Badge>
                    </div>
                  </div>
                </div>

                <div className="mt-4 flex items-center justify-between border-t border-[var(--border)] pt-3">
                  {p.sample_meeting_id && p.sample_cluster_id ? (
                    <Button size="sm" variant="ghost" onClick={() => playClip(p.sample_meeting_id!, p.sample_cluster_id!)}>
                      <Play className="h-3.5 w-3.5" /> Ouvir voz
                    </Button>
                  ) : (
                    <span className="text-[11px] text-[var(--text-muted)]">Sem amostra</span>
                  )}

                  <div className="flex items-center gap-1">
                    {(meetings || []).length > 0 && (
                      <Button size="icon" variant="ghost" title="Cadastrar voz de trecho livre" onClick={() => setEnrollTarget(p)}>
                        <AudioLines className="h-3.5 w-3.5" />
                      </Button>
                    )}
                    {p.samples_count >= 2 && (
                      <Button size="icon" variant="ghost" title="Separar perfil de voz" onClick={() => setSplitTarget(p)}>
                        <Scissors className="h-3.5 w-3.5" />
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setEditing(p);
                        setAdding(false);
                        setForm({ name: p.name, role: p.role, company: p.company, email: p.email });
                      }}
                    >
                      Editar
                    </Button>
                    {!p.is_me && (
                      <>
                        <Button size="icon" variant="ghost" title="Mesclar com outra pessoa" onClick={() => setMergeSource(p)}>
                          <GitMerge className="h-3.5 w-3.5" />
                        </Button>
                        <Button size="icon" variant="ghost" title="Apagar pessoa" onClick={() => setDeleteTarget(p)}>
                          <Trash2 className="h-3.5 w-3.5 text-[var(--danger)]" />
                        </Button>
                      </>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : unknownGroups.length === 0 ? (
        <EmptyState
          icon={<Users className="h-5 w-5" />}
          title="Nenhuma voz desconhecida pendente"
          description="Todas as vozes detectadas nas reuniões já foram identificadas ou revisadas."
        />
      ) : (
        <div className="space-y-3">
          {unknownGroups.map((grp) => {
            const first = grp.clusters[0];
            return (
              <Card
                key={grp.group_id}
                title={`Grupo de voz #${grp.group_id}`}
                subtitle={`${grp.clusters.length} ocorrência(s) · ${formatDuration(grp.total_speech_ms)} de fala`}
                action={
                  <Button size="sm" onClick={() => playClip(first.meeting_id, first.cluster_id)}>
                    <Volume2 className="h-3.5 w-3.5" /> Ouvir amostra
                  </Button>
                }
              >
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap gap-2">
                    {grp.clusters.map((c) => (
                      <button
                        key={c.cluster_id}
                        type="button"
                        onClick={() => onOpenMeeting(c.meeting_id)}
                        className="rounded-lg border border-[var(--border)] bg-[var(--bg-app)] px-2.5 py-1 text-xs hover:border-[var(--accent)] cursor-pointer"
                      >
                        {c.meeting_title} ({formatDuration(c.speech_ms)})
                      </button>
                    ))}
                  </div>
                  <select
                    defaultValue=""
                    onChange={(e) => e.target.value && assignGroup(grp, Number(e.target.value))}
                    className="h-8 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
                  >
                    <option value="">Atribuir grupo inteiro para…</option>
                    {people.map((p) => (
                      <option key={p.id} value={String(p.id)}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {splitTarget && (
        <SplitProfileModal
          person={splitTarget}
          people={people}
          onClose={() => setSplitTarget(null)}
          onDone={(msg) => {
            setSplitTarget(null);
            setNotice(msg);
            onChanged();
          }}
        />
      )}

      {enrollTarget && (
        <EnrollRangeModal
          people={people}
          meetings={meetings || []}
          fixedPerson={enrollTarget}
          onClose={() => setEnrollTarget(null)}
          onEnqueued={(msg) => {
            setEnrollTarget(null);
            setNotice(msg);
            onChanged();
          }}
        />
      )}
    </div>
  );
}
