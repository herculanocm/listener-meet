import { useCallback, useEffect, useState } from "react";
import { Check, Copy, Eye, EyeOff, Link2, Plug, RefreshCw, ShieldAlert, Unlink } from "lucide-react";
import { api } from "../../api/client";
import type { IntegrationsStatusResponse, M365TestResponse } from "../../api/types";
import { Badge, Button, Card, InlineError, Switch } from "../../components/Primitives";

const INPUT_CLS =
  "mt-1 h-8 w-full min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 font-mono text-xs leading-4 text-[var(--text)]";

function isTrue(val: string | undefined): boolean {
  return val === "True" || val === "true" || val === "1";
}

function M365Badge({ status }: { status: IntegrationsStatusResponse | null }) {
  if (!status) return <Badge tone="neutral">Verificando…</Badge>;
  if (status.m365_connected) return <Badge tone="success">Conectado</Badge>;
  if (status.admin_consent_blocked) return <Badge tone="warning">Bloqueado por TI</Badge>;
  return <Badge tone="neutral">Desconectado</Badge>;
}

function M365Capabilities({ result }: { result: M365TestResponse | null }) {
  if (!result?.capabilities) return null;
  const items: Array<[keyof NonNullable<M365TestResponse["capabilities"]>, string]> = [
    ["me", "Perfil (/me)"],
    ["calendar", "Agenda"],
    ["people", "Contatos relevantes"],
    ["org_users", "Diretório corporativo"],
  ];
  return (
    <div className="flex flex-wrap items-center gap-1.5 pt-1" data-testid="integrations-m365-caps">
      {items.map(([k, label]) => (
        <Badge key={k} tone={result.capabilities?.[k] ? "success" : "neutral"}>
          {label}: {result.capabilities?.[k] ? "OK" : "bloqueado"}
        </Badge>
      ))}
    </div>
  );
}

function M365CredentialsFields({
  draft,
  onDraftChange,
}: {
  draft: Record<string, string>;
  onDraftChange: (k: string, v: string) => void;
}) {
  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs leading-4 text-[var(--text-secondary)]">Ativar integração de agenda e contatos</span>
        <Switch checked={isTrue(draft["m365.enabled"])} onChange={(v) => onDraftChange("m365.enabled", v ? "True" : "False")} label="Ativar integração M365" />
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="block">
          <span className="text-xs leading-4 text-[var(--text-secondary)]">Application (client) ID</span>
          <input value={draft["m365.client_id"] ?? ""} onChange={(e) => onDraftChange("m365.client_id", e.target.value)}
            placeholder="00000000-0000-0000-0000-000000000000" className={INPUT_CLS} />
        </label>
        <label className="block">
          <span className="text-xs leading-4 text-[var(--text-secondary)]">Tenant ID (ou organizations)</span>
          <input value={draft["m365.tenant_id"] ?? "organizations"} onChange={(e) => onDraftChange("m365.tenant_id", e.target.value)}
            placeholder="organizations" className={INPUT_CLS} />
        </label>
      </div>
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs leading-4 text-[var(--text-secondary)]">Incluir diretório completo da organização (User.ReadBasic.All)</span>
        <Switch checked={isTrue(draft["m365.include_org_users"])} onChange={(v) => onDraftChange("m365.include_org_users", v ? "True" : "False")} label="Diretório corporativo" />
      </div>
    </>
  );
}

function M365Notices({ status, testResult }: { status: IntegrationsStatusResponse | null; testResult: M365TestResponse | null }) {
  const blocked = Boolean(status?.admin_consent_blocked || testResult?.admin_consent_required);
  return (
    <>
      {status && !status.dpapi_available && (
        <p className="m-0 text-xs leading-4 text-[var(--warning)]">
          DPAPI do Windows indisponível neste ambiente: o token de atualização não será persistido em disco.
        </p>
      )}
      {blocked && (
        <div className="flex items-start gap-2 rounded-[6px] border border-[var(--border)] bg-[var(--warning-bg)] p-2.5 text-xs leading-4 text-[var(--warning)]">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
          <span>A política da organização exigiu aprovação de TI. Use link .ics ou JSON do Power Automate abaixo.</span>
        </div>
      )}
      <M365Capabilities result={testResult} />
    </>
  );
}

