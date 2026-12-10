import { useCallback, useId, useRef, useState } from "react";
import { Upload, Users, X } from "lucide-react";
import { api } from "../api/client";
import type {
  ContactDiffItem,
  ContactsApplyResponse,
  ContactsPreviewResponse,
  ContactSyncMode,
  ContactSyncSource,
} from "../api/types";
import { useDialogA11y } from "../lib/keyboard";
import { Badge, Button, InlineError } from "./Primitives";

interface ContactsSyncModalProps {
  open: boolean;
  onClose: () => void;
  onDone: (msg: string) => void;
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function SourceAndModeControls({
  source,
  mode,
  filename,
  busy,
  onSourceChange,
  onModeChange,
  onFileSelected,
}: {
  source: ContactSyncSource;
  mode: ContactSyncMode;
  filename: string;
  busy: boolean;
  onSourceChange: (s: ContactSyncSource) => void;
  onModeChange: (m: ContactSyncMode) => void;
  onFileSelected: (file: File | null) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="block">
          <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Origem dos contatos</span>
          <select value={source} disabled={busy} onChange={(e) => onSourceChange(e.target.value as ContactSyncSource)}
            data-testid="contacts-sync-source-select"
            className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)]">
            <option value="upload">Arquivo (CSV, vCard .vcf ou JSON)</option>
            <option value="m365">Microsoft 365</option>
            <option value="local_json">JSON local (Power Automate)</option>
          </select>
        </label>
        <label className="block">
          <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Quem importar</span>
          <select value={mode} disabled={busy} onChange={(e) => onModeChange(e.target.value as ContactSyncMode)}
            data-testid="contacts-sync-mode-select"
            className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)]">
            <option value="existing_and_meetings">Apenas cadastrados e participantes de reuniões</option>
            <option value="all">Toda a lista da origem</option>
          </select>
        </label>
      </div>
      {source === "upload" && (
        <label className="flex cursor-pointer items-center justify-between gap-2 rounded-[6px] border border-dashed border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 py-2 text-xs text-[var(--text-secondary)]">
          <span className="flex items-center gap-2 truncate">
            <Upload className="h-4 w-4 shrink-0" />
            {filename ? filename : "Escolher arquivo .csv, .vcf ou .json…"}
          </span>
          <input type="file" accept=".csv,.vcf,.vcard,.json,.txt" disabled={busy} data-testid="contacts-sync-file-input"
            onChange={(e) => onFileSelected(e.target.files?.[0] ?? null)} className="sr-only" />
        </label>
      )}
    </div>
  );
}

function DiffRow({ item, kind }: { item: ContactDiffItem; kind: "create" | "update" | "ambiguous" }) {
  const badge = kind === "create"
    ? <Badge tone="success">Novo</Badge>
    : kind === "update"
      ? <Badge tone="info">Atualizar</Badge>
      : <Badge tone="warning">Ambíguo</Badge>;
  const changesText = Object.entries(item.changes || {})
    .map(([field, c]) => `${field}: "${c.before || "—"}" → "${c.after}"`)
    .join(" · ");
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-2.5 py-2 text-xs last:border-b-0">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          {badge}
          <span className="truncate font-medium text-[var(--text)]">{item.name || item.email}</span>
          {item.email && <span className="truncate font-mono text-[11px] text-[var(--text-muted)]">{item.email}</span>}
        </div>
        {(changesText || item.role || item.reason) && (
          <p className="mt-0.5 mb-0 truncate text-[11px] text-[var(--text-secondary)]">
            {changesText || [item.role, item.company, item.reason].filter(Boolean).join(" · ")}
          </p>
        )}
      </div>
    </div>
  );
}

function PreviewResults({ preview }: { preview: ContactsPreviewResponse }) {
  const { counts } = preview;
  const rows: Array<{ key: string; item: ContactDiffItem; kind: "create" | "update" | "ambiguous" }> = [
    ...preview.to_update.map((item, idx) => ({ key: `u-${idx}-${item.email}`, item, kind: "update" as const })),
    ...preview.to_create.map((item, idx) => ({ key: `c-${idx}-${item.email}`, item, kind: "create" as const })),
    ...preview.skipped_ambiguous.map((item, idx) => ({ key: `a-${idx}-${item.email}`, item, kind: "ambiguous" as const })),
  ];
  return (
    <div className="space-y-2" data-testid="contacts-sync-preview">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone="info">{counts.update} atualizado(s)</Badge>
        <Badge tone="success">{counts.create} novo(s)</Badge>
        <Badge tone="neutral">{counts.unchanged} igual(is)</Badge>
        {counts.skipped_ambiguous > 0 && <Badge tone="warning">{counts.skipped_ambiguous} ambíguo(s)</Badge>}
      </div>
      {rows.length > 0 ? (
        <div className="max-h-56 overflow-y-auto rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)]">
          {rows.map((r) => <DiffRow key={r.key} item={r.item} kind={r.kind} />)}
        </div>
      ) : (
        <p className="m-0 text-xs text-[var(--text-muted)]">Nenhuma alteração pendente nesta seleção.</p>
      )}
    </div>
  );
}

