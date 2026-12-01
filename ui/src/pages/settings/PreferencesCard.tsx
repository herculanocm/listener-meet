import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { SettingItem } from "../../api/types";
import { HotkeyInput } from "../../components/HotkeyInput";
import { Badge, Button, Card, Switch } from "../../components/Primitives";
import { plural } from "../../lib/format";

function SettingControl({
  s,
  val,
  hotkeyErrors,
  onChange,
}: {
  s: SettingItem;
  val: string;
  hotkeyErrors?: Record<string, string>;
  onChange: (next: string) => void;
}) {
  const boolVal = val === "True" || val === "true" || val === "1";
  if (s.key.startsWith("hotkeys.")) {
    return <HotkeyInput value={val} onChange={onChange} error={hotkeyErrors?.[val]} />;
  }
  if (s.type === "bool") {
    return <Switch checked={boolVal} onChange={(next) => onChange(next ? "True" : "False")} label={s.label} />;
  }
  if (s.type === "choice" && s.choices) {
    return (
      <select
        value={val}
        onChange={(e) => onChange(e.target.value)}
        className="h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs leading-4"
      >
        {s.choices.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    );
  }
  return (
    <input
      value={val}
      onChange={(e) => onChange(e.target.value)}
      className="h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 font-mono text-xs leading-4"
    />
  );
}

function SettingRow({
  s,
  val,
  showKey,
  hotkeyErrors,
  onChange,
}: {
  s: SettingItem;
  val: string;
  showKey: boolean;
  hotkeyErrors?: Record<string, string>;
  onChange: (next: string) => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-4 py-3 first:pt-0 last:pb-0">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2 text-sm leading-5 font-medium text-[var(--text)]">
          <span>{s.label}</span>
          {s.advanced && showKey && <Badge tone="neutral">Avançado</Badge>}
        </div>
        <div className="text-xs leading-4 text-[var(--text-muted)]">
          {showKey && (
            <>
              <span className="font-mono">{s.key}</span> ·{" "}
            </>
          )}
          {s.scope === "now" ? "aplica na hora" : "vale na próxima gravação"}
        </div>
      </div>
      <div className="flex w-full justify-end sm:w-56">
        <SettingControl s={s} val={val} hotkeyErrors={hotkeyErrors} onChange={onChange} />
      </div>
    </div>
  );
}

// Lista tipada de preferências com chaves técnicas e opções avançadas atrás de "Avançado" (F6.3, 1K.2, U-214, CP8)
export function PreferencesCard({
  settings,
  draft,
  hotkeyErrors,
  isSearch,
  onChange,
}: {
  settings: SettingItem[];
  draft: Record<string, string>;
  hotkeyErrors?: Record<string, string>;
  isSearch: boolean;
  onChange: (key: string, value: string) => void;
}) {
  const [showAdvanced, setShowAdvanced] = useState(false);

  const standard = isSearch ? settings : settings.filter((s) => !s.advanced);
  const advanced = isSearch ? [] : settings.filter((s) => s.advanced);
  const visible = showAdvanced ? [...standard, ...advanced] : standard;

  return (
    <Card
      title={isSearch ? "Chaves correspondentes" : "Preferências"}
      subtitle={plural(visible.length, "configuração visível", "configurações visíveis")}
      action={
        <Button size="sm" variant="ghost" onClick={() => setShowAdvanced((v) => !v)} aria-expanded={showAdvanced}>
          {showAdvanced ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          {advanced.length > 0 ? `Avançado (${plural(advanced.length, "opção", "opções")})` : "Avançado"}
        </Button>
      }
    >
      <div className="divide-y divide-[var(--border)]">
        {visible.map((s) => (
          <SettingRow
            key={s.key}
            s={s}
            val={draft[s.key] ?? s.value}
            showKey={showAdvanced}
            hotkeyErrors={hotkeyErrors}
            onChange={(next) => onChange(s.key, next)}
          />
        ))}
      </div>
    </Card>
  );
}
