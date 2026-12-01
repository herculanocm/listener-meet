import { useState } from "react";
import { AlertCircle, RefreshCw } from "lucide-react";
import { setManualConnection } from "../api/client";
import { Button } from "../components/Primitives";
import { usePolling } from "../lib/usePolling";

// Tela de conexão ao serviço local com nova tentativa automática a cada 2 s (F6.3, contrato 17)
export function ConnectScreen({ error, onRetry }: { error: string; onRetry: () => void }) {
  const [manualUrl, setManualUrl] = useState("http://127.0.0.1:8765");
  const [manualToken, setManualToken] = useState("");

  usePolling(onRetry, 2000, { enabled: true });

  const handleConnect = () => {
    setManualConnection(manualUrl.trim(), manualToken.trim());
    onRetry();
  };

  return (
    <div className="flex h-full items-center justify-center bg-[var(--bg-layer)] p-6">
      <div className="w-full max-w-md space-y-4 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-6 shadow-[var(--shadow-md)]">
        <div className="flex items-center gap-2.5 text-[var(--danger-text)]">
          <AlertCircle className="h-5 w-5 shrink-0" />
          <h1 className="type-subtitle text-[var(--text)]">Conectando ao core Python…</h1>
        </div>
        <p className="type-caption text-[var(--text-muted)]">
          {error}. Nova tentativa automática a cada 2 s. Inicie com{" "}
          <code className="font-mono text-[var(--text)]">python -m listener --service --open-browser</code> ou informe
          endereço e token:
        </p>
        <div className="space-y-2">
          <input
            value={manualUrl}
            onChange={(e) => setManualUrl(e.target.value)}
            placeholder="http://127.0.0.1:..."
            className="h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-layer)] px-3 font-mono text-xs leading-4 text-[var(--text)] placeholder:text-[var(--text-placeholder)]"
          />
          <input
            value={manualToken}
            onChange={(e) => setManualToken(e.target.value)}
            placeholder="Token Bearer da sessão"
            className="h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-layer)] px-3 font-mono text-xs leading-4 text-[var(--text)] placeholder:text-[var(--text-placeholder)]"
          />
        </div>
        <Button variant="primary" size="md" className="w-full justify-center" onClick={handleConnect}>
          <RefreshCw className="h-4 w-4" /> Conectar
        </Button>
      </div>
    </div>
  );
}
