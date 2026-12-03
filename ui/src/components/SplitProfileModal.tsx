import { useEffect, useId, useRef, useState } from "react";
import { AlertTriangle, Ban, Play, Scissors, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { PersonItem, PersonSampleItem, PersonSamplePlay, PersonSamplesResponse, SampleAlertItem } from "../api/types";
import { playAudioClip } from "../lib/audioOutput";
import { plural } from "../lib/format";
import { useDialogA11y } from "../lib/keyboard";
import { invalidate, useResource } from "../lib/useResource";
import { Badge, Button, InlineError, Skeleton } from "./Primitives";

const CONTROL_CLS = "h-8 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)]";

function alertText(a: SampleAlertItem): string {
  const selfPct = Math.round(a.self_similarity * 100);
  if (a.reason === "mais_proxima_de_outra" && a.other_person_name) {
    const otherPct = Math.round((a.other_similarity ?? 0) * 100);
    return `Mais parecida com ${a.other_person_name} (${otherPct}% vs ${selfPct}%)`;
  }
  return `Baixa semelhança com o perfil (${selfPct}%)`;
}

interface SampleListProps {
  loading: boolean;
  samples: PersonSampleItem[];
  selected: number[];
  invalidatingId: number | null;
  onToggle: (id: number) => void;
  onPlay: (play: PersonSamplePlay) => void;
  onInvalidate: (id: number) => void;
}

function SampleList({ loading, samples, selected, invalidatingId, onToggle, onPlay, onInvalidate }: SampleListProps) {
  if (loading) return <Skeleton lines={4} className="p-2" />;
  if (samples.length === 0) return <p className="p-3 text-xs text-[var(--text-muted)]">Nenhuma amostra ativa encontrada.</p>;

  return (
    <>
      {samples.map((s) => (
        <div key={s.id} className="flex items-start justify-between gap-2 rounded-[4px] px-2.5 py-1.5 hover:bg-[var(--bg-hover)]">
          <label className="flex min-w-0 flex-1 items-start gap-2.5 text-xs cursor-pointer">
            <input type="checkbox" checked={selected.includes(s.id)} onChange={() => onToggle(s.id)} className="mt-0.5 h-4 w-4 accent-[var(--accent)]" />
            <span className="min-w-0 flex-1">
              <span className="flex flex-wrap items-center gap-1.5">
                <span className="truncate text-[var(--text)]"><strong>#{s.id}</strong> · {s.meeting_title}</span>
                <Badge tone="neutral">{s.source}</Badge>
              </span>
              {s.alert && (
                <span className="mt-0.5 flex items-center gap-1 text-[11px] text-[var(--warning)]">
                  <AlertTriangle className="h-3 w-3 shrink-0" /> {alertText(s.alert)}
                </span>
              )}
            </span>
          </label>
          <div className="flex shrink-0 items-center gap-1">
            {s.play && (
              <Button size="sm" variant="ghost" data-testid={`play-sample-${s.id}`} onClick={() => onPlay(s.play!)}>
                <Play className="h-4 w-4" /> Ouvir
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              data-testid={`invalidate-sample-${s.id}`}
              disabled={invalidatingId === s.id}
              title="Invalidar amostra (não apaga do banco)"
              onClick={() => onInvalidate(s.id)}
            >
              <Ban className="h-3.5 w-3.5 text-[var(--warning)]" /> {invalidatingId === s.id ? "…" : "Invalidar"}
            </Button>
          </div>
        </div>
      ))}
    </>
  );
}

interface SplitDestinationProps {
  others: PersonItem[];
  destId: string;
  newName: string;
  role: string;
  company: string;
  onDestChange: (v: string) => void;
  onNewNameChange: (v: string) => void;
  onRoleChange: (v: string) => void;
  onCompanyChange: (v: string) => void;
}

function SplitDestination({ others, destId, newName, role, company, onDestChange, onNewNameChange, onRoleChange, onCompanyChange }: SplitDestinationProps) {
  return (
    <div className="space-y-3 border-t border-[var(--border)] pt-3">
      <label className="block">
        <span className="text-xs font-medium text-[var(--text-secondary)]">Destino das amostras</span>
        <select value={destId} onChange={(e) => onDestChange(e.target.value)} className={`mt-1 w-full ${CONTROL_CLS}`}>
          <option value="">Criar nova pessoa</option>
          {others.map((o) => <option key={o.id} value={String(o.id)}>{o.name} {o.role ? `— ${o.role}` : ""}</option>)}
        </select>
      </label>
      {!destId && (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <input value={newName} onChange={(e) => onNewNameChange(e.target.value)} placeholder="Nome da nova pessoa *" className={CONTROL_CLS} />
          <input value={role} onChange={(e) => onRoleChange(e.target.value)} placeholder="Cargo (opcional)" className={CONTROL_CLS} />
          <input value={company} onChange={(e) => onCompanyChange(e.target.value)} placeholder="Empresa (opcional)" className={CONTROL_CLS} />
        </div>
      )}
    </div>
  );
}

function SplitModalHeader({ titleId, personName, onClose }: { titleId: string; personName: string; onClose: () => void }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div>
        <h2 id={titleId} className="type-subtitle m-0 flex items-center gap-2 text-[var(--text)]">
          <Scissors className="h-4 w-4 text-[var(--accent)]" /> Separar perfil de {personName}
        </h2>
        <p className="type-caption mt-0.5 mb-0 text-[var(--text-muted)]">
          Escolha as amostras que pertencem a outra voz e para qual perfil elas devem ir.
        </p>
      </div>
      <Button size="icon" variant="ghost" onClick={onClose} title="Fechar" aria-label="Fechar">
        <X className="h-4 w-4" />
      </Button>
    </div>
  );
}

function SubgroupSelector({ groups, groupIdx, onSelect }: { groups: number[][]; groupIdx: string; onSelect: (idx: string) => void }) {
  if (groups.length < 2) return null;
  return (
    <label className="block">
      <span className="text-xs font-medium text-[var(--text-secondary)]">Subgrupos sugeridos automaticamente</span>
      <select value={groupIdx} onChange={(e) => onSelect(e.target.value)} className={`mt-1 w-full ${CONTROL_CLS}`}>
        <option value="-1">Selecionar amostras manualmente</option>
        {groups.map((grp, i) => (
          <option key={i} value={String(i)}>Subgrupo sugerido {i + 1} ({plural(grp.length, "amostra", "amostras")})</option>
        ))}
      </select>
    </label>
  );
}

function useSplitAudio(onError: (msg: string) => void) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => audioRef.current?.pause(), []);

  return async (play: PersonSamplePlay) => {
    const ch = play.channel ? `&channel=${encodeURIComponent(play.channel)}` : "";
    try {
      const url = await authMediaUrl(`/api/meetings/${play.meeting_id}/audio?t0_ms=${play.t0_ms}&t1_ms=${play.t1_ms}${ch}`);
      await playAudioClip(audioRef, url);
    } catch {
      onError("Não foi possível reproduzir o trecho de áudio.");
    }
  };
}

