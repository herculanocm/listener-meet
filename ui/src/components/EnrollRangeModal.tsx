import { useEffect, useId, useRef, useState } from "react";
import { AudioLines, Play, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { MeetingItem, PersonItem } from "../api/types";
import { useDialogA11y } from "../lib/keyboard";
import { Button, InlineError } from "./Primitives";

const FIELD_CLS = "mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)]";

function PersonSelector({ people, fixedPerson, personId, newPersonName, onPersonChange, onNewPersonNameChange }: {
  people: PersonItem[]; fixedPerson?: PersonItem; personId: string; newPersonName: string;
  onPersonChange: (v: string) => void; onNewPersonNameChange: (v: string) => void;
}) {
  if (fixedPerson) {
    return <div className="rounded-[4px] bg-[var(--bg-app)] px-3 py-2 text-xs text-[var(--text)]">Perfil: <strong>{fixedPerson.name}</strong></div>;
  }
  return (
    <div className="space-y-2">
      <label className="block">
        <span className="font-medium text-[var(--text-secondary)]">Pessoa</span>
        <select value={personId} onChange={(e) => onPersonChange(e.target.value)} className={FIELD_CLS}>
          {people.map((p) => <option key={p.id} value={String(p.id)}>{p.name} {p.is_me ? "(Você)" : ""}</option>)}
          <option value="__new__">+ Criar nova pessoa…</option>
        </select>
      </label>
      {personId === "__new__" && (
        <input value={newPersonName} onChange={(e) => onNewPersonNameChange(e.target.value)}
          placeholder="Nome completo da nova pessoa" className={FIELD_CLS} />
      )}
    </div>
  );
}

interface EnrollRangeFieldsProps {
  people: PersonItem[]; meetings?: MeetingItem[]; fixedPerson?: PersonItem;
  fixedMeeting?: { id: number; title: string; duration_ms: number | null };
  personId: string; newPersonName: string; meetingId: string; channel: "R" | "L"; startSec: number; endSec: number;
  onPersonChange: (v: string) => void; onNewPersonNameChange: (v: string) => void; onMeetingChange: (v: string) => void;
  onChannelChange: (v: "R" | "L") => void; onStartSecChange: (v: number) => void; onEndSecChange: (v: number) => void;
}

function EnrollRangeFields(p: EnrollRangeFieldsProps) {
  return (
    <div className="space-y-3 text-xs">
      <PersonSelector people={p.people} fixedPerson={p.fixedPerson} personId={p.personId} newPersonName={p.newPersonName}
        onPersonChange={p.onPersonChange} onNewPersonNameChange={p.onNewPersonNameChange} />
      {!p.fixedMeeting ? (
        <label className="block">
          <span className="font-medium text-[var(--text-secondary)]">Reunião</span>
          <select value={p.meetingId} onChange={(e) => p.onMeetingChange(e.target.value)} className={FIELD_CLS}>
            {(p.meetings || []).map((m) => <option key={m.id} value={String(m.id)}>{m.title} ({Math.round((m.duration_ms || 0) / 1000)} s)</option>)}
          </select>
        </label>
      ) : (
        <div className="rounded-[4px] bg-[var(--bg-app)] px-3 py-2 text-xs text-[var(--text)]">Reunião: <strong>{p.fixedMeeting.title}</strong></div>
      )}
      <label className="block">
        <span className="font-medium text-[var(--text-secondary)]">Origem do áudio</span>
        <select value={p.channel} onChange={(e) => p.onChannelChange(e.target.value === "L" ? "L" : "R")} className={FIELD_CLS}>
          <option value="R">Áudio dos participantes (saída da reunião)</option>
          <option value="L">Seu microfone</option>
        </select>
      </label>
      <div className="grid grid-cols-2 gap-3">
        <label className="block">
          <span className="font-medium text-[var(--text-secondary)]">Início (s)</span>
          <input type="number" min={0} value={p.startSec} onChange={(e) => p.onStartSecChange(Math.max(0, Number(e.target.value)))} className={`${FIELD_CLS} tabular-nums`} />
        </label>
        <label className="block">
          <span className="font-medium text-[var(--text-secondary)]">Fim (s)</span>
          <input type="number" min={1} value={p.endSec} onChange={(e) => p.onEndSecChange(Math.max(0, Number(e.target.value)))} className={`${FIELD_CLS} tabular-nums`} />
        </label>
      </div>
    </div>
  );
}

async function submitEnrollRange(params: {
  fixedPerson?: PersonItem; personId: string; newPersonName: string; meetingId: string;
  channel: "R" | "L"; startSec: number; endSec: number;
}): Promise<void> {
  if (!params.meetingId) throw new Error("Escolha uma reunião com áudio gravado.");
  if (params.endSec - params.startSec < 1) throw new Error("O fim precisa ficar ao menos 1 segundo depois do início.");
  let targetPid = params.fixedPerson ? params.fixedPerson.id : params.personId === "__new__" ? 0 : Number(params.personId);
  if (!params.fixedPerson && params.personId === "__new__") {
    if (!params.newPersonName.trim()) throw new Error("Informe o nome da nova pessoa.");
    const created = await api.post<{ id: number }>("/api/people", { name: params.newPersonName.trim() });
    targetPid = created.id;
  }
  if (!targetPid) throw new Error("Escolha uma pessoa para cadastrar a voz.");
  await api.post(`/api/people/${targetPid}/enroll-range`, {
    meeting_id: Number(params.meetingId),
    channel: params.channel,
    t0_ms: Math.max(0, Math.round(params.startSec * 1000)),
    t1_ms: Math.round(params.endSec * 1000),
  });
}

function EnrollModalHeader({ titleId, onClose }: { titleId: string; onClose: () => void }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div>
        <h2 id={titleId} className="m-0 flex items-center gap-2 text-base leading-[22px] font-semibold text-[var(--text)]">
          <AudioLines className="h-4 w-4 text-[var(--accent)]" /> Cadastrar voz de trecho livre
        </h2>
        <p className="mt-0.5 mb-0 text-xs text-[var(--text-muted)]">Selecione um trecho limpo onde só essa pessoa fala (mínimo 1 s) para gerar uma amostra oficial no perfil.</p>
      </div>
      <Button size="icon" variant="ghost" onClick={onClose} title="Fechar" aria-label="Fechar"><X className="h-4 w-4" /></Button>
    </div>
  );
}

