import { useEffect, useMemo, useRef, useState } from "react";
import { RotateCcw, Save, Search } from "lucide-react";
import { api } from "../api/client";
import type { AboutInfo, LearningState, SettingsBundle, ThemeMode } from "../api/types";
import { ModelsCard } from "../components/ModelsCard";
import { Badge, Button, InlineError, Skeleton } from "../components/Primitives";
import { formatActionError } from "../lib/actionError";
import { applyTheme } from "../lib/format";
import { SETTINGS_CATEGORIES } from "./settings/constants";
import { IntegrationsSection } from "./settings/IntegrationsSection";
import { KeysSection } from "./settings/KeysSection";
import { PreferencesCard } from "./settings/PreferencesCard";
import { PromptsSection } from "./settings/PromptsSection";
import { RagIndexCard } from "./settings/RagIndexCard";
import { AboutSection, StorageSection } from "./settings/StorageAboutSection";
import { useSettingsDraft } from "./settings/useSettingsDraft";

function SettingsSidebar({ cat, search, dirtyCategories, onSearch, onSelectCategory }: {
  cat: string; search: string; dirtyCategories: Set<string>;
  onSearch: (next: string) => void; onSelectCategory: (id: string) => void;
}) {
  return (
    <aside className="flex flex-col border-b border-[var(--border)] bg-[var(--bg-layer-alt)] p-3 md:col-span-4 md:border-r md:border-b-0 lg:col-span-3">
      <div className="relative mb-2 md:mb-3">
        <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
        <input
          value={search}
          onChange={(e) => onSearch(e.target.value)}
          placeholder="Buscar configuração…"
          className="h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] pr-2.5 pl-8 text-xs leading-4"
        />
      </div>
      <nav className="flex gap-1 overflow-x-auto md:flex-1 md:flex-col md:space-y-0.5 md:overflow-x-visible md:overflow-y-auto">
        {SETTINGS_CATEGORIES.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            data-settings-cat={id}
            onClick={() => { onSearch(""); onSelectCategory(id); }}
            className={`flex shrink-0 items-center gap-2.5 rounded-[4px] px-2.5 py-2 text-left text-xs leading-4 font-medium cursor-pointer md:w-full ${
              !search && cat === id ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            <Icon className="h-4 w-4 shrink-0" />
            <span className="whitespace-nowrap">{label}</span>
            {dirtyCategories.has(id) && (
              <span
                data-testid={`settings-dirty-${id}`}
                aria-label="Alterações não salvas"
                title="Alterações não salvas"
                className="ml-auto h-2 w-2 shrink-0 rounded-full bg-[var(--accent)]"
              />
            )}
          </button>
        ))}
      </nav>
    </aside>
  );
}

function SettingsHeader({ title, notice, saving, onReset, onSave }: {
  title: string; notice: string; saving: boolean; onReset: () => void; onSave: () => void;
}) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--bg-surface)] px-4 py-3 md:px-6">
      <div className="min-w-0">
        <h1 className="truncate text-base leading-[22px] font-semibold text-[var(--text)]">{title}</h1>
        <p className="text-xs leading-4 text-[var(--text-muted)]">Todas as configurações editáveis a qualquer momento</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {notice && <Badge tone="info">{notice}</Badge>}
        <Button size="sm" variant="ghost" onClick={onReset}><RotateCcw className="h-3.5 w-3.5" /> Restaurar padrão</Button>
        <Button size="sm" variant="primary" disabled={saving} onClick={onSave}><Save className="h-3.5 w-3.5" /> {saving ? "Salvando…" : "Salvar"}</Button>
      </div>
    </header>
  );
}

function useSettingsActions(
  st: ReturnType<typeof useSettingsDraft>,
  filteredSettings: SettingsBundle["settings"],
  onThemeChange: (t: ThemeMode) => void,
) {
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [actionError, setActionError] = useState<{ message: string; retry?: () => void } | null>(null);
  const noticeTimerRef = useRef<number | null>(null);
  useEffect(() => () => { if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current); }, []);
  const flash = (msg: string) => {
    setNotice(msg);
    if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
    noticeTimerRef.current = window.setTimeout(() => { noticeTimerRef.current = null; setNotice(""); }, 3200);
  };

  const saveAll = async () => {
    const { payload, changedKeys, hfChanged } = st.buildPatchPayload();
    if (changedKeys.length === 0 && !hfChanged) { flash("Nenhuma alteração pendente"); return; }
    setSaving(true); setActionError(null);
    try {
      const updated = await api.patch<SettingsBundle>("/api/settings", payload);
      st.applyBundle(updated, { clearSavedKeys: changedKeys, clearSavedHf: hfChanged });
      if ("ui.theme" in payload.settings) {
        const t = (payload.settings["ui.theme"] || "system") as ThemeMode;
        applyTheme(t); onThemeChange(t);
      }
      flash("Configurações salvas");
    } catch (e) { setActionError({ message: formatActionError("salvar as configurações", e), retry: () => void saveAll() }); }
    finally { setSaving(false); }
  };

  const resetSection = async () => {
    // Lista vazia no serviço restaura TODAS as configurações: seção sem itens (Chaves, Prompts, busca vazia) não pede nada (0.22.1)
    if (filteredSettings.length === 0) { flash("Nada a restaurar nesta seção"); return; }
    if (!window.confirm("Restaurar valores padrão das configurações desta seção?")) return;
    setActionError(null);
    try {
      const keys = filteredSettings.map((s) => s.key);
      st.applyBundle(await api.post<SettingsBundle>("/api/settings/reset", { keys }), { resetKeys: keys });
      flash("Padrões restaurados");
    } catch (e) { setActionError({ message: formatActionError("restaurar padrões", e), retry: () => void resetSection() }); }
  };

  return { saving, notice, actionError, flash, saveAll, resetSection };
}

interface SettingsBodyProps {
  cat: string;
  search: string;
  bundle: SettingsBundle;
  about: AboutInfo | null;
  draft: Record<string, string>;
  hfToken: string;
  selectedPrompt: string;
  promptDraft: string;
  filteredSettings: SettingsBundle["settings"];
  onHfTokenChange: (v: string) => void;
  onDraftChange: (k: string, v: string) => void;
  onSelectPrompt: (task: string, text: string) => void;
  onPromptDraftChange: (v: string) => void;
  onReload: () => Promise<void>;
  onSyncLearning: (next: LearningState) => void;
  onFlash: (msg: string) => void;
}

function SettingsContentBody(p: SettingsBodyProps) {
  const isSearch = Boolean(p.search.trim());
  return (
    <>
      {!isSearch && p.cat === "keys" && <KeysSection providers={p.bundle.providers} hfToken={p.hfToken} onHfTokenChange={p.onHfTokenChange} onReload={p.onReload} />}
      {!isSearch && p.cat === "integrations" && (
        <IntegrationsSection draft={p.draft} onDraftChange={p.onDraftChange} onReload={p.onReload} onFlash={p.onFlash} />
      )}
      {!isSearch && p.cat === "prompts" && (
        <PromptsSection
          prompts={p.bundle.prompts}
          learning={p.bundle.learning}
          selectedPrompt={p.selectedPrompt}
          promptDraft={p.promptDraft}
          onSelectPrompt={p.onSelectPrompt}
          onDraftChange={p.onPromptDraftChange}
          onReload={p.onReload}
          onSyncLearning={p.onSyncLearning}
          onFlash={p.onFlash}
        />
      )}
      {!isSearch && p.cat === "search" && <ModelsCard focus="rag" />}
      {!isSearch && p.cat === "search" && <RagIndexCard onFlash={p.onFlash} />}
      {!isSearch && p.cat === "search" && <StorageSection storage={p.bundle.storage} />}
      {!isSearch && p.cat === "about" && p.about && <AboutSection about={p.about} />}
      {p.filteredSettings.length > 0 && (isSearch || p.cat !== "integrations") && (
        <PreferencesCard settings={p.filteredSettings} draft={p.draft} hotkeyErrors={p.bundle.hotkey_errors} isSearch={isSearch} onChange={p.onDraftChange} />
      )}
    </>
  );
}

// Fachada fina de Configurações com preservação de rascunho e ponto U-221 (F6.3, F6.7, CP8)
export function SettingsPage({ onThemeChange }: { onThemeChange: (t: ThemeMode) => void }) {
  const st = useSettingsDraft();
  const [cat, setCat] = useState("keys");
  const [search, setSearch] = useState("");

  const filteredSettings = useMemo(() => {
    if (!st.bundle) return [];
    const q = search.trim().toLowerCase();
    if (q) return st.bundle.settings.filter((s) => `${s.label} ${s.key}`.toLowerCase().includes(q));
    return st.bundle.settings.filter((s) => s.category === cat || (cat === "search" && s.category === "data"));
  }, [st.bundle, cat, search]);

  const act = useSettingsActions(st, filteredSettings, onThemeChange);

  if (st.loadError && !st.bundle) return <div className="p-6"><InlineError message={st.loadError} onRetry={() => void st.load()} /></div>;
  if (!st.bundle) return <Skeleton lines={6} className="p-6" />;

  const title = search ? `Resultados para “${search}”` : SETTINGS_CATEGORIES.find((c) => c.id === cat)?.label || "Configurações";

  return (
    <div className="grid h-full grid-cols-1 overflow-hidden md:grid-cols-12">
      <SettingsSidebar cat={cat} search={search} dirtyCategories={st.dirtyCategories} onSearch={setSearch} onSelectCategory={setCat} />
      <section className="flex min-h-0 flex-1 flex-col md:col-span-8 lg:col-span-9">
        <SettingsHeader title={title} notice={act.notice} saving={act.saving} onReset={() => void act.resetSection()} onSave={() => void act.saveAll()} />
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          {act.actionError && <InlineError message={act.actionError.message} onRetry={act.actionError.retry} />}
          <SettingsContentBody
            cat={cat} search={search} bundle={st.bundle} about={st.about} draft={st.draft} hfToken={st.hfToken}
            selectedPrompt={st.selectedPrompt} promptDraft={st.promptDraft} filteredSettings={filteredSettings}
            onHfTokenChange={st.setHfToken} onDraftChange={st.setDraftField}
            onSelectPrompt={(t, txt) => { st.setSelectedPrompt(t); st.setPromptDraft(txt); }}
            onPromptDraftChange={st.setPromptDraft} onReload={st.load} onSyncLearning={st.syncLearning} onFlash={act.flash}
          />
        </div>
      </section>
    </div>
  );
}
