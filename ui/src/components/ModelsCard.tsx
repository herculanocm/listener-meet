import { useEffect, useState } from "react";
import { Download, RefreshCw, X } from "lucide-react";
import { api, subscribeEvents } from "../api/client";
import type { ModelsStatus, PrepareState } from "../api/types";
import { Badge, Button, Card } from "./Primitives";

export function ModelsCard({ focus }: { focus?: "live" | "rag" }) {
  const [st, setSt] = useState<ModelsStatus | null>(null);
  const [busy, setBusy] = useState(false);

  const load = () => {
    api.get<ModelsStatus>("/api/models/status").then(setSt).catch(() => {});
  };

  useEffect(() => {
    load();
    let unsub: (() => void) | null = null;
    subscribeEvents((name, data) => {
      if (name === "models.prepare") {
        const p = data as unknown as PrepareState;
        setSt((prev) => (prev ? { ...prev, prepare: p } : prev));
        if (p.state === "done" || p.state === "error") {
          load();
          setBusy(false);
        }
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => unsub?.();
  }, []);

  if (!st) return null;
  const prep = st.prepare;
  const running = prep.state === "running";
  const pct = Math.round((prep.fraction || 0) * 100);

  const start = async (what: "live" | "rag") => {
    setBusy(true);
    try {
      await api.post("/api/models/prepare", { what });
      load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      title="Modelos na própria máquina (CPU)"
      subtitle="Baixe antes para usar legenda ao vivo e busca sem rede e sem custo por uso"
      action={
        <Button size="sm" variant="ghost" onClick={load}>
          <RefreshCw className="h-3.5 w-3.5" /> Atualizar
        </Button>
      }
    >
      <div className="space-y-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-[var(--bg-app)] p-3">
          <div>
            <div className="font-medium text-[var(--text)]">Legenda ao vivo (Whisper)</div>
            <div className="text-[var(--text-muted)]">{st.live.status_text}</div>
          </div>
          <div className="flex items-center gap-2">
            <Badge tone={st.live.ready ? "success" : "warning"}>{st.live.ready ? "Prontos" : "Falta baixar"}</Badge>
            {(!st.live.ready || focus === "live") && (
              <Button size="sm" disabled={running || busy} onClick={() => start("live")}>
                <Download className="h-3.5 w-3.5" />{" "}
                {st.live.ready ? "Verificar / baixar" : `Preparar (${st.live.missing_size_mb || "~600"} MB)`}
              </Button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-[var(--bg-app)] p-3">
          <div>
            <div className="font-medium text-[var(--text)]">Busca local por sentido (e5-small)</div>
            <div className="text-[var(--text-muted)]">{st.rag.status_text}</div>
          </div>
          <div className="flex items-center gap-2">
            <Badge tone={st.rag.ready ? "success" : "neutral"}>{st.rag.ready ? "Pronta" : "Não baixada"}</Badge>
            {(!st.rag.ready || focus === "rag") && (
              <Button size="sm" disabled={running || busy} onClick={() => start("rag")}>
                <Download className="h-3.5 w-3.5" /> Preparar busca local
              </Button>
            )}
          </div>
        </div>

        <div className="flex items-center justify-between rounded-lg bg-[var(--bg-app)] px-3 py-2">
          <span className="text-[var(--text-secondary)]">Perfis de voz & diarização (pyannote)</span>
          <Badge tone={st.pyannote.ready ? "success" : "neutral"}>
            {st.pyannote.ready ? "Baixados" : "Baixa no 1º processamento"}
          </Badge>
        </div>

        {running && (
          <div className="space-y-1.5 rounded-lg border border-[var(--border)] bg-[var(--accent-soft)]/30 p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-[var(--text)]">
                Preparando {prep.what === "rag" ? "busca local" : "ao vivo"}
                {prep.model ? ` (${prep.model})` : ""} · {pct}%
              </span>
              <Button size="sm" variant="ghost" onClick={() => api.post("/api/models/cancel").catch(() => {})}>
                <X className="h-3.5 w-3.5" /> Cancelar
              </Button>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
              <div className="h-full bg-[var(--accent)] transition-all" style={{ width: `${pct}%` }} />
            </div>
            {prep.status && <div className="text-[11px] text-[var(--text-muted)]">{prep.status}</div>}
          </div>
        )}

        {prep.state === "error" && prep.message && (
          <div className="rounded-lg bg-[var(--danger-bg)] px-3 py-2 text-[var(--danger)]">{prep.message}</div>
        )}
      </div>
    </Card>
  );
}