function M365ActionsRow({
  connected, busy, hasClientId, onConnect, onTest, onDisconnect,
}: {
  connected: boolean; busy: boolean; hasClientId: boolean; onConnect: () => void; onTest: () => void; onDisconnect: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2 pt-1">
      <Button variant="primary" size="sm" disabled={busy || !hasClientId} onClick={onConnect} data-testid="integrations-m365-connect">
        <Plug className="h-3.5 w-3.5" /> {connected ? "Reconectar conta Microsoft" : "Conectar conta Microsoft"}
      </Button>
      {connected && (
        <>
          <Button variant="secondary" size="sm" disabled={busy} onClick={onTest} data-testid="integrations-m365-test">
            <RefreshCw className="h-3.5 w-3.5" /> Testar conexão
          </Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={onDisconnect} data-testid="integrations-m365-disconnect">
            <Unlink className="h-3.5 w-3.5" /> Desconectar
          </Button>
        </>
      )}
    </div>
  );
}

function M365Card(props: {
  draft: Record<string, string>; status: IntegrationsStatusResponse | null; busy: boolean;
  testResult: M365TestResponse | null; onDraftChange: (k: string, v: string) => void;
  onConnect: () => void; onTest: () => void; onDisconnect: () => void;
}) {
  const hasClientId = Boolean((props.draft["m365.client_id"] ?? "").trim());
  const connected = Boolean(props.status?.m365_connected);
  return (
    <Card
      title="Microsoft 365 (Teams e Outlook)"
      subtitle="Opcional e somente leitura: lê agenda do dia e nomes/cargos sem enviar mensagens nem entrar em reuniões (CP4)."
      action={<M365Badge status={props.status} />}
    >
      <div className="space-y-3" data-testid="integrations-card-m365">
        <M365CredentialsFields draft={props.draft} onDraftChange={props.onDraftChange} />
        <M365Notices status={props.status} testResult={props.testResult} />
        <M365ActionsRow connected={connected} busy={props.busy} hasClientId={hasClientId}
          onConnect={props.onConnect} onTest={props.onTest} onDisconnect={props.onDisconnect} />
      </div>
    </Card>
  );
}

function IcsCard({ icsUrl, configured, onChangeUrl }: { icsUrl: string; configured: boolean; onChangeUrl: (v: string) => void }) {
  const [reveal, setReveal] = useState(false);
  return (
    <Card
      title="Agenda via link .ics (Outlook / Teams Web)"
      subtitle="Alternativa local e sem cadastro no Entra ID: cole o link privado .ics (ou arquivo .ics local)."
      action={<Badge tone={configured ? "success" : "neutral"}>{configured ? "Configurado" : "Sem link"}</Badge>}
    >
      <div className="space-y-2" data-testid="integrations-card-ics">
        <div className="flex items-end gap-2">
          <label className="min-w-0 flex-1">
            <span className="text-xs leading-4 text-[var(--text-secondary)]">URL secreta .ics (HTTPS) ou arquivo .ics</span>
            <input type={reveal ? "text" : "password"} value={icsUrl} onChange={(e) => onChangeUrl(e.target.value)}
              placeholder="https://outlook.office365.com/owa/calendar/.../reachcalendar.ics" className={INPUT_CLS} />
          </label>
          <Button size="sm" variant="secondary" onClick={() => setReveal((v) => !v)} title={reveal ? "Ocultar URL" : "Mostrar URL"}>
            {reveal ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />} {reveal ? "Ocultar" : "Mostrar"}
          </Button>
        </div>
        <p className="m-0 flex items-center gap-1.5 text-xs leading-4 text-[var(--text-muted)]">
          <Link2 className="h-3.5 w-3.5 shrink-0" /> Clique em Salvar alterações no topo após alterar a URL.
        </p>
      </div>
    </Card>
  );
}

function LocalImportCard({
  localPath, syncMode, template, onChangePath, onChangeMode, onCopyTemplate, copied,
}: {
  localPath: string; syncMode: string; template: string;
  onChangePath: (v: string) => void; onChangeMode: (v: string) => void; onCopyTemplate: () => void; copied: boolean;
}) {
  return (
    <Card title="Importação local e Power Automate" subtitle="Funciona 100% offline com CSV, vCard (.vcf) ou JSON exportado pelo Power Automate.">
      <div className="space-y-3" data-testid="integrations-card-local">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="text-xs leading-4 text-[var(--text-secondary)]">Caminho do JSON local do Power Automate</span>
            <input value={localPath} onChange={(e) => onChangePath(e.target.value)}
              placeholder="C:\Users\...\OneDrive\agenda-teams.json" className={INPUT_CLS} />
          </label>
          <label className="block">
            <span className="text-xs leading-4 text-[var(--text-secondary)]">Modo padrão de importação de contatos</span>
            <select value={syncMode || "existing_and_meetings"} onChange={(e) => onChangeMode(e.target.value)}
              className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs leading-4 text-[var(--text)]">
              <option value="existing_and_meetings">Apenas cadastrados e participantes de reuniões</option>
              <option value="all">Importar toda a lista recebida</option>
            </select>
          </label>
        </div>
        {template && (
          <details className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)] px-3 py-2 text-xs text-[var(--text-secondary)]">
            <summary className="cursor-pointer font-medium">Modelo JSON do Power Automate</summary>
            <div className="mt-2 space-y-2">
              <pre className="m-0 overflow-x-auto rounded-[4px] bg-[var(--bg-surface)] p-2 font-mono text-[11px] leading-4 text-[var(--text)]">{template}</pre>
              <Button size="sm" variant="secondary" onClick={onCopyTemplate}>
                {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />} {copied ? "Copiado" : "Copiar modelo JSON"}
              </Button>
            </div>
          </details>
        )}
      </div>
    </Card>
  );
}

