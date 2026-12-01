import { useState } from "react";
import { ArrowRight, CheckCircle2, Disc3, KeyRound, Moon, Sun, User } from "lucide-react";
import { api, NO_TIMEOUT } from "../api/client";
import type { ThemeMode } from "../api/types";
import { Button, InlineError } from "../components/Primitives";
import { applyTheme } from "../lib/format";

const PROVIDER_OPTIONS = [
  { id: "gemini", label: "Gemini" },
  { id: "openai", label: "OpenAI (GPT)" },
  { id: "anthropic", label: "Claude" },
] as const;

const PROVIDER_NAMES: Record<string, string> = { gemini: "Gemini", openai: "OpenAI", anthropic: "Claude" };

function OnboardingHeader({ step }: { step: number }) {
  return (
    <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-[8px] bg-[var(--accent)] text-[var(--on-accent)]">
          <Disc3 className="h-5 w-5" />
        </div>
        <div>
          <h1 className="text-base leading-[22px] font-semibold text-[var(--text)]">Bem-vindo ao listener-meet</h1>
          <p className="text-xs leading-4 text-[var(--text-muted)]">Passo {step + 1} de 3 · Tudo fica no seu computador</p>
        </div>
      </div>
      <div className="flex gap-1.5">
        {[0, 1, 2].map((i) => (
          <span key={i} className={`h-1.5 w-8 rounded-full ${i <= step ? "bg-[var(--accent)]" : "bg-[var(--bg-subtle)]"}`} />
        ))}
      </div>
    </div>
  );
}

function ProfileField({ label, value, placeholder, span2, autoFocus, onChange }: {
  label: string;
  value: string;
  placeholder: string;
  span2?: boolean;
  autoFocus?: boolean;
  onChange: (v: string) => void;
}) {
  return (
    <label className={`block ${span2 ? "sm:col-span-2" : ""}`}>
      <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">{label}</span>
      <input
        autoFocus={autoFocus}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="mt-1 h-9 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 text-sm leading-5"
      />
    </label>
  );
}

function StepProfile(p: {
  name: string; role: string; company: string; email: string;
  onName: (v: string) => void; onRole: (v: string) => void; onCompany: (v: string) => void; onEmail: (v: string) => void;
}) {
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-sm leading-5 font-medium text-[var(--text)]">
        <User className="h-4 w-4 text-[var(--accent)]" /> Seus dados
      </div>
      <p className="text-xs leading-4 text-[var(--text-muted)]">
        O canal do microfone é sempre você. Nome e cargo aparecem nas legendas, transcrições e atas.
      </p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <ProfileField label="Nome *" value={p.name} placeholder="Seu nome completo" span2 autoFocus onChange={p.onName} />
        <ProfileField label="Cargo" value={p.role} placeholder="Ex.: Gerente de Produto" onChange={p.onRole} />
        <ProfileField label="Empresa" value={p.company} placeholder="Opcional" onChange={p.onCompany} />
        <ProfileField label="E-mail (fica apenas local)" value={p.email} placeholder="Opcional" span2 onChange={p.onEmail} />
      </div>
    </div>
  );
}