async function submitSplitRequest(
  person: PersonItem,
  selected: number[],
  destId: string,
  newName: string,
  role: string,
  company: string,
): Promise<string> {
  await api.post(`/api/people/${person.id}/split`, {
    sample_ids: selected,
    target_person_id: destId ? Number(destId) : null,
    new_name: newName.trim(),
    role: role.trim(),
    company: company.trim(),
  });
  return `${plural(selected.length, "amostra separada", "amostras separadas")} do perfil de ${person.name}`;
}

function useSplitState(person: PersonItem, onDone: (msg: string) => void) {
  const [selected, setSelected] = useState<number[]>([]);
  const [groupIdx, setGroupIdx] = useState("-1");
  const [destId, setDestId] = useState("");
  const [newName, setNewName] = useState("");
  const [role, setRole] = useState("");
  const [company, setCompany] = useState("");
  const [busy, setBusy] = useState(false);
  const [invalidatingId, setInvalidatingId] = useState<number | null>(null);
  const [submitErr, setSubmitErr] = useState("");
  const samplesRes = useResource<PersonSamplesResponse>(`people:samples:${person.id}`, (signal) =>
    api.get<PersonSamplesResponse>(`/api/people/${person.id}/samples`, { signal }),
  );
  const playSample = useSplitAudio(setSubmitErr);

  const invalidateSample = async (sampleId: number) => {
    setInvalidatingId(sampleId); setSubmitErr("");
    try {
      await api.post(`/api/people/${person.id}/samples/${sampleId}/invalidate`, {});
      setSelected((prev) => prev.filter((x) => x !== sampleId));
      invalidate("people:");
    } catch (e) {
      setSubmitErr(e instanceof Error ? e.message : "Não foi possível invalidar a amostra");
    } finally { setInvalidatingId(null); }
  };

  const submit = async () => {
    if (selected.length === 0) return setSubmitErr("Selecione ao menos uma amostra para separar.");
    if (!destId && !newName.trim()) return setSubmitErr("Informe o nome da nova pessoa ou escolha um perfil existente.");
    setBusy(true); setSubmitErr("");
    try {
      onDone(await submitSplitRequest(person, selected, destId, newName, role, company));
    } catch (e) {
      setSubmitErr(e instanceof Error ? e.message : "Não foi possível separar o perfil");
    } finally { setBusy(false); }
  };

  return {
    selected, setSelected, groupIdx, setGroupIdx, destId, setDestId,
    newName, setNewName, role, setRole, company, setCompany,
    busy, invalidatingId, submitErr, samplesRes, playSample, invalidateSample, submit,
  };
}