function useIntegrationsSection(draft: Record<string, string>, onReload: () => Promise<void>, onFlash: (msg: string) => void) {
  const [status, setStatus] = useState<IntegrationsStatusResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [testResult, setTestResult] = useState<M365TestResponse | null>(null);

  const loadStatus = useCallback(async () => {
    try { setStatus(await api.get<IntegrationsStatusResponse>("/api/integrations/status")); }
    catch (e) { setError(e instanceof Error ? e.message : "Erro ao consultar integrações."); }
  }, []);
  useEffect(() => { void loadStatus(); }, [loadStatus]);

  const handleConnect = async () => {
    setBusy(true); setError(""); setTestResult(null);
    try {
      const clientId = (draft["m365.client_id"] ?? "").trim();
      const tenantId = (draft["m365.tenant_id"] ?? "organizations").trim() || "organizations";
      await api.put("/api/settings", {
        "m365.client_id": clientId, "m365.tenant_id": tenantId,
        "m365.enabled": draft["m365.enabled"] ?? "False",
        "m365.include_org_users": draft["m365.include_org_users"] ?? "False",
      });
      setStatus(await api.post<IntegrationsStatusResponse>("/api/integrations/m365/connect", { client_id: clientId, tenant_id: tenantId }));
      await onReload();
      onFlash("Conta Microsoft conectada.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Falha na autenticação Microsoft 365.");
      await loadStatus();
    } finally { setBusy(false); }
  };

  const handleTest = async () => {
    setBusy(true); setError("");
    try { setTestResult(await api.post<M365TestResponse>("/api/integrations/m365/test", {})); await loadStatus(); }
    catch (e) { setError(e instanceof Error ? e.message : "Falha ao testar conexão Microsoft 365."); }
    finally { setBusy(false); }
  };

  const handleDisconnect = async () => {
    setBusy(true); setError(""); setTestResult(null);
    try { setStatus(await api.post<IntegrationsStatusResponse>("/api/integrations/m365/disconnect", {})); await onReload(); onFlash("Conta Microsoft desconectada."); }
    catch (e) { setError(e instanceof Error ? e.message : "Erro ao desconectar."); }
    finally { setBusy(false); }
  };

  return { status, busy, error, testResult, loadStatus, handleConnect, handleTest, handleDisconnect };
}

// Painel Configurações -> Integrações (F6.18, U-234)
export function IntegrationsSection({
  draft, onDraftChange, onReload, onFlash,
}: {
  draft: Record<string, string>; onDraftChange: (k: string, v: string) => void;
  onReload: () => Promise<void>; onFlash: (msg: string) => void;
}) {
  const st = useIntegrationsSection(draft, onReload, onFlash);
  const [copied, setCopied] = useState(false);

  const copyTemplate = () => {
    if (!st.status?.power_automate_template) return;
    void navigator.clipboard?.writeText(st.status.power_automate_template);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="space-y-4" data-testid="settings-integrations-section">
      {st.error && <InlineError message={st.error} onRetry={() => void st.loadStatus()} />}
      <M365Card draft={draft} status={st.status} busy={st.busy} testResult={st.testResult} onDraftChange={onDraftChange}
        onConnect={() => void st.handleConnect()} onTest={() => void st.handleTest()} onDisconnect={() => void st.handleDisconnect()} />
      <IcsCard icsUrl={draft["m365.ics_url"] ?? ""} configured={Boolean(st.status?.ics_configured)}
        onChangeUrl={(v) => onDraftChange("m365.ics_url", v)} />
      <LocalImportCard localPath={draft["m365.local_json_path"] ?? ""} syncMode={draft["m365.sync_mode"] ?? "existing_and_meetings"}
        template={st.status?.power_automate_template ?? ""} onChangePath={(v) => onDraftChange("m365.local_json_path", v)}
        onChangeMode={(v) => onDraftChange("m365.sync_mode", v)} onCopyTemplate={copyTemplate} copied={copied} />
    </div>
  );
}
