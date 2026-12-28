import { useEffect, useMemo, useRef, useState } from "react";
import type { ProviderModelOption } from "../../api/types";

const CUSTOM_OPTION = "__custom__";

interface ModelGroup {
  label: string;
  items: ProviderModelOption[];
}

function geminiBucket(id: string): string {
  const low = id.toLowerCase();
  if (low.startsWith("gemini-4")) return "Gemini 4";
  if (low.startsWith("gemini-3")) return "Gemini 3";
  if (low.startsWith("gemini-2.5")) return "Gemini 2.5";
  if (low.startsWith("gemini-")) return "Outros Gemini";
  return "Outros da API";
}

function groupGeminiModels(items: ProviderModelOption[], suffix: string): ModelGroup[] {
  const order = ["Gemini 4", "Gemini 3", "Gemini 2.5", "Outros Gemini", "Outros da API"];
  const buckets = new Map<string, ProviderModelOption[]>();
  for (const m of items) {
    const key = geminiBucket(m.id);
    const list = buckets.get(key) ?? [];
    list.push(m);
    buckets.set(key, list);
  }
  return order
    .filter((k) => (buckets.get(k)?.length ?? 0) > 0)
    .map((k) => ({ label: suffix ? `${k} (${suffix})` : k, items: buckets.get(k) ?? [] }));
}

export function buildModelGroups(
  providerKind: string,
  apiModels: ProviderModelOption[],
  suggestedModels: ProviderModelOption[],
): ModelGroup[] {
  const fromApi = apiModels.length > 0;
  const apiIds = new Set(apiModels.map((m) => m.id));
  const missingSuggested = suggestedModels.filter((m) => !apiIds.has(m.id));
  if (providerKind === "openai") {
    const groups: ModelGroup[] = [];
    if (fromApi) groups.push({ label: "Na sua conta OpenAI", items: apiModels });
    if (missingSuggested.length) {
      groups.push({ label: fromApi ? "Sugestões fora da lista da conta" : "Sugestões da OpenAI", items: missingSuggested });
    }
    return groups;
  }
  if (providerKind === "gemini") {
    const base = fromApi ? groupGeminiModels(apiModels, "") : groupGeminiModels(suggestedModels, "sugeridos");
    if (fromApi && missingSuggested.length > 0) {
      base.push({ label: "Sugeridos (fora da resposta da API)", items: missingSuggested });
    }
    return base;
  }
  const groups: ModelGroup[] = [];
  if (fromApi) groups.push({ label: "Disponíveis na API", items: apiModels });
  if (missingSuggested.length > 0) groups.push({ label: fromApi ? "Outros sugeridos" : "Sugeridos", items: missingSuggested });
  return groups;
}

function formatModelOption(m: ProviderModelOption): string {
  const name = m.display_name?.trim() || "";
  if (name && name.toLowerCase() !== m.id.toLowerCase()) return `${name} (${m.id})`;
  return m.id;
}

export interface ProviderModelSelectProps {
  providerId: string;
  providerKind: string;
  field: "fast_model" | "strong_model";
  label: string;
  value: string;
  defaultModel?: string;
  apiModels: ProviderModelOption[];
  suggestedModels: ProviderModelOption[];
  disabled?: boolean;
  onCommit: (next: string) => void;
}

function useModelSelect({ providerKind, value, defaultModel, apiModels, suggestedModels, onCommit }: ProviderModelSelectProps) {
  const effectiveValue = value || defaultModel || "";
  const groups = useMemo(
    () => buildModelGroups(providerKind, apiModels, suggestedModels),
    [providerKind, apiModels, suggestedModels],
  );
  const allIds = useMemo(() => new Set(groups.flatMap((g) => g.items.map((m) => m.id))), [groups]);
  const hasOptions = allIds.size > 0;
  const isKnown = !effectiveValue || allIds.has(effectiveValue);

  const [manualMode, setManualMode] = useState(!hasOptions || !isKnown);
  const [draft, setDraft] = useState(effectiveValue);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => { setDraft(effectiveValue); }, [effectiveValue]);

  useEffect(() => {
    if (!hasOptions || !isKnown) {
      setManualMode(true);
    } else if (document.activeElement !== inputRef.current) {
      setManualMode(false);
    }
  }, [effectiveValue, hasOptions, isKnown]);

  const enterManualMode = () => {
    setDraft(effectiveValue);
    setManualMode(true);
    window.setTimeout(() => inputRef.current?.focus(), 0);
  };

  const commitDraft = () => {
    const clean = draft.trim();
    if (clean !== (value || "") && (clean !== effectiveValue || Boolean(value))) onCommit(clean);
  };

  return { effectiveValue, groups, isKnown, hasOptions, manualMode, setManualMode, enterManualMode, inputRef, draft, setDraft, commitDraft };
}

function ModelList({ controlId, state, props }: {
  controlId: string; state: ReturnType<typeof useModelSelect>; props: ProviderModelSelectProps;
}) {
  const { effectiveValue, isKnown, groups, enterManualMode } = state;
  const { value, disabled, onCommit } = props;
  return (
    <select
      id={controlId}
      data-testid={controlId}
      value={effectiveValue || CUSTOM_OPTION}
      disabled={disabled}
      onChange={(e) => {
        const next = e.target.value;
        if (next === CUSTOM_OPTION) {
          enterManualMode();
          return;
        }
        if (next !== (value || "")) onCommit(next);
      }}
      className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2 text-xs leading-4 text-[var(--text)]"
    >
      {!isKnown && effectiveValue && (
        <option value={effectiveValue}>{effectiveValue} (personalizado)</option>
      )}
      {groups.map((g) => (
        <optgroup key={g.label} label={g.label}>
          {g.items.map((m) => (
            <option key={m.id} value={m.id}>
              {formatModelOption(m)}
            </option>
          ))}
        </optgroup>
      ))}
      <optgroup label="Fallback manual">
        <option value={CUSTOM_OPTION}>Outro modelo (digitar ID)…</option>
      </optgroup>
    </select>
  );
}

// O controle continua editável durante a atualização da lista.
export function ProviderModelSelect(props: ProviderModelSelectProps) {
  const state = useModelSelect(props);
  const { hasOptions, manualMode, setManualMode, enterManualMode, inputRef, draft, setDraft, commitDraft } = state;
  const { providerId, field, defaultModel, disabled, label } = props;
  const controlId = `provider-${providerId}-${field}`;
  const placeholder = defaultModel ? `ex.: ${defaultModel}` : "Digite o ID do modelo";

  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={controlId} className="text-xs leading-4 text-[var(--text-secondary)]">
          {label}
        </label>
        {hasOptions && (
          <button
            type="button"
            disabled={disabled}
            onClick={() => (manualMode ? setManualMode(false) : enterManualMode())}
            className="cursor-pointer text-[11px] leading-4 text-[var(--accent)] hover:underline disabled:opacity-45"
          >
            {manualMode ? "Escolher da lista" : "Digitar ID"}
          </button>
        )}
      </div>

      {manualMode || !hasOptions ? (
        <input
          ref={inputRef}
          id={controlId}
          data-testid={controlId}
          value={draft}
          disabled={disabled}
          placeholder={placeholder}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commitDraft}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              e.currentTarget.blur();
            }
          }}
          className="mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 font-mono text-xs leading-4"
        />
      ) : (
        <ModelList controlId={controlId} state={state} props={props} />
      )}
    </div>
  );
}