function StepKeys(p: {
  provider: string; apiKey: string; hfToken: string;
  onProvider: (v: string) => void; onApiKey: (v: string) => void; onHfToken: (v: string) => void;
}) {
  const [showAdvanced, setShowAdvanced] = useState(false);
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-sm leading-5 font-medium text-[var(--text)]">
        <KeyRound className="h-4 w-4 text-[var(--accent)]" /> Chaves de acesso (opcionais agora)
      </div>
      <p className="text-xs leading-4 text-[var(--text-muted)]">
        Suas chaves ficam salvas localmente no banco do aplicativo. Você pode configurar ou trocar de provedor a qualquer momento.
      </p>
      <div className="grid grid-cols-3 gap-2">
        {PROVIDER_OPTIONS.map((opt) => (
          <button
            key={opt.id}
            type="button"
            onClick={() => p.onProvider(opt.id)}
            className={`rounded-[4px] border px-3 py-2 text-xs leading-4 font-medium cursor-pointer ${
              p.provider === opt.id
                ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                : "border-[var(--stroke-control)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            {opt.label}
          </button>
        ))}
      </div>
      <label className="block">
        <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Chave de API ({PROVIDER_NAMES[p.provider] ?? p.provider})</span>
        <input value={p.apiKey} onChange={(e) => p.onApiKey(e.target.value)} placeholder="Cole a chave ou deixe em branco para configurar depois" className="mt-1 h-9 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 font-mono text-xs leading-4" />
      </label>
      <label className="block">
        <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Token Hugging Face (para separar vozes dos participantes)</span>
        <input value={p.hfToken} onChange={(e) => p.onHfToken(e.target.value)} placeholder="hf_..." className="mt-1 h-9 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 font-mono text-xs leading-4" />
      </label>
      <div className="text-xs leading-4 text-[var(--text-muted)]">
        <button type="button" onClick={() => setShowAdvanced((v) => !v)} className="cursor-pointer hover:text-[var(--text)]">
          {showAdvanced ? "Ocultar Avançado" : "Avançado"}
        </button>
        {showAdvanced && <p className="mt-1 mb-0">Motor de identificação de falantes e perfis de voz: pyannote.</p>}
      </div>
    </div>
  );
}

function StepTheme({ theme, onTheme }: { theme: ThemeMode; onTheme: (t: ThemeMode) => void }) {
  const options = [
    { id: "system", label: "Seguir o sistema", icon: <Disc3 className="h-4 w-4" /> },
    { id: "light", label: "Claro", icon: <Sun className="h-4 w-4" /> },
    { id: "dark", label: "Escuro", icon: <Moon className="h-4 w-4" /> },
  ] as const;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-sm leading-5 font-medium text-[var(--text)]">
        <Sun className="h-4 w-4 text-[var(--accent)]" /> Aparência
      </div>
      <p className="text-xs leading-4 text-[var(--text-muted)]">Escolha o tema do workspace. Você pode alternar a qualquer hora pela barra lateral.</p>
      <div className="grid grid-cols-3 gap-3">
        {options.map((opt) => (
          <button
            key={opt.id}
            type="button"
            onClick={() => { onTheme(opt.id); applyTheme(opt.id); }}
            className={`flex flex-col items-center gap-2 rounded-[8px] border p-4 text-xs leading-4 font-medium cursor-pointer ${
              theme === opt.id ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]" : "border-[var(--stroke-control)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            {opt.icon}
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  );
}

function OnboardingFooter({ step, saving, onBack, onNext, onFinish }: {
  step: number; saving: boolean; onBack: () => void; onNext: () => void; onFinish: () => void;
}) {
  return (
    <div className="mt-8 flex items-center justify-between border-t border-[var(--border)] pt-4">
      <Button variant="ghost" disabled={step === 0} onClick={onBack}>Voltar</Button>
      {step < 2 ? (
        <Button variant="primary" onClick={onNext}>Próximo <ArrowRight className="h-4 w-4" /></Button>
      ) : (
        <Button variant="primary" disabled={saving} onClick={onFinish}><CheckCircle2 className="h-4 w-4" /> {saving ? "Salvando…" : "Concluir e abrir"}</Button>
      )}
    </div>
  );
}

// Assistente inicial com InlineError e linguagem sem jargão (F6.3, 1K.1, U-213, U-214)
export function OnboardingPage({ onDone }: { onDone: () => void }) {
  const [step, setStep] = useState(0);
  const [name, setName] = useState("");
  const [role, setRole] = useState("");
  const [company, setCompany] = useState("");
  const [email, setEmail] = useState("");
  const [provider, setProvider] = useState("gemini");
  const [apiKey, setApiKey] = useState("");
  const [hfToken, setHfToken] = useState("");
  const [theme, setTheme] = useState<ThemeMode>("system");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const finish = async () => {
    if (!name.trim()) { setError("Informe seu nome para identificar suas falas no microfone."); setStep(0); return; }
    setSaving(true);
    setError("");
    try {
      await api.post("/api/onboarding", { name: name.trim(), role: role.trim(), company: company.trim(), email: email.trim(), provider, api_key: apiKey.trim(), hf_token: hfToken.trim(), theme }, NO_TIMEOUT);
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Erro ao salvar configuração inicial");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-[var(--bg-app)] p-6">
      <div className="w-full max-w-xl rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-8 shadow-[var(--shadow-md)]">
        <OnboardingHeader step={step} />
        {error && <InlineError message={error} onRetry={step === 2 ? () => void finish() : undefined} className="mb-4" />}
        {step === 0 && <StepProfile name={name} role={role} company={company} email={email} onName={setName} onRole={setRole} onCompany={setCompany} onEmail={setEmail} />}
        {step === 1 && <StepKeys provider={provider} apiKey={apiKey} hfToken={hfToken} onProvider={setProvider} onApiKey={setApiKey} onHfToken={setHfToken} />}
        {step === 2 && <StepTheme theme={theme} onTheme={setTheme} />}
        <OnboardingFooter step={step} saving={saving} onBack={() => setStep((s) => s - 1)} onNext={() => setStep((s) => s + 1)} onFinish={() => void finish()} />
      </div>
    </div>
  );
}
