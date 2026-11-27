import { useState } from "react";
import { ArrowRight, CheckCircle2, Disc3, KeyRound, Moon, Sun, User } from "lucide-react";
import { api } from "../api/client";
import type { ThemeMode } from "../api/types";
import { Button } from "../components/Primitives";
import { applyTheme } from "../lib/format";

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
    if (!name.trim()) {
      setError("Informe seu nome para identificar suas falas no microfone.");
      setStep(0);
      return;
    }
    setSaving(true);
    setError("");
    try {
      await api.post("/api/onboarding", {
        name: name.trim(),
        role: role.trim(),
        company: company.trim(),
        email: email.trim(),
        provider,
        api_key: apiKey.trim(),
        hf_token: hfToken.trim(),
        theme,
      });
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Erro ao salvar configuração inicial");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-[var(--bg-app)] p-6">
      <div className="w-full max-w-xl rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-8 shadow-[var(--shadow-md)]">
        <div className="mb-6 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--accent)] text-[var(--on-accent)]">
              <Disc3 className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-semibold text-[var(--text)]">Bem-vindo ao listener-meet</h1>
              <p className="text-xs text-[var(--text-muted)]">Passo {step + 1} de 3 · Tudo fica no seu computador</p>
            </div>
          </div>
          <div className="flex gap-1.5">
            {[0, 1, 2].map((i) => (
              <span key={i} className={`h-1.5 w-8 rounded-full ${i <= step ? "bg-[var(--accent)]" : "bg-[var(--bg-subtle)]"}`} />
            ))}
          </div>
        </div>

        {error && (
          <div className="mb-4 rounded-lg bg-[var(--danger-bg)] px-3.5 py-2.5 text-xs font-medium text-[var(--danger)]">
            {error}
          </div>
        )}

        {step === 0 && (
          <div className="space-y-4">
            <div className="flex items-center gap-2 text-sm font-medium text-[var(--text)]">
              <User className="h-4 w-4 text-[var(--accent)]" /> Seus dados
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              O canal do microfone é sempre você. Nome e cargo aparecem nas legendas, transcrições e atas.
            </p>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block sm:col-span-2">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Nome *</span>
                <input
                  autoFocus
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Seu nome completo"
                  className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Cargo</span>
                <input
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                  placeholder="Ex.: Gerente de Produto"
                  className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Empresa</span>
                <input
                  value={company}
                  onChange={(e) => setCompany(e.target.value)}
                  placeholder="Opcional"
                  className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
                />
              </label>
              <label className="block sm:col-span-2">
                <span className="text-xs font-medium text-[var(--text-secondary)]">E-mail (fica apenas local)</span>
                <input
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="Opcional"
                  className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
                />
              </label>
            </div>
          </div>
        )}

        {step === 1 && (
          <div className="space-y-4">
            <div className="flex items-center gap-2 text-sm font-medium text-[var(--text)]">
              <KeyRound className="h-4 w-4 text-[var(--accent)]" /> Chaves de acesso (opcionais agora)
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              Suas chaves ficam salvas no SQLite local do app. Você pode configurar ou trocar de provedor a qualquer momento.
            </p>
            <div className="grid grid-cols-3 gap-2">
              {[
                { id: "gemini", label: "Gemini" },
                { id: "openai", label: "OpenAI (GPT)" },
                { id: "anthropic", label: "Claude" },
              ].map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => setProvider(p.id)}
                  className={`rounded-lg border px-3 py-2 text-xs font-medium cursor-pointer ${
                    provider === p.id
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "border-[var(--border-strong)] text-[var(--text-secondary)]"
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <label className="block">
              <span className="text-xs font-medium text-[var(--text-secondary)]">Chave de API ({provider})</span>
              <input
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="Cole a chave ou deixe em branco para configurar depois"
                className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 font-mono text-xs"
              />
            </label>
            <label className="block">
              <span className="text-xs font-medium text-[var(--text-secondary)]">Token Hugging Face (para separar vozes com pyannote)</span>
              <input
                value={hfToken}
                onChange={(e) => setHfToken(e.target.value)}
                placeholder="hf_..."
                className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 font-mono text-xs"
              />
            </label>
          </div>
        )}

        {step === 2 && (
          <div className="space-y-4">
            <div className="flex items-center gap-2 text-sm font-medium text-[var(--text)]">
              <Sun className="h-4 w-4 text-[var(--accent)]" /> Aparência
            </div>
            <p className="text-xs text-[var(--text-muted)]">Escolha o tema do workspace. Você pode alternar a qualquer hora pela barra lateral.</p>
            <div className="grid grid-cols-3 gap-3">
              {([
                { id: "system", label: "Seguir o sistema", icon: <Disc3 className="h-4 w-4" /> },
                { id: "light", label: "Claro", icon: <Sun className="h-4 w-4" /> },
                { id: "dark", label: "Escuro", icon: <Moon className="h-4 w-4" /> },
              ] as const).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => {
                    setTheme(opt.id);
                    applyTheme(opt.id);
                  }}
                  className={`flex flex-col items-center gap-2 rounded-xl border p-4 text-xs font-medium cursor-pointer ${
                    theme === opt.id
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "border-[var(--border-strong)] text-[var(--text-secondary)]"
                  }`}
                >
                  {opt.icon}
                  {opt.label}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="mt-8 flex items-center justify-between border-t border-[var(--border)] pt-4">
          <Button variant="ghost" disabled={step === 0} onClick={() => setStep((s) => s - 1)}>
            Voltar
          </Button>
          {step < 2 ? (
            <Button variant="primary" onClick={() => setStep((s) => s + 1)}>
              Próximo <ArrowRight className="h-4 w-4" />
            </Button>
          ) : (
            <Button variant="primary" disabled={saving} onClick={finish}>
              <CheckCircle2 className="h-4 w-4" /> {saving ? "Salvando…" : "Concluir e abrir"}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
