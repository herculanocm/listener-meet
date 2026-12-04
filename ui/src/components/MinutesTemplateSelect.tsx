// Seletor reutilizável de modelo de ata por tipo de reunião (F6.10, U-224)
export const BUILTIN_MINUTES_TEMPLATES = [
  { id: "padrao", label: "Padrão" },
  { id: "one_on_one", label: "1:1" },
  { id: "tecnica", label: "Alinhamento técnico" },
  { id: "cliente", label: "Cliente / Comercial" },
  { id: "entrevista", label: "Entrevista" },
] as const;

export function minutesTemplateLabel(id: string | null | undefined): string {
  const found = BUILTIN_MINUTES_TEMPLATES.find((t) => t.id === (id || "padrao"));
  return found ? found.label : "Padrão";
}

interface MinutesTemplateSelectProps {
  value: string;
  onChange: (next: string) => void;
  testId?: string;
  ariaLabel?: string;
  className?: string;
}

export function MinutesTemplateSelect({
  value,
  onChange,
  testId,
  ariaLabel = "Modelo de ata",
  className = "h-8 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2 text-xs text-[var(--text)]",
}: MinutesTemplateSelectProps) {
  return (
    <select
      value={value || "padrao"}
      onChange={(e) => onChange(e.target.value)}
      aria-label={ariaLabel}
      data-testid={testId}
      className={className}
    >
      {BUILTIN_MINUTES_TEMPLATES.map((t) => (
        <option key={t.id} value={t.id}>
          {t.label}
        </option>
      ))}
    </select>
  );
}