interface EnrollRangeModalProps {
  people: PersonItem[];
  meetings?: MeetingItem[];
  fixedPerson?: PersonItem;
  fixedMeeting?: { id: number; title: string; duration_ms: number | null };
  initialStartSec?: number;
  initialEndSec?: number;
  initialChannel?: "R" | "L";
  onEnqueued: (msg: string) => void;
  onClose: () => void;
}

function useEnrollPreviewAudio(onError: (msg: string) => void) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => audioRef.current?.pause(), []);
  return async (meetingId: string, channel: "R" | "L", startSec: number, endSec: number) => {
    if (!meetingId || endSec <= startSec) return;
    onError("");
    try {
      const t0 = Math.max(0, Math.round(startSec * 1000));
      const url = await authMediaUrl(`/api/meetings/${meetingId}/audio?channel=${channel}&t0_ms=${t0}&t1_ms=${Math.max(t0 + 500, Math.round(endSec * 1000))}`);
      if (!audioRef.current) audioRef.current = new Audio();
      audioRef.current.pause(); audioRef.current.src = url; await audioRef.current.play();
    } catch (e) { onError(e instanceof Error ? e.message : "Não foi possível reproduzir o trecho"); }
  };
}

// Modal de cadastro de perfil de voz a partir de trecho livre (F6.3, F6.7, U-213, U-214)
export function EnrollRangeModal({
  people, meetings, fixedPerson, fixedMeeting, initialStartSec = 0, initialEndSec = 5, initialChannel = "R", onEnqueued, onClose,
}: EnrollRangeModalProps) {
  const [personId, setPersonId] = useState(fixedPerson ? String(fixedPerson.id) : people[0] ? String(people[0].id) : "");
  const [newPersonName, setNewPersonName] = useState("");
  const [meetingId, setMeetingId] = useState(fixedMeeting ? String(fixedMeeting.id) : meetings?.[0] ? String(meetings[0].id) : "");
  const [channel, setChannel] = useState<"R" | "L">(initialChannel);
  const [startSec, setStartSec] = useState(initialStartSec);
  const [endSec, setEndSec] = useState(Math.max(initialEndSec, initialStartSec + 1));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogA11y(dialogRef, onClose);
  const playPreview = useEnrollPreviewAudio(setError);

  const submit = async () => {
    setBusy(true); setError("");
    try { await submitEnrollRange({ fixedPerson, personId, newPersonName, meetingId, channel, startSec, endSec }); onEnqueued("Cadastro de voz de trecho livre enfileirado na fila pesada."); }
    catch (e) { setError(e instanceof Error ? e.message : "Não foi possível enfileirar o trecho"); }
    finally { setBusy(false); }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-4 backdrop-blur-xs">
      <div
        ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}
        className="w-full max-w-md space-y-4 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-float)]"
      >
        <EnrollModalHeader titleId={titleId} onClose={onClose} />
        {error && <InlineError message={error} />}
        <EnrollRangeFields people={people} meetings={meetings} fixedPerson={fixedPerson} fixedMeeting={fixedMeeting} personId={personId}
          newPersonName={newPersonName} meetingId={meetingId} channel={channel} startSec={startSec} endSec={endSec} onPersonChange={setPersonId}
          onNewPersonNameChange={setNewPersonName} onMeetingChange={setMeetingId} onChannelChange={setChannel} onStartSecChange={setStartSec} onEndSecChange={setEndSec} />
        <div className="flex items-center justify-between gap-2 pt-1">
          <Button size="sm" variant="secondary" disabled={!meetingId || endSec <= startSec} onClick={() => void playPreview(meetingId, channel, startSec, endSec)}><Play className="h-4 w-4" /> Ouvir trecho</Button>
          <div className="flex gap-2"><Button variant="ghost" onClick={onClose}>Cancelar</Button><Button variant="primary" disabled={busy || !meetingId} onClick={() => void submit()}>{busy ? "Enfileirando…" : "Enfileirar cadastro"}</Button></div>
        </div>
      </div>
    </div>
  );
}
