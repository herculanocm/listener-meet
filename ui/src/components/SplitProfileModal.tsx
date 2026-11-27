import { useEffect, useRef, useState } from "react";
import { Play, Scissors, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { PersonItem, PersonSampleItem, PersonSamplePlay, PersonSamplesResponse } from "../api/types";
import { Badge, Button } from "./Primitives";

export function SplitProfileModal({
  person,
  people,
  onDone,
  onClose,
}: {
  person: PersonItem;
  people: PersonItem[];
  onDone: (msg: string) => void;
  onClose: () => void;
}) {
  const [samples, setSamples] = useState<PersonSampleItem[]>([]);
  const [groups, setGroups] = useState<number[][]>([]);
  const [selected, setSelected] = useState<number[]>([]);
  const [groupIdx, setGroupIdx] = useState("-1");
  const [destId, setDestId] = useState("");
  const [newName, setNewName] = useState("");
  const [role, setRole] = useState("");
  const [company, setCompany] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    setLoading(true);
    api
      .get<PersonSamplesResponse>(`/api/people/${person.id}/samples`)
      .then((res) => {
        setSamples(res.samples);
        setGroups(res.suggested_groups);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Erro ao carregar amostras"))
      .finally(() => setLoading(false));
    return () => audioRef.current?.pause();
  }, [person.id]);

  const applyGroup = (idxStr: string) => {
    setGroupIdx(idxStr);
    const idx = Number(idxStr);
    if (idx >= 0 && groups[idx]) {
      setSelected(groups[idx]);
    }
  };

  const toggleSample = (id: number) => {
    setGroupIdx("-1");
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const playSample = async (play: PersonSamplePlay) => {
    const ch = play.channel ? `&channel=${encodeURIComponent(play.channel)}` : "";
    const url = await authMediaUrl(
      `/api/meetings/${play.meeting_id}/audio?t0_ms=${play.t0_ms}&t1_ms=${play.t1_ms}${ch}`,
    );
    if (!audioRef.current) audioRef.current = new Audio();
    audioRef.current.pause();
    audioRef.current.src = url;
    audioRef.current.play().catch(() => {});
  };

  const submit = async () => {
    if (selected.length === 0) {
      setError("Selecione ao menos uma amostra para separar.");
      return;
    }
    if (!destId && !newName.trim()) {
      setError("Informe o nome da nova pessoa ou escolha um perfil existente.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api.post(`/api/people/${person.id}/split`, {
        sample_ids: selected,
        target_person_id: destId ? Number(destId) : null,
        new_name: newName.trim(),
        role: role.trim(),
        company: company.trim(),
      });
      onDone(`${selected.length} amostra(s) separada(s) do perfil de ${person.name}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível separar o perfil");
    } finally {
      setBusy(false);
    }
  };

  const others = people.filter((p) => p.id !== person.id);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs">
      <div className="w-full max-w-xl rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-float)] space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="m-0 flex items-center gap-2 text-base font-semibold text-[var(--text)]">
              <Scissors className="h-4 w-4 text-[var(--accent)]" /> Separar perfil de {person.name}
            </h2>
            <p className="mt-0.5 mb-0 text-xs text-[var(--text-muted)]">
              Escolha as amostras que pertencem a outra voz e para qual perfil elas devem ir.
            </p>
          </div>
          <Button size="icon" variant="ghost" onClick={onClose} title="Fechar">
            <X className="h-4 w-4" />
          </Button>
        </div>

        {error && <div className="rounded-lg bg-[var(--danger-bg)] px-3 py-2 text-xs text-[var(--danger)]">{error}</div>}

        {groups.length >= 2 && (
          <label className="block">
            <span className="text-xs font-medium text-[var(--text-secondary)]">Subgrupos sugeridos pelo pyannote</span>
            <select
              value={groupIdx}
              onChange={(e) => applyGroup(e.target.value)}
              className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
            >
              <option value="-1">Selecionar amostras manualmente</option>
              {groups.map((grp, i) => (
                <option key={i} value={String(i)}>
                  Subgrupo sugerido {i + 1} ({grp.length} amostra{grp.length === 1 ? "" : "s"})
                </option>
              ))}
            </select>
          </label>
        )}

        <div className="max-h-52 overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--bg-app)] p-2 space-y-1">
          {loading ? (
            <p className="p-3 text-xs text-[var(--text-muted)]">Carregando amostras de voz…</p>
          ) : samples.length === 0 ? (
            <p className="p-3 text-xs text-[var(--text-muted)]">Nenhuma amostra ativa encontrada.</p>
          ) : (
            samples.map((s) => (
              <div
                key={s.id}
                className="flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 hover:bg-[var(--bg-hover)]"
              >
                <label className="flex min-w-0 flex-1 items-center gap-2.5 text-xs cursor-pointer">
                  <input
                    type="checkbox"
                    checked={selected.includes(s.id)}
                    onChange={() => toggleSample(s.id)}
                    className="h-4 w-4 accent-[var(--accent)]"
                  />
                  <span className="truncate text-[var(--text)]">
                    <strong>#{s.id}</strong> · {s.meeting_title}
                  </span>
                  <Badge tone="neutral">{s.source}</Badge>
                </label>
                {s.play && (
                  <Button size="sm" variant="ghost" onClick={() => playSample(s.play!)}>
                    <Play className="h-3 w-3" /> Ouvir
                  </Button>
                )}
              </div>
            ))
          )}
        </div>

        <div className="space-y-3 border-t border-[var(--border)] pt-3">
          <label className="block">
            <span className="text-xs font-medium text-[var(--text-secondary)]">Destino das amostras</span>
            <select
              value={destId}
              onChange={(e) => setDestId(e.target.value)}
              className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
            >
              <option value="">Criar nova pessoa</option>
              {others.map((o) => (
                <option key={o.id} value={String(o.id)}>
                  {o.name} {o.role ? `— ${o.role}` : ""}
                </option>
              ))}
            </select>
          </label>

          {!destId && (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <input
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="Nome da nova pessoa *"
                className="h-8 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
              />
              <input
                value={role}
                onChange={(e) => setRole(e.target.value)}
                placeholder="Cargo (opcional)"
                className="h-8 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
              />
              <input
                value={company}
                onChange={(e) => setCompany(e.target.value)}
                placeholder="Empresa (opcional)"
                className="h-8 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
              />
            </div>
          )}
        </div>

        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            Cancelar
          </Button>
          <Button variant="primary" disabled={busy || selected.length === 0} onClick={submit}>
            {busy ? "Separando…" : `Separar (${selected.length})`}
          </Button>
        </div>
      </div>
    </div>
  );
}
