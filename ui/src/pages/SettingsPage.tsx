import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Cpu,
  Database,
  FileText,
  HardDrive,
  Heart,
  KeyRound,
  Keyboard,
  Mic,
  Palette,
  RotateCcw,
  Save,
  Search,
  Sparkles,
} from "lucide-react";
import { api } from "../api/client";
import type { AboutInfo, HfTestResult, LearningState, SettingsBundle, ThemeMode } from "../api/types";
import { HotkeyInput } from "../components/HotkeyInput";
import { CorrectedTermsCard, LearningMemoCard } from "../components/LearningPromptsPanel";
import { ModelsCard } from "../components/ModelsCard";
import { Badge, Button, Card, Switch } from "../components/Primitives";
import { applyTheme, formatBytes } from "../lib/format";

const CATEGORIES = [
  { id: "keys", label: "Chaves & Provedores", icon: KeyRound },
  { id: "appearance", label: "Aparência & Idioma", icon: Palette },
  { id: "capture", label: "Captura & Tela", icon: Mic },
  { id: "hotkeys", label: "Atalhos globais", icon: Keyboard },
  { id: "processing", label: "Processamento", icon: Cpu },
  { id: "llm", label: "Inteligência (IA)", icon: Sparkles },
  { id: "prompts", label: "Prompts", icon: FileText },
  { id: "live", label: "Ao vivo & Sugestões", icon: Sparkles },
  { id: "search", label: "Busca & Banco", icon: Database },
  { id: "about", label: "Sobre & Apoiar", icon: Heart },
];

