import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, HardDrive } from "lucide-react";
import { api, onEvent } from "../../api/client";
import type { AboutInfo, StorageStats } from "../../api/types";
import { Button, Card, InlineError } from "../../components/Primitives";
import { formatBytes, plural } from "../../lib/format";

type BackupFile = { name: string; stage: "copying" | "copied" | "verified" };
type BackupState = {
  service_id: string;
  id: string;
  seq: number;
  status: "idle" | "running" | "cancelling" | "done" | "failed" | "cancelled";
  files: BackupFile[];
  percent: number;
  error?: string;
  total_bytes?: number;
  meetings_count?: number;
};
const endpoint = "/api/storage/backup";
const stages = { copying: "Copiando", copied: "Copiado", verified: "Verificado" };

function useBackup() {
  const [state, setState] = useState<BackupState>();
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const running = state?.status === "running" || state?.status === "cancelling";
  const revision = useRef(0);
  const accept = useCallback((next: BackupState, authoritative: boolean) => {
    setState((prev) => {
      if (!prev) return next;
      if (prev.service_id !== next.service_id) return authoritative ? next : prev;
      return next.seq > prev.seq ? next : prev;
    });
  }, []);
  const refresh = useCallback(async () => {
    const request = ++revision.current;
    try {
      const next = await api.get<BackupState>(endpoint);
      if (revision.current === request) { accept(next, true); setError(""); }
    } catch {
      if (revision.current === request) setError("Não foi possível consultar o backup.");
    }
  }, [accept]);
  useEffect(() => {
    const off = onEvent("storage.backup", (data) => {
      accept(data as BackupState, false);
    });
    const sync = onEvent("resync", () => void refresh());
    void refresh();
    return () => { revision.current++; off(); sync(); };
  }, [accept, refresh]);
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void refresh(), 4000);
    return () => window.clearInterval(timer);
  }, [refresh, running]);
  const send = async (target?: string) => {
    setSending(true); setError("");
    const request = ++revision.current;
    try {
      const next = target === undefined
        ? await api.post<BackupState>(endpoint + "/cancel", { id: state?.id })
        : await api.post<BackupState>(endpoint, { target_dir: target });
      if (revision.current === request) accept(next, true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível atualizar o backup.");
    } finally { setSending(false); }
  };
  return { state, running, sending, send, error, refresh };
}

function BackupPanel() {
  const [target, setTarget] = useState("");
  const { state, running, sending, send, error, refresh } = useBackup();
  return (
    <div className="space-y-2 border-t border-[var(--border)] pt-3 text-xs leading-5">
      <label htmlFor="backup-target" className="font-semibold">Pasta de destino</label>
      <div className="flex flex-wrap items-center gap-2">
        <input id="backup-target" className="h-8 min-w-0 flex-1 rounded border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2"
          value={target} onChange={(e) => setTarget(e.target.value)} disabled={sending || running}
          placeholder="Caminho completo de uma pasta nova ou vazia" />
        {running ? (
          <Button size="sm" disabled={sending || state?.status === "cancelling"} onClick={() => void send()}>
            {state?.status === "cancelling" ? "Cancelando…" : "Cancelar backup"}
          </Button>
        ) : (
          <Button size="sm" variant="primary" disabled={sending || !state || !target.trim()} onClick={() => void send(target.trim())}>
            <HardDrive className="h-3.5 w-3.5" /> Fazer backup
          </Button>
        )}
      </div>
      <p className="text-[var(--text-muted)]">Prefira outro disco e uma pasta privada, fora da base e da sincronização em nuvem.
        A cópia inclui gravações e chaves de API em texto aberto. Durante o backup, a gravação fica indisponível.</p>
      {error && <InlineError message={error} onRetry={() => void refresh()} />}
      {state?.status === "failed" && <InlineError message={state.error || "Falha na verificação do backup."} />}
      <div role="status">
        {running && state && <>
          <span>{state.percent < 50 ? "Copiando bancos" : "Verificando cópia"} · {state.percent}%</span>
          <progress aria-label="Progresso do backup" className="block w-full" value={state.percent} max={100} />
        </>}
        {state?.status === "cancelled" && "Backup cancelado."}
        {state?.status === "done" && <div className="flex items-center gap-2 text-[var(--success)]">
          <CheckCircle2 className="h-4 w-4" /> Backup verificado · {plural(state.meetings_count ?? 0, "reunião", "reuniões")} · {formatBytes(state.total_bytes ?? 0)}
        </div>}
      </div>
      {state && state.files.length > 0 && (
        <ul className="max-h-40 overflow-y-auto">
          {state.files.map((file) => <li className="flex justify-between gap-2" key={file.name}>
            <span className="break-all">{file.name}</span><span>{stages[file.stage]}</span>
          </li>)}
        </ul>
      )}
    </div>
  );
}