function useContactsSyncState(onDone: (msg: string) => void) {
  const [source, setSource] = useState<ContactSyncSource>("upload");
  const [mode, setMode] = useState<ContactSyncMode>("existing_and_meetings");
  const [filename, setFilename] = useState("");
  const [contentB64, setContentB64] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<ContactsPreviewResponse | null>(null);

  const handleFileSelected = async (file: File | null) => {
    setPreview(null);
    setError("");
    if (!file) { setFilename(""); setContentB64(""); return; }
    const buf = new Uint8Array(await file.arrayBuffer());
    setFilename(file.name);
    setContentB64(bytesToBase64(buf));
  };

  const payload = () => (source === "upload" ? { source, mode, filename, content_b64: contentB64 } : { source, mode });

  const runPreview = async () => {
    if (source === "upload" && !contentB64) { setError("Selecione um arquivo CSV, vCard ou JSON primeiro."); return; }
    setBusy(true); setError("");
    try { setPreview(await api.post<ContactsPreviewResponse>("/api/integrations/contacts/preview", payload())); }
    catch (e) { setError(e instanceof Error ? e.message : "Erro ao gerar prévia dos contatos."); }
    finally { setBusy(false); }
  };

  const runApply = async () => {
    setBusy(true); setError("");
    try {
      const res = await api.post<ContactsApplyResponse>("/api/integrations/contacts/apply", payload());
      onDone(`Contatos sincronizados: ${res.created} criado(s) e ${res.updated} atualizado(s).`);
    } catch (e) { setError(e instanceof Error ? e.message : "Erro ao aplicar alterações."); }
    finally { setBusy(false); }
  };

  return {
    source, setSource: (s: ContactSyncSource) => { setSource(s); setPreview(null); setError(""); },
    mode, setMode: (m: ContactSyncMode) => { setMode(m); setPreview(null); },
    filename, busy, error, preview, handleFileSelected, runPreview, runApply,
  };
}

function ContactsSyncModalInner({ onClose, onDone }: Omit<ContactsSyncModalProps, "open">) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const st = useContactsSyncState(onDone);
  const busyRef = useRef(st.busy);
  busyRef.current = st.busy;
  const handleClose = useCallback(() => { if (!busyRef.current) onClose(); }, [onClose]);
  useDialogA11y(dialogRef, handleClose);

  const pendingChanges = st.preview ? st.preview.counts.create + st.preview.counts.update : 0;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-4 backdrop-blur-xs"
      onMouseDown={(e) => { if (e.target === e.currentTarget && !st.busy) onClose(); }}>
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}
        data-testid="contacts-sync-modal"
        className="w-full max-w-2xl space-y-4 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-float)]">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[6px] bg-[var(--accent-soft)] text-[var(--accent)]">
              <Users className="h-4 w-4" />
            </span>
            <div>
              <h2 id={titleId} className="type-subtitle m-0 text-[var(--text)]">Importar e sincronizar contatos</h2>
              <p className="mt-0.5 mb-0 text-xs text-[var(--text-secondary)]">
                Revise a prévia de nomes e cargos antes de gravar no banco local.
              </p>
            </div>
          </div>
          <Button size="icon" variant="ghost" disabled={st.busy} onClick={handleClose} title="Fechar" aria-label="Fechar">
            <X className="h-4 w-4" />
          </Button>
        </div>
        <SourceAndModeControls source={st.source} mode={st.mode} filename={st.filename} busy={st.busy}
          onSourceChange={st.setSource} onModeChange={st.setMode} onFileSelected={(f) => void st.handleFileSelected(f)} />
        {st.error && <InlineError message={st.error} />}
        {st.preview && <PreviewResults preview={st.preview} />}
        <div className="flex flex-wrap justify-end gap-2 pt-1">
          <Button variant="secondary" disabled={st.busy} onClick={handleClose}>Cancelar</Button>
          <Button variant="secondary" disabled={st.busy} onClick={() => void st.runPreview()} data-testid="contacts-sync-preview-btn">
            {st.busy ? "Carregando…" : "Gerar prévia"}
          </Button>
          <Button variant="primary" disabled={st.busy || pendingChanges === 0} onClick={() => void st.runApply()} data-testid="contacts-sync-apply-btn">
            Aplicar alterações
          </Button>
        </div>
      </div>
    </div>
  );
}

// Modal acessível de importação e sincronização de contatos (F6.18, U-235)
export function ContactsSyncModal({ open, ...rest }: ContactsSyncModalProps) {
  if (!open) return null;
  return <ContactsSyncModalInner {...rest} />;
}