interface SplitProfileModalProps {
  person: PersonItem;
  people: PersonItem[];
  onDone: (msg: string) => void;
  onClose: () => void;
}

// Modal de separação de amostras de voz com scrim, skeleton, role="dialog" e foco preso (F6.3, F6.7, U-213, U-214)
export function SplitProfileModal({ person, people, onDone, onClose }: SplitProfileModalProps) {
  const st = useSplitState(person, onDone);
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogA11y(dialogRef, onClose);
  const groups = st.samplesRes.data?.suggested_groups ?? [];
  const selectGroup = (val: string) => {
    st.setGroupIdx(val);
    const idx = Number(val);
    if (idx >= 0 && groups[idx]) st.setSelected(groups[idx]);
  };
  const toggleSample = (id: number) => {
    st.setGroupIdx("-1");
    st.setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-4 backdrop-blur-xs">
      <div
        ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}
        className="w-full max-w-xl space-y-4 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-float)]"
      >
        <SplitModalHeader titleId={titleId} personName={person.name} onClose={onClose} />
        {st.samplesRes.error && <InlineError message={st.samplesRes.error.message} onRetry={st.samplesRes.reload} />}
        {st.submitErr && <InlineError message={st.submitErr} />}
        <SubgroupSelector groups={groups} groupIdx={st.groupIdx} onSelect={selectGroup} />
        <div className="max-h-52 space-y-1 overflow-y-auto rounded-[8px] border border-[var(--border)] bg-[var(--bg-app)] p-2">
          <SampleList
            loading={st.samplesRes.loading && !st.samplesRes.data} samples={st.samplesRes.data?.samples ?? []}
            selected={st.selected} invalidatingId={st.invalidatingId}
            onToggle={toggleSample} onPlay={st.playSample} onInvalidate={(id) => void st.invalidateSample(id)}
          />
        </div>
        <SplitDestination
          others={people.filter((p) => p.id !== person.id)} destId={st.destId} newName={st.newName} role={st.role} company={st.company}
          onDestChange={st.setDestId} onNewNameChange={st.setNewName} onRoleChange={st.setRole} onCompanyChange={st.setCompany}
        />
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" disabled={st.busy || st.selected.length === 0} onClick={() => void st.submit()}>
            {st.busy ? "Separando…" : `Separar (${st.selected.length})`}
          </Button>
        </div>
      </div>
    </div>
  );
}