export function SettingsPage({
  onThemeChange,
}: {
  onThemeChange: (t: ThemeMode) => void;
}) {
  const [bundle, setBundle] = useState<SettingsBundle | null>(null);
  const [about, setAbout] = useState<AboutInfo | null>(null);
  const [cat, setCat] = useState("keys");
  const [search, setSearch] = useState("");
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [hfToken, setHfToken] = useState("");
  const [hfTest, setHfTest] = useState<HfTestResult | null>(null);
  const [hfTesting, setHfTesting] = useState(false);
  const [testStatus, setTestStatus] = useState<Record<string, string>>({});
  const [selectedPrompt, setSelectedPrompt] = useState("");
  const [promptDraft, setPromptDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [backupMsg, setBackupMsg] = useState("");
  const [notice, setNotice] = useState("");

  const load = async () => {
    const [b, ab] = await Promise.all([api.get<SettingsBundle>("/api/settings"), api.get<AboutInfo>("/api/about")]);
    setBundle(b);
    setAbout(ab);
    const map: Record<string, string> = {};
    for (const s of b.settings) map[s.key] = s.value;
    setDraft(map);
    setHfToken(b.hf_token || "");
    if (!selectedPrompt && b.prompts.length > 0) {
      setSelectedPrompt(b.prompts[0].task);
      setPromptDraft(b.prompts[0].text);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const flash = (msg: string) => {
    setNotice(msg);
    window.setTimeout(() => setNotice(""), 3200);
  };

  const syncLearning = (next: LearningState) => {
    setBundle((prev) => (prev ? { ...prev, learning: next } : prev));
    setDraft((prev) => ({
      ...prev,
      "pipeline.glossary": next.glossary,
      "minutes.learn": next.minutes.learn ? "True" : "False",
      "suggest.learn": next.suggest.learn ? "True" : "False",
    }));
  };

  const saveAll = async () => {
    setSaving(true);
    try {
      const updated = await api.patch<SettingsBundle>("/api/settings", { settings: draft, hf_token: hfToken });
      setBundle(updated);
      const t = (draft["ui.theme"] || "system") as ThemeMode;
      applyTheme(t);
      onThemeChange(t);
      flash("Configurações salvas");
    } catch (e) {
      flash(e instanceof Error ? e.message : "Erro ao salvar");
    } finally {
      setSaving(false);
    }
  };

  const filteredSettings = useMemo(() => {
    if (!bundle) return [];
    const q = search.trim().toLowerCase();
    if (q) {
      return bundle.settings.filter((s) => `${s.label} ${s.key}`.toLowerCase().includes(q));
    }
    return bundle.settings.filter((s) => s.category === cat || (cat === "search" && s.category === "data"));
  }, [bundle, cat, search]);

  if (!bundle) return <div className="p-8 text-sm text-[var(--text-muted)]">Carregando configurações…</div>;

  const activePrompt = bundle.prompts.find((p) => p.task === selectedPrompt);

  return (
    <div className="grid h-full grid-cols-1 overflow-hidden md:grid-cols-12">
      {/* Navegação lateral de categorias */}
      <aside className="flex flex-col border-r border-[var(--border)] bg-[var(--bg-surface)]/60 p-3 md:col-span-4 lg:col-span-3">
        <div className="relative mb-3">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Buscar configuração…"
            className="h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] pl-8 pr-2.5 text-xs"
          />
        </div>
        <nav className="flex-1 space-y-0.5 overflow-y-auto">
          {CATEGORIES.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              onClick={() => {
                setSearch("");
                setCat(id);
              }}
              className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-medium cursor-pointer ${
                !search && cat === id
                  ? "bg-[var(--bg-selected)] text-[var(--accent)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
              }`}
            >
              <Icon className="h-4 w-4 shrink-0" />
              {label}
            </button>
          ))}
        </nav>
      </aside>

      {/* Conteúdo */}
      <section className="flex min-h-0 flex-col md:col-span-8 lg:col-span-9">
        <header className="flex items-center justify-between border-b border-[var(--border)] bg-[var(--bg-surface)] px-6 py-3">
          <div>
            <h1 className="text-base font-semibold text-[var(--text)]">
              {search ? `Resultados para “${search}”` : CATEGORIES.find((c) => c.id === cat)?.label}
            </h1>
            <p className="text-xs text-[var(--text-muted)]">Todas as configurações editáveis em tempo real (CP8)</p>
          </div>
          <div className="flex items-center gap-2">
            {notice && <Badge tone="info">{notice}</Badge>}
            <Button
              size="sm"
              variant="ghost"
              onClick={async () => {
                if (!window.confirm("Restaurar valores padrão das configurações desta seção?")) return;
                const keys = filteredSettings.map((s) => s.key);
                const updated = await api.post<SettingsBundle>("/api/settings/reset", { keys });
                setBundle(updated);
                const map: Record<string, string> = {};
                for (const s of updated.settings) map[s.key] = s.value;
                setDraft(map);
                flash("Padrões restaurados");
              }}
            >
              <RotateCcw className="h-3.5 w-3.5" /> Restaurar padrão
            </Button>
            <Button size="sm" variant="primary" disabled={saving} onClick={saveAll}>
              <Save className="h-3.5 w-3.5" /> {saving ? "Salvando…" : "Salvar"}
            </Button>
          </div>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-4">
          {/* Chaves & Provedores */}
          {!search && cat === "keys" && (
            <div className="space-y-4">
              <Card
                title="Hugging Face (pyannote)"
                subtitle="Usado para baixar o motor de diarização e perfis de voz (CP5)"
                action={
                  <div className="flex items-center gap-2">
                    {hfTest && <Badge tone={hfTest.tone}>{hfTest.badge}</Badge>}
                    <Button
                      size="sm"
                      disabled={hfTesting}
                      onClick={async () => {
                        setHfTesting(true);
                        try {
                          const res = await api.post<HfTestResult>("/api/providers/huggingface/test", { token: hfToken });
                          setHfTest(res);
                        } finally {
                          setHfTesting(false);
                        }
                      }}
                    >
                      {hfTesting ? "Testando…" : "Testar token"}
                    </Button>
                  </div>
                }
              >
                <div className="space-y-2">
                  <input
                    value={hfToken}
                    onChange={(e) => {
                      setHfToken(e.target.value);
                      setHfTest(null);
                    }}
                    placeholder="hf_..."
                    className="h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 font-mono text-xs"
                  />
                  {hfTest?.message && <p className="m-0 text-xs text-[var(--text-muted)]">{hfTest.message}</p>}
                </div>
              </Card>

              {bundle.providers.map((p) => (
                <Card
                  key={p.id}
                  title={p.id === "local" ? "Embeddings locais (e5-small)" : p.id.toUpperCase()}
                  subtitle={p.latency_ms ? `Última latência: ${p.latency_ms} ms` : "Chave guardada localmente no SQLite (CP10)"}
                  action={
                    <div className="flex items-center gap-1.5">
                      {p.is_active_llm && <Badge tone="accent">IA ativa</Badge>}
                      {p.is_active_embed && <Badge tone="success">Busca ativa</Badge>}
                      {p.id !== "local" && (
                        <Button
                          size="sm"
                          onClick={async () => {
                            setTestStatus((s) => ({ ...s, [p.id]: "Testando…" }));
                            const res = await api.post<{ ok: boolean; latency_ms?: number; message: string }>(`/api/providers/${p.id}/test`);
                            setTestStatus((s) => ({
                              ...s,
                              [p.id]: res.ok ? `Conectado (${res.latency_ms} ms)` : res.message,
                            }));
                          }}
                        >
                          Testar conexão
                        </Button>
                      )}
                    </div>
                  }
                >
                  <div className="space-y-3">
                    {p.id !== "local" && (
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                        <label className="sm:col-span-3">
                          <span className="text-xs text-[var(--text-secondary)]">Chave de API</span>
                          <input
                            defaultValue={p.api_key}
                            onBlur={(e) => api.put(`/api/providers/${p.id}`, { api_key: e.target.value }).then(load)}
                            className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 font-mono text-xs"
                          />
                        </label>
                        <label>
                          <span className="text-xs text-[var(--text-secondary)]">Modelo rápido</span>
                          <input
                            defaultValue={p.fast_model}
                            onBlur={(e) => api.put(`/api/providers/${p.id}`, { fast_model: e.target.value }).then(load)}
                            className="mt-1 h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
                          />
                        </label>
                        <label>
                          <span className="text-xs text-[var(--text-secondary)]">Modelo forte</span>
                          <input
                            defaultValue={p.strong_model}
                            onBlur={(e) => api.put(`/api/providers/${p.id}`, { strong_model: e.target.value }).then(load)}
                            className="mt-1 h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
                          />
                        </label>
                        <label>
                          <span className="text-xs text-[var(--text-secondary)]">URL base (opcional)</span>
                          <input
                            defaultValue={p.base_url}
                            onBlur={(e) => api.put(`/api/providers/${p.id}`, { base_url: e.target.value }).then(load)}
                            className="mt-1 h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
                          />
                        </label>
                      </div>
                    )}
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <div className="flex gap-2">
                        {p.id !== "local" && !p.is_active_llm && (
                          <Button size="sm" onClick={() => api.put(`/api/providers/${p.id}`, { active_llm: true }).then(load)}>
                            Usar para IA
                          </Button>
                        )}
                        {!p.is_active_embed && (
                          <Button size="sm" onClick={() => api.put(`/api/providers/${p.id}`, { active_embed: true }).then(load)}>
                            Usar para busca por sentido
                          </Button>
                        )}
                      </div>
                      {testStatus[p.id] && <span className="text-xs text-[var(--text-muted)]">{testStatus[p.id]}</span>}
                    </div>
                  </div>
                </Card>
              ))}
            </div>
          )}

          {/* Prompts (U-092) */}
          {!search && cat === "prompts" && (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
              <div className="space-y-1 lg:col-span-4">
                {bundle.prompts.map((p) => (
                  <button
                    key={p.task}
                    type="button"
                    onClick={() => {
                      setSelectedPrompt(p.task);
                      setPromptDraft(p.text);
                    }}
                    className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-xs cursor-pointer ${
                      selectedPrompt === p.task
                        ? "bg-[var(--bg-selected)] font-semibold text-[var(--accent)]"
                        : "hover:bg-[var(--bg-hover)] text-[var(--text-secondary)]"
                    }`}
                  >
                    <span className="truncate">{p.label}</span>
                    {p.customized && <Badge tone="accent">Editado</Badge>}
                  </button>
                ))}
              </div>
              {activePrompt && (
                <div className="space-y-3 lg:col-span-8">
                  <Card
                    title={activePrompt.label}
                    subtitle={`Versão: ${activePrompt.version} · Variável aceita: {idioma}`}
                    action={
                      <div className="flex gap-2">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={async () => {
                            await api.post(`/api/prompts/${activePrompt.task}/reset`);
                            await load();
                            setPromptDraft(activePrompt.default_text);
                            flash("Prompt restaurado ao padrão");
                          }}
                        >
                          Restaurar padrão
                        </Button>
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={async () => {
                            await api.put(`/api/prompts/${activePrompt.task}`, { text: promptDraft });
                            await load();
                            flash("Instruções salvas");
                          }}
                        >
                          Salvar prompt
                        </Button>
                      </div>
                    }
                  >
                    <textarea
                      value={promptDraft}
                      onChange={(e) => setPromptDraft(e.target.value)}
                      rows={12}
                      className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] p-3 font-mono text-xs leading-relaxed"
                    />
                  </Card>

                  {(activePrompt.task === "minutes" || activePrompt.task === "minutes_memo") && bundle.learning && (
                    <>
                      <LearningMemoCard kind="minutes" state={bundle.learning.minutes} onSaved={syncLearning} onFlash={flash} />
                      <CorrectedTermsCard
                        terms={bundle.learning.corrected_terms}
                        onPromoted={(next, term) => {
                          syncLearning(next);
                          flash(`“${term}” adicionado ao glossário`);
                        }}
                        onFlash={flash}
                      />
                    </>
                  )}

                  {(activePrompt.task === "suggest" || activePrompt.task === "suggest_memo") && bundle.learning && (
                    <LearningMemoCard kind="suggest" state={bundle.learning.suggest} onSaved={syncLearning} onFlash={flash} />
                  )}
                </div>
              )}
            </div>
          )}

          {/* Modelos locais em Ao vivo / Busca */}
          {!search && (cat === "live" || cat === "search") && <ModelsCard focus={cat === "live" ? "live" : "rag"} />}

          {/* Armazenamento & Backup (U-010 / U-205) */}
          {!search && cat === "search" && (
            <Card
              title="Banco SQLite & Backup"
              subtitle={`Esquema v${bundle.storage.schema_version} · Projeção mensal: ${formatBytes(bundle.storage.projected_monthly_bytes)}`}
              action={
                <Button
                  size="sm"
                  variant="primary"
                  onClick={async () => {
                    const res = await api.post<{ files: unknown[]; total_bytes: number; folder_name: string }>("/api/storage/backup", {});
                    setBackupMsg(`Backup criado em ${res.folder_name} (${formatBytes(res.total_bytes)})`);
                  }}
                >
                  <HardDrive className="h-3.5 w-3.5" /> Fazer backup agora
                </Button>
              }
            >
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-lg bg-[var(--bg-app)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Total</div>
                  <div className="text-base font-semibold tabular-nums">{formatBytes(bundle.storage.total_bytes)}</div>
                </div>
                <div className="rounded-lg bg-[var(--bg-app)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Principal</div>
                  <div className="text-base font-semibold tabular-nums">{formatBytes(bundle.storage.main_bytes)}</div>
                </div>
                <div className="rounded-lg bg-[var(--bg-app)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Áudio (FLAC)</div>
                  <div className="text-base font-semibold tabular-nums">{formatBytes(bundle.storage.audio_bytes)}</div>
                </div>
                <div className="rounded-lg bg-[var(--bg-app)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Tela gravada</div>
                  <div className="text-base font-semibold tabular-nums">{formatBytes(bundle.storage.screen_bytes)}</div>
                </div>
              </div>
              {backupMsg && (
                <div className="mt-3 flex items-center gap-2 text-xs text-[var(--success)]">
                  <CheckCircle2 className="h-4 w-4" /> {backupMsg}
                </div>
              )}
            </Card>
          )}

          {/* Sobre & Apoiar (F5.12) */}
          {!search && cat === "about" && about && (
            <div className="space-y-4">
              <Card title={`${about.name} · ${about.version_label}`} subtitle={about.tagline}>
                <div className="space-y-2 text-xs text-[var(--text-secondary)]">
                  <p className="m-0">
                    Autor: <strong>{about.author}</strong> · Licença: <strong>{about.license}</strong> · Python {about.python} ({about.system})
                  </p>
                  <p className="m-0">
                    Repositório:{" "}
                    <a href={about.repository} target="_blank" rel="noreferrer" className="text-[var(--accent)] hover:underline">
                      {about.repository}
                    </a>
                  </p>
                  <div className="mt-3 rounded-lg bg-[var(--accent-soft)] p-3 text-[var(--text)]">
                    <strong>Apoiar o projeto:</strong> Pix ({about.pix_amount}) ou PayPal ({about.paypal_amount}) —{" "}
                    <code className="font-mono">{about.donation_email}</code>
                  </div>
                </div>
              </Card>
              <Card title="Créditos (bibliotecas open source)">
                <div className="grid grid-cols-1 gap-1.5 text-xs sm:grid-cols-2">
                  {about.credits.map((c) => (
                    <div key={c.name} className="flex items-center justify-between rounded bg-[var(--bg-app)] px-2.5 py-1.5">
                      <span className="font-medium text-[var(--text)]">{c.name}</span>
                      <span className="text-[var(--text-muted)]">{c.license}</span>
                    </div>
                  ))}
                </div>
              </Card>
            </div>
          )}

          {/* Lista genérica tipada de chaves CP8 */}
          {filteredSettings.length > 0 && (
            <Card title={search ? "Chaves correspondentes" : "Preferências"}>
              <div className="divide-y divide-[var(--border)]">
                {filteredSettings.map((s) => {
                  const val = draft[s.key] ?? s.value;
                  const boolVal = val === "True" || val === "true" || val === "1";
                  return (
                    <div key={s.key} className="flex flex-wrap items-center justify-between gap-4 py-3 first:pt-0 last:pb-0">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2 text-sm font-medium text-[var(--text)]">
                          <span>{s.label}</span>
                          {s.advanced && <Badge tone="neutral">Avançado</Badge>}
                        </div>
                        <div className="text-[11px] text-[var(--text-muted)]">
                          <span className="font-mono">{s.key}</span> ·{" "}
                          {s.scope === "now" ? "aplica na hora" : "vale na próxima gravação"}
                        </div>
                      </div>

                      <div className="w-56 flex justify-end">
                        {s.key.startsWith("hotkeys.") ? (
                          <HotkeyInput
                            value={val}
                            onChange={(next) => setDraft({ ...draft, [s.key]: next })}
                            error={bundle.hotkey_errors?.[val]}
                          />
                        ) : s.type === "bool" ? (
                          <Switch
                            checked={boolVal}
                            onChange={(next) => setDraft({ ...draft, [s.key]: next ? "True" : "False" })}
                            label={s.label}
                          />
                        ) : s.type === "choice" && s.choices ? (
                          <select
                            value={val}
                            onChange={(e) => setDraft({ ...draft, [s.key]: e.target.value })}
                            className="h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
                          >
                            {s.choices.map((c) => (
                              <option key={c} value={c}>
                                {c}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            value={val}
                            onChange={(e) => setDraft({ ...draft, [s.key]: e.target.value })}
                            className="h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 font-mono text-xs"
                          />
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </Card>
          )}
        </div>
      </section>
    </div>
  );
}