// Cartão de armazenamento e backup com escala tipográfica Fluent e erro explícito (F6.3, 1K.1, 1K.2, U-214)
export function StorageSection({ storage }: { storage: StorageStats }) {
  const metrics = [
    { label: "Total", value: formatBytes(storage.total_bytes) },
    { label: "Principal", value: formatBytes(storage.main_bytes) },
    { label: "Áudio (FLAC)", value: formatBytes(storage.audio_bytes) },
    { label: "Tela gravada", value: formatBytes(storage.screen_bytes) },
  ];

  return (
    <Card
      title="Banco SQLite & Backup"
      subtitle={`${plural(storage.files.length, "arquivo", "arquivos")} · Esquema v${storage.schema_version} · Projeção mensal: ${formatBytes(storage.projected_monthly_bytes)}`}
    >
      <div className="space-y-3">
        <p className="text-xs text-[var(--text-muted)]">Espaço livre na origem · {formatBytes(storage.disk_free_bytes)}</p>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {metrics.map((m) => (
            <div key={m.label} className="rounded-[8px] bg-[var(--bg-app)] p-3">
              <div className="text-xs leading-4 text-[var(--text-muted)]">{m.label}</div>
              <div className="text-base leading-[22px] font-semibold tabular-nums">{m.value}</div>
            </div>
          ))}
        </div>
        <BackupPanel />
      </div>
    </Card>
  );
}

export function AboutSection({ about }: { about: AboutInfo }) {
  return (
    <div className="space-y-4">
      <Card title={`${about.name} · ${about.version_label}`} subtitle={about.tagline}>
        <div className="space-y-2 text-xs leading-4 text-[var(--text-secondary)]">
          <p className="m-0">Autor: <strong>{about.author}</strong> · Licença: <strong>{about.license}</strong> · Python {about.python} ({about.system})</p>
          <p className="m-0">
            Repositório: <a href={about.repository} target="_blank" rel="noreferrer" className="text-[var(--accent)] hover:underline">{about.repository}</a>
          </p>
          <div className="mt-3 rounded-[8px] bg-[var(--accent-soft)] p-3 text-[var(--text)]">
            <strong>Apoiar o projeto:</strong> Pix ({about.pix_amount}) ou PayPal ({about.paypal_amount}) — <code className="font-mono">{about.donation_email}</code>
          </div>
        </div>
      </Card>
      <Card title="Créditos" subtitle={plural(about.credits.length, "biblioteca open source", "bibliotecas open source")}>
        <div className="grid grid-cols-1 gap-1.5 text-xs leading-4 sm:grid-cols-2">
          {about.credits.map((c) => (
            <div key={c.name} className="flex items-center justify-between rounded-[4px] bg-[var(--bg-app)] px-2.5 py-1.5">
              <span className="font-medium text-[var(--text)]">{c.name}</span>
              <span className="text-[var(--text-muted)]">{c.license}</span>
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}
