import { useEffect, useRef, useState } from "react";
import { AudioLines, Play, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { MeetingItem, PersonItem } from "../api/types";
import { Button } from "./Primitives";

export function EnrollRangeModal({
  people,
  meetings,
  fixedPerson,
  fixedMeeting,
  initialStartSec = 0,
  initialEndSec = 5,
  initialChannel = "R",
  onEnqueued,
  onClose,
}: {
  people: PersonItem[];
  meetings?: MeetingItem[];
  fixedPerson?: PersonItem;
  fixedMeeting?: { id: number; title: string; duration_ms: number | null };
  initialStartSec?: number;
  initialEndSec?: number;
  initialChannel?: "R" | "L";
  onEnqueued: (msg: string) => void;
  onClose: () => void;
}) {
  const [personId, setPersonId] = useState(fixedPerson ? String(fixedPerson.id) : people[0] ? String(people[0].id) : "");
  const [newPersonName, setNewPersonName] = useState("");
  const [meetingId, setMeetingId] = useState(
    fixedMeeting ? String(fixedMeeting.id) : meetings?.[0] ? String(meetings[0].id) : "",
  );
  const [channel, setChannel] = useState<"R" | "L">(initialChannel);
  const [startSec, setStartSec] = useState(initialStartSec);
  const [endSec, setEndSec] = useState(Math.max(initialEndSec, initialStartSec + 1));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    return () => audioRef.current?.pause();
  }, []);

  const listen = async () => {
    if (!meetingId || endSec <= startSec) return;
    const t0 = Math.max(0, Math.round(startSec * 1000));
    const t1 = Math.max(t0 + 500, Math.round(endSec * 1000));
    const url = await authMediaUrl(`/api/meetings/${meetingId}/audio?channel=${channel}&t0_ms=${t0}&t1_ms=${t1}`);
    if (!audioRef.current) audioRef.current = new Audio();
    audioRef.current.pause();
    audioRef.current.src = url;
    audioRef.current.play().catch(() => {});
  };

  const submit = async () => {
    if (!meetingId) {
      setError("Escolha uma reunião com áudio gravado.");
      return;
    }
    if (endSec - startSec < 1) {
      setError("O fim precisa ficar ao menos 1 segundo depois do início.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      let targetPid = fixedPerson ? fixedPerson.id : personId === "__new__" ? 0 : Number(personId);
      if (!fixedPerson && personId === "__new__") {
        if (!newPersonName.trim()) {
          setError("Informe o nome da nova pessoa.");
          setBusy(false);
          return;
        }
        const created = await api.post<{ id: number }>("/api/people", { name: newPersonName.trim() });
        targetPid = created.id;
      }
      if (!targetPid) {
        setError("Escolha uma pessoa para cadastrar a voz.");
        setBusy(false);
        return;
      }
      await api.post(`/api/people/${targetPid}/enroll-range`, {
        meeting_id: Number(meetingId),
        channel,
        t0_ms: Math.max(0, Math.round(startSec * 1000)),
        t1_ms: Math.round(endSec * 1000),
      });
      onEnqueued("Cadastro de voz de trecho livre enfileirado na fila pesada.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível enfileirar o trecho");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs">
      <div className="w-full max-w-md rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-float)] space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="m-0 flex items-center gap-2 text-base font-semibold text-[var(--text)]">
              <AudioLines className="h-4 w-4 text-[var(--accent)]" /> Cadastrar voz de trecho livre
            </h2>
            <p className="mt-0.5 mb-0 text-xs text-[var(--text-muted)]">
              Selecione um trecho limpo onde só essa pessoa fala (mínimo 1 s) para gerar uma amostra oficial no perfil.
            </p>
          </div>
          <Button size="icon" variant="ghost" onClick={onClose} title="Fechar">
            <X className="h-4 w-4" />
          </Button>
        </div>

        {error && <div className="rounded-lg bg-[var(--danger-bg)] px-3 py-2 text-xs text-[var(--danger)]">{error}</div>}

        <div className="space-y-3 text-xs">
          {!fixedPerson ? (
            <div className="space-y-2">
              <label className="block">
                <span className="font-medium text-[var(--text-secondary)]">Pessoa</span>
                <select
                  value={personId}
                  onChange={(e) => setPersonId(e.target.value)}
                  className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
                >
                  {people.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {p.name} {p.is_me ? "(Você)" : ""}
                    </option>
                  ))}
                  <option value="__new__">+ Criar nova pessoa…</option>
                </select>
              </label>
              {personId === "__new__" && (
                <input
                  value={newPersonName}
                  onChange={(e) => setNewPersonName(e.target.value)}
                  placeholder="Nome completo da nova pessoa"
                  className="h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
                />
              )}
            </div>
          ) : (
            <div className="rounded-lg bg-[var(--bg-app)] px-3 py-2 text-xs text-[var(--text)]">
              Perfil: <strong>{fixedPerson.name}</strong>
            </div>
          )}

          {!fixedMeeting ? (
            <label className="block">
              <span className="font-medium text-[var(--text-secondary)]">Reunião</span>
              <select
                value={meetingId}
                onChange={(e) => setMeetingId(e.target.value)}
                className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
              >
                {(meetings || []).map((m) => (
                  <option key={m.id} value={String(m.id)}>
                    {m.title} ({Math.round((m.duration_ms || 0) / 1000)} s)
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <div className="rounded-lg bg-[var(--bg-app)] px-3 py-2 text-xs text-[var(--text)]">
              Reunião: <strong>{fixedMeeting.title}</strong>
            </div>
          )}

          <label className="block">
            <span className="font-medium text-[var(--text-secondary)]">Canal de áudio</span>
            <select
              value={channel}
              onChange={(e) => setChannel(e.target.value === "L" ? "L" : "R")}
              className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
            >
              <option value="R">Saída da reunião (canal R — participantes)</option>
              <option value="L">Seu microfone (canal L)</option>
            </select>
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="font-medium text-[var(--text-secondary)]">Início (s)</span>
              <input
                type="number"
                min={0}
                value={startSec}
                onChange={(e) => setStartSec(Math.max(0, Number(e.target.value)))}
                className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs tabular-nums"
              />
            </label>
            <label className="block">
              <span className="font-medium text-[var(--text-secondary)]">Fim (s)</span>
              <input
                type="number"
                min={1}
                value={endSec}
                onChange={(e) => setEndSec(Math.max(0, Number(e.target.value)))}
                className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs tabular-nums"
              />
            </label>
          </div>
        </div>

        <div className="flex items-center justify-between gap-2 pt-1">
          <Button size="sm" variant="secondary" disabled={!meetingId || endSec <= startSec} onClick={listen}>
            <Play className="h-3.5 w-3.5" /> Ouvir trecho
          </Button>
          <div className="flex gap-2">
            <Button variant="ghost" onClick={onClose}>
              Cancelar
            </Button>
            <Button variant="primary" disabled={busy || !meetingId} onClick={submit}>
              {busy ? "Enfileirando…" : "Enfileirar cadastro"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
