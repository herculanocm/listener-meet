import { useState } from "react";
import { CheckCircle2, HardDrive } from "lucide-react";
import { api, NO_TIMEOUT } from "../../api/client";
import type { AboutInfo, StorageStats } from "../../api/types";
import { Button, Card, InlineError } from "../../components/Primitives";
import { formatBytes, plural } from "../../lib/format";

// Cartão de armazenamento e backup com escala tipográfica Fluent e erro explícito (F6.3, 1K.1, 1K.2, U-214)
export function StorageSection({ storage }: { storage: StorageStats }) {
  const [backupMsg, setBackupMsg] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const runBackup = async () => {
    setBusy(true);
    setError("");
    try {
      const res = await api.post<{ files: unknown[]; total_bytes: number; folder_name: string }>("/api/storage/backup", {}, NO_TIMEOUT);
      setBackupMsg(`Backup criado em ${res.folder_name} (${formatBytes(res.total_bytes)})`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível criar o backup");
    } finally {
      setBusy(false);
    }
  };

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
      action={<Button size="sm" variant="primary" disabled={busy} onClick={() => void runBackup()}><HardDrive className="h-3.5 w-3.5" /> {busy ? "Gerando…" : "Fazer backup agora"}</Button>}
    >
      <div className="space-y-3">
        {error && <InlineError message={error} onRetry={() => void runBackup()} />}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {metrics.map((m) => (
            <div key={m.label} className="rounded-[8px] bg-[var(--bg-app)] p-3">
              <div className="text-xs leading-4 text-[var(--text-muted)]">{m.label}</div>
              <div className="text-base leading-[22px] font-semibold tabular-nums">{m.value}</div>
            </div>
          ))}
        </div>
        {backupMsg && <div className="flex items-center gap-2 text-xs leading-4 text-[var(--success)]"><CheckCircle2 className="h-4 w-4 shrink-0" /> {backupMsg}</div>}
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
