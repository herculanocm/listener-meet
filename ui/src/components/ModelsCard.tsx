import { useCallback, useEffect, useState } from "react";
import { Download, RefreshCw, X } from "lucide-react";
import { api, onEvent } from "../api/client";
import type { ModelsStatus, PrepareState } from "../api/types";
import { Badge, Button, Card, InlineError, Skeleton, type Tone } from "./Primitives";

function PrepareProgressBox({ prep, onCancel }: { prep: PrepareState; onCancel: () => void }) {
  const pct = Math.round((prep.fraction || 0) * 100);
  return (
    <div className="space-y-1.5 rounded-[8px] border border-[var(--border)] bg-[var(--accent-soft)] p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium text-[var(--text)]">
          Preparando {prep.what === "rag" ? "busca local" : "ao vivo"}
          {prep.model ? ` (${prep.model})` : ""} · {pct}%
        </span>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          <X className="h-3.5 w-3.5" /> Cancelar
        </Button>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--meter-track)]">
        <div className="h-full bg-[var(--accent)] transition-all" style={{ width: `${pct}%` }} />
      </div>
      {prep.status && <div className="text-xs leading-4 text-[var(--text-muted)]">{prep.status}</div>}
    </div>
  );
}

function ModelStatusRow({ title, subtitle, badgeText, badgeTone, actionLabel, showAction, disabled, onAction }: {
  title: string;
  subtitle: string;
  badgeText: string;
  badgeTone: Tone;
  actionLabel: string;
  showAction: boolean;
  disabled: boolean;
  onAction: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] bg-[var(--bg-app)] p-3">
      <div>
        <div className="font-medium text-[var(--text)]">{title}</div>
        <div className="text-[var(--text-muted)]">{subtitle}</div>
      </div>
      <div className="flex items-center gap-2">
        <Badge tone={badgeTone}>{badgeText}</Badge>
        {showAction && (
          <Button size="sm" disabled={disabled} onClick={onAction}>
            <Download className="h-3.5 w-3.5" /> {actionLabel}
          </Button>
        )}
      </div>
    </div>
  );
}

function ModelsRows({ st, focus, running, busy, onStart }: {
  st: ModelsStatus;
  focus?: "live" | "rag";
  running: boolean;
  busy: boolean;
  onStart: (what: "live" | "rag") => void;
}) {
  const [showAdvanced, setShowAdvanced] = useState(false);
  return (
    <>
      <ModelStatusRow
        title="Legenda ao vivo (Whisper)"
        subtitle={st.live.status_text}
        badgeText={st.live.ready ? "Prontos" : "Falta baixar"}
        badgeTone={st.live.ready ? "success" : "warning"}
        actionLabel={st.live.ready ? "Verificar / baixar" : `Preparar (${st.live.missing_size_mb || "~600"} MB)`}
        showAction={!st.live.ready || focus === "live"}
        disabled={running || busy}
        onAction={() => onStart("live")}
      />
      <ModelStatusRow
        title="Busca local por sentido"
        subtitle={st.rag.status_text}
        badgeText={st.rag.ready ? "Pronta" : "Não baixada"}
        badgeTone={st.rag.ready ? "success" : "neutral"}
        actionLabel="Preparar busca local"
        showAction={!st.rag.ready || focus === "rag"}
        disabled={running || busy}
        onAction={() => onStart("rag")}
      />
      <div className="rounded-[8px] bg-[var(--bg-app)] px-3 py-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[var(--text-secondary)]">Perfis de voz e identificação de falantes</span>
          <Badge tone={st.pyannote.ready ? "success" : "neutral"}>
            {st.pyannote.ready ? "Baixados" : "Baixa no 1º processamento"}
          </Badge>
        </div>
        <div className="mt-1 text-xs leading-4 text-[var(--text-muted)]">
          <button type="button" onClick={() => setShowAdvanced((v) => !v)} className="cursor-pointer hover:text-[var(--text)]">
            {showAdvanced ? "Ocultar Avançado" : "Avançado"}
          </button>
          {showAdvanced && <p className="mt-1 mb-0">Motor de separação de vozes: pyannote · Embeddings locais: e5-small.</p>}
        </div>
      </div>
    </>
  );
}

function useModelsStatus() {
  const [st, setSt] = useState<ModelsStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoadError("");
    try {
      setSt(await api.get<ModelsStatus>("/api/models/status"));
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : "Não foi possível carregar o status dos modelos.");
    }
  }, []);

  useEffect(() => {
    void load();
    return onEvent("models.prepare", (data) => {
      const p = data as unknown as PrepareState;
      setSt((prev) => (prev ? { ...prev, prepare: p } : prev));
      if (p.state === "done" || p.state === "error") { void load(); setBusy(false); }
    });
  }, [load]);

  return { st, loadError, actionError, setActionError, busy, setBusy, load };
}

// Cartão de modelos locais via barramento SSE único onEvent e erros com InlineError (F6.3, 1K.1, U-213, U-214)
export function ModelsCard({ focus }: { focus?: "live" | "rag" }) {
  const m = useModelsStatus();

  const start = async (what: "live" | "rag") => {
    m.setBusy(true);
    m.setActionError("");
    try {
      await api.post("/api/models/prepare", { what });
      await m.load();
    } catch (e) {
      m.setActionError(e instanceof Error ? e.message : "Não foi possível iniciar o preparo dos modelos.");
    } finally {
      m.setBusy(false);
    }
  };

  const cancel = async () => {
    m.setActionError("");
    try { await api.post("/api/models/cancel"); }
    catch (e) { m.setActionError(e instanceof Error ? e.message : "Não foi possível cancelar o download."); }
  };

  return (
    <Card
      title="Modelos na própria máquina (CPU)"
      subtitle="Baixe antes para usar legenda ao vivo e busca sem rede e sem custo por uso"
      action={<Button size="sm" variant="ghost" onClick={() => void m.load()}><RefreshCw className="h-3.5 w-3.5" /> Atualizar</Button>}
    >
      {m.loadError && !m.st ? (
        <InlineError message={m.loadError} onRetry={() => void m.load()} />
      ) : !m.st ? (
        <Skeleton lines={3} />
      ) : (
        <div className="space-y-3 text-xs leading-4">
          {m.loadError && <InlineError message={m.loadError} onRetry={() => void m.load()} />}
          {m.actionError && <InlineError message={m.actionError} />}
          <ModelsRows st={m.st} focus={focus} running={m.st.prepare.state === "running"} busy={m.busy} onStart={(w) => void start(w)} />
          {m.st.prepare.state === "running" && <PrepareProgressBox prep={m.st.prepare} onCancel={() => void cancel()} />}
          {m.st.prepare.state === "error" && m.st.prepare.message && <InlineError message={m.st.prepare.message} />}
        </div>
      )}
    </Card>
  );
}
