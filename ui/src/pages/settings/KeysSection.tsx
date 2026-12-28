import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api } from "../../api/client";
import type { HfTestResult, ProviderItem, ProviderModelOption } from "../../api/types";
import { Badge, Button, Card, InlineError } from "../../components/Primitives";
import { providerDisplayName } from "./constants";
import { ProviderModelSelect } from "./ProviderModelSelect";
import { useProviderModels } from "./useProviderModels";

const EMPTY_MODELS: ProviderModelOption[] = [];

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

function ProviderFields({ p, apiKey, baseUrl, apiModels, loadingModels, onApiKeyChange, onBaseUrlChange, onSaveField }: {
  p: ProviderItem;
  apiKey: string;
  baseUrl: string;
  apiModels: ProviderModelOption[];
  loadingModels: boolean;
  onApiKeyChange: (next: string) => void;
  onBaseUrlChange: (next: string) => void;
  onSaveField: (field: "api_key" | "fast_model" | "strong_model" | "base_url", value: string) => void;
}) {
  const commit = (field: "api_key" | "fast_model" | "strong_model" | "base_url", value: string) => {
    // Só dispara PUT e recarga quando o valor realmente mudou (F6.7, C)
    if (value !== (p[field] || "")) onSaveField(field, value);
  };
  const suggested = p.suggested_models ?? EMPTY_MODELS;

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <label className="sm:col-span-2">
        <span className="text-xs leading-4 text-[var(--text-secondary)]">Chave de API</span>
        <input
          value={apiKey}
          onChange={(e) => onApiKeyChange(e.target.value)}
          onBlur={() => commit("api_key", apiKey)}
          placeholder="Cole a chave de API do provedor"
          className="mt-1 h-9 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 font-mono text-xs leading-4"
        />
      </label>
      {(["fast_model", "strong_model"] as const).map((field) => (
        <ProviderModelSelect
          key={field} providerId={p.id} providerKind={p.kind} field={field}
          label={field === "fast_model" ? "Modelo rápido" : "Modelo forte"}
          value={p[field]} defaultModel={field === "fast_model" ? p.default_fast_model : p.default_strong_model}
          apiModels={apiModels} suggestedModels={suggested} disabled={loadingModels}
          onCommit={(val) => commit(field, val)}
        />
      ))}
      <label className="sm:col-span-2">
        <span className="text-xs leading-4 text-[var(--text-secondary)]">URL base (opcional)</span>
        <input
          value={baseUrl}
          onChange={(e) => onBaseUrlChange(e.target.value)}
          onBlur={() => commit("base_url", baseUrl)}
          className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs leading-4"
        />
      </label>
    </div>
  );
}

function useProviderActions(p: ProviderItem, apiKey: string, onReload: () => Promise<void>) {
  const providerId = p.id;
  const [testing, setTesting] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [error, setError] = useState<{ message: string; retry?: () => void } | null>(null);
  const catalog = useProviderModels(p, apiKey, onReload, setStatusMsg, setError);

  const putProvider: (payload: Record<string, unknown>) => Promise<void> = useCallback(async (payload) => {
    setError(null);
    try { await api.put(`/api/providers/${providerId}`, payload); await onReload(); }
    catch (e) {
      setError({
        message: e instanceof Error ? e.message : "Erro ao atualizar provedor",
        retry: () => void putProvider(payload),
      });
    }
  }, [providerId, onReload]);

  const testConnection: (draftKey?: string) => Promise<void> = useCallback(async (draftKey) => {
    setTesting(true);
    setError(null);
    setStatusMsg("Testando…");
    try {
      const body = draftKey !== undefined ? { api_key: draftKey } : {};
      const res = await api.post<{ ok: boolean; latency_ms?: number; model?: string; message: string }>(
        `/api/providers/${providerId}/test`,
        body,
      );
      setStatusMsg(res.ok ? res.message : "");
      if (!res.ok) setError({ message: res.message, retry: () => void testConnection(draftKey) });
      else await onReload();
    } catch (e) {
      setStatusMsg("");
      setError({
        message: e instanceof Error ? e.message : "Erro ao testar conexão",
        retry: () => void testConnection(draftKey),
      });
    } finally {
      setTesting(false);
    }
  }, [providerId, onReload]);

  return { testing, statusMsg, error, putProvider, testConnection, ...catalog };
}

function providerSubtitle(p: ProviderItem, apiModelsCount: number): string {
  const parts: string[] = [];
  if (apiModelsCount > 0) parts.push(`${apiModelsCount} ${apiModelsCount === 1 ? "modelo" : "modelos"} da API`);
  else if (p.id !== "local") parts.push("Lista sugerida (clique em Buscar modelos para consultar a API)");
  if (p.latency_ms) parts.push(`Última latência: ${p.latency_ms} ms`);
  else if (parts.length === 0) parts.push("Chave salva localmente no banco do aplicativo");
  return parts.join(" · ");
}

function ProviderButtons({ p, act, apiKey }: { p: ProviderItem; act: ReturnType<typeof useProviderActions>; apiKey: string }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {p.is_active_llm && <Badge tone="accent">IA ativa</Badge>}
      {p.is_active_embed && <Badge tone="success">Busca ativa</Badge>}
      {p.id !== "local" && (
        <>
          <Button
            size="sm"
            disabled={act.loadingModels || act.testing || act.editing}
            onClick={act.refreshModels}
          >
            <RefreshCw className={`h-3 w-3 ${act.loadingModels ? "animate-spin" : ""}`} />
            {act.loadingModels ? "Buscando…" : "Buscar modelos"}
          </Button>
          <Button
            size="sm"
            disabled={act.testing || act.loadingModels || act.editing}
            onClick={() => void act.testConnection(p.id === "openai" ? undefined : apiKey)}
          >
            Testar conexão
          </Button>
        </>
      )}
    </div>
  );
}

function ProviderCard({ p, onReload }: { p: ProviderItem; onReload: () => Promise<void> }) {
  const [apiKey, setApiKey] = useState(p.api_key);
  const act = useProviderActions(p, apiKey, onReload);
  const [baseUrl, setBaseUrl] = useState(p.base_url);

  useEffect(() => { setApiKey(p.api_key); }, [p.api_key]);
  useEffect(() => { setBaseUrl(p.base_url); }, [p.base_url]);

  const apiModels = act.models ?? EMPTY_MODELS;

  return (
    <Card
      title={providerDisplayName(p.id)}
      subtitle={providerSubtitle(p, apiModels.length)}
      action={<ProviderButtons p={p} act={act} apiKey={apiKey} />}
    >
      <div className="space-y-3">
        {act.error && <InlineError message={act.error.message} onRetry={act.error.retry} />}
        {p.id !== "local" && (
          <ProviderFields
            p={p}
            apiKey={apiKey}
            baseUrl={baseUrl}
            apiModels={apiModels}
            loadingModels={act.loadingModels && p.id !== "openai"}
            onApiKeyChange={setApiKey}
            onBaseUrlChange={setBaseUrl}
            onSaveField={(field, val) => void act.putProvider({ [field]: val })}
          />
        )}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <div className="flex flex-wrap gap-2">
            {p.id !== "local" && !p.is_active_llm && <Button size="sm" onClick={() => void act.putProvider({ active_llm: true })}>Usar para IA</Button>}
            {!p.is_active_embed && <Button size="sm" onClick={() => void act.putProvider({ active_embed: true })}>Usar para busca por sentido</Button>}
          </div>
          {act.statusMsg && <span role="status" className="text-xs leading-4 text-[var(--text-muted)]">{act.statusMsg}</span>}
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
