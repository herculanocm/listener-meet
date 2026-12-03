import { useState } from "react";
import { api } from "../../api/client";
import type { HfTestResult, ProviderItem } from "../../api/types";
import { Badge, Button, Card, InlineError } from "../../components/Primitives";
import { providerDisplayName } from "./constants";

function HuggingFaceCard({ hfToken, onHfTokenChange }: { hfToken: string; onHfTokenChange: (next: string) => void }) {
  const [hfTest, setHfTest] = useState<HfTestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [error, setError] = useState("");

  const testToken = async () => {
    setTesting(true);
    setError("");
    try {
      setHfTest(await api.post<HfTestResult>("/api/providers/huggingface/test", { token: hfToken }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível testar o token Hugging Face");
    } finally {
      setTesting(false);
    }
  };

  return (
    <Card
      title="Hugging Face (separação de vozes)"
      subtitle="Usado para baixar os modelos de identificação de falantes e perfis de voz"
      action={
        <div className="flex items-center gap-2">
          {hfTest && <Badge tone={hfTest.tone}>{hfTest.badge}</Badge>}
          <Button size="sm" disabled={testing} onClick={() => void testToken()}>{testing ? "Testando…" : "Testar token"}</Button>
        </div>
      }
    >
      <div className="space-y-2">
        {error && <InlineError message={error} onRetry={() => void testToken()} />}
        <input
          value={hfToken}
          onChange={(e) => { onHfTokenChange(e.target.value); setHfTest(null); }}
          placeholder="hf_..."
          className="h-9 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 font-mono text-xs leading-4"
        />
        {hfTest?.message && <p className="m-0 text-xs leading-4 text-[var(--text-muted)]">{hfTest.message}</p>}
        <div className="text-xs leading-4 text-[var(--text-muted)]">
          <button type="button" onClick={() => setShowAdvanced((v) => !v)} className="cursor-pointer hover:text-[var(--text)]">
            {showAdvanced ? "Ocultar Avançado" : "Avançado"}
          </button>
          {showAdvanced && <p className="mt-1 mb-0">Motor de diarização e perfis de voz: pyannote (CP5).</p>}
        </div>
      </div>
    </Card>
  );
}

function ProviderFields({ p, onSaveField }: {
  p: ProviderItem;
  onSaveField: (field: "api_key" | "fast_model" | "strong_model" | "base_url", value: string) => void;
}) {
  const commit = (field: "api_key" | "fast_model" | "strong_model" | "base_url", value: string) => {
    // Só dispara PUT e recarga quando o valor realmente mudou (F6.7, C)
    if (value !== (p[field] || "")) onSaveField(field, value);
  };
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
      <label className="sm:col-span-3">
        <span className="text-xs leading-4 text-[var(--text-secondary)]">Chave de API</span>
        <input defaultValue={p.api_key} onBlur={(e) => commit("api_key", e.target.value)} className="mt-1 h-9 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 font-mono text-xs leading-4" />
      </label>
      <label>
        <span className="text-xs leading-4 text-[var(--text-secondary)]">Modelo rápido</span>
        <input defaultValue={p.fast_model} onBlur={(e) => commit("fast_model", e.target.value)} className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs leading-4" />
      </label>
      <label>
        <span className="text-xs leading-4 text-[var(--text-secondary)]">Modelo forte</span>
        <input defaultValue={p.strong_model} onBlur={(e) => commit("strong_model", e.target.value)} className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs leading-4" />
      </label>
      <label>
        <span className="text-xs leading-4 text-[var(--text-secondary)]">URL base (opcional)</span>
        <input defaultValue={p.base_url} onBlur={(e) => commit("base_url", e.target.value)} className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs leading-4" />
      </label>
    </div>
  );
}

function useProviderActions(providerId: string, onReload: () => Promise<void>) {
  const [testing, setTesting] = useState(false);
  const [testMsg, setTestMsg] = useState("");
  const [error, setError] = useState("");

  const putProvider = async (payload: Record<string, unknown>) => {
    setError("");
    try { await api.put(`/api/providers/${providerId}`, payload); await onReload(); }
    catch (e) { setError(e instanceof Error ? e.message : "Erro ao atualizar provedor"); }
  };

  const testConnection = async () => {
    setTesting(true);
    setError("");
    setTestMsg("Testando…");
    try {
      const res = await api.post<{ ok: boolean; latency_ms?: number; message: string }>(`/api/providers/${providerId}/test`);
      setTestMsg(res.ok ? `Conectado (${res.latency_ms} ms)` : res.message);
    } catch (e) {
      setTestMsg("");
      setError(e instanceof Error ? e.message : "Erro ao testar conexão");
    } finally {
      setTesting(false);
    }
  };

  return { testing, testMsg, error, putProvider, testConnection };
}

function ProviderCard({ p, onReload }: { p: ProviderItem; onReload: () => Promise<void> }) {
  const act = useProviderActions(p.id, onReload);
  return (
    <Card
      title={providerDisplayName(p.id)}
      subtitle={p.latency_ms ? `Última latência: ${p.latency_ms} ms` : "Chave salva localmente no banco do aplicativo"}
      action={
        <div className="flex flex-wrap items-center gap-1.5">
          {p.is_active_llm && <Badge tone="accent">IA ativa</Badge>}
          {p.is_active_embed && <Badge tone="success">Busca ativa</Badge>}
          {p.id !== "local" && <Button size="sm" disabled={act.testing} onClick={() => void act.testConnection()}>Testar conexão</Button>}
        </div>
      }
    >
      <div className="space-y-3">
        {act.error && <InlineError message={act.error} />}
        {p.id !== "local" && <ProviderFields p={p} onSaveField={(field, val) => void act.putProvider({ [field]: val })} />}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <div className="flex flex-wrap gap-2">
            {p.id !== "local" && !p.is_active_llm && <Button size="sm" onClick={() => void act.putProvider({ active_llm: true })}>Usar para IA</Button>}
            {!p.is_active_embed && <Button size="sm" onClick={() => void act.putProvider({ active_embed: true })}>Usar para busca por sentido</Button>}
          </div>
          {act.testMsg && <span className="text-xs leading-4 text-[var(--text-muted)]">{act.testMsg}</span>}
        </div>
      </div>
    </Card>
  );
}

// Seção de chaves e provedores sem jargão técnico e com tratamento explícito de erro (F6.3, 1K.1, 1K.2, U-214)
export function KeysSection({ providers, hfToken, onHfTokenChange, onReload }: {
  providers: ProviderItem[]; hfToken: string; onHfTokenChange: (next: string) => void; onReload: () => Promise<void>;
}) {
  return (
    <div className="space-y-4">
      <HuggingFaceCard hfToken={hfToken} onHfTokenChange={onHfTokenChange} />
      {providers.map((p) => <ProviderCard key={p.id} p={p} onReload={onReload} />)}
    </div>
  );
}
