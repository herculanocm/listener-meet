import React from "react";
import { AlertCircle, RotateCw } from "lucide-react";
import { formatStamp } from "../lib/format";

export type Tone = "neutral" | "accent" | "success" | "warning" | "danger" | "info";

const TONE_STYLES: Record<Tone, string> = {
  neutral: "bg-[var(--bg-subtle)] text-[var(--text-secondary)] border-[var(--border)]",
  accent: "bg-[var(--accent-soft)] text-[var(--accent)] border-transparent",
  success: "bg-[var(--success-bg)] text-[var(--success)] border-transparent",
  warning: "bg-[var(--warning-bg)] text-[var(--warning)] border-transparent",
  danger: "bg-[var(--danger-bg)] text-[var(--danger-text)] border-transparent",
  info: "bg-[var(--info-bg)] text-[var(--info)] border-transparent",
};

export function Badge({ children, tone = "neutral", className = "" }: {
  children: React.ReactNode;
  tone?: Tone;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs leading-4 font-medium whitespace-nowrap ${TONE_STYLES[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

// Botão Fluent na grade de 4 px (24/32/40 px), sem quebra de rótulo (F6.3, 0B.8, contrato 9)
export function Button({ children, variant = "secondary", size = "md", className = "", ...rest }:
  React.ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: "primary" | "secondary" | "ghost" | "danger";
    size?: "sm" | "md" | "lg" | "icon";
  }) {
  const variants = {
    primary: "bg-[var(--accent)] text-[var(--on-accent)] hover:bg-[var(--accent-hover)] border-transparent shadow-[var(--shadow-sm)]",
    secondary: "bg-[var(--bg-surface)] text-[var(--text)] hover:bg-[var(--bg-hover)] border-[var(--stroke-control)]",
    ghost: "bg-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] border-transparent",
    danger: "bg-[var(--danger-fill)] text-[var(--on-danger)] hover:opacity-90 border-transparent",
  };
  const sizes = {
    sm: "h-6 px-2.5 text-xs leading-4 gap-1.5 rounded-[4px]",
    md: "h-8 px-3 text-sm leading-5 gap-2 rounded-[4px]",
    lg: "h-10 px-4 text-sm leading-5 gap-2 rounded-[4px]",
    icon: "h-8 w-8 p-0 justify-center rounded-[4px]",
  };
  return (
    <button
      type="button"
      className={`inline-flex shrink-0 items-center font-medium whitespace-nowrap border transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${variants[variant]} ${sizes[size]} ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
}

export function Card({ title, subtitle, action, children, className = "" }: {
  title?: string;
  subtitle?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] shadow-[var(--shadow-sm)] ${className}`}>
      {(title || action) && (
        <header className="flex items-start justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
          <div>
            {title && <h3 className="text-sm leading-5 font-semibold text-[var(--text)]">{title}</h3>}
            {subtitle && <p className="mt-0.5 text-xs leading-4 text-[var(--text-muted)]">{subtitle}</p>}
          </div>
          {action}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Switch({ checked, onChange, disabled, label }: {
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  label?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors cursor-pointer disabled:opacity-50 ${
        checked ? "border-transparent bg-[var(--accent)]" : "border-[var(--stroke-control)] bg-[var(--bg-subtle)]"
      }`}
    >
      <span
        className={`inline-block h-3.5 w-3.5 transform rounded-full shadow transition-transform ${
          checked ? "translate-x-[18px] bg-[var(--on-accent)]" : "translate-x-[2px] bg-[var(--text-secondary)]"
        }`}
      />
    </button>
  );
}

// Medidor de nível atualizado por variável CSS --level, sem estado React (F6.3, U-211, contrato 9)
export function LevelMeter({ value, height = 6, barRef }: {
  value: number;
  height?: number;
  barRef?: React.Ref<HTMLDivElement>;
}) {
  const pct = Math.min(100, Math.max(0, Math.round(Math.sqrt(Math.max(0, value)) * 100)));
  const color = pct > 97 ? "var(--meter-clip)" : pct >= 85 ? "var(--meter-hot)" : "var(--meter-ok)";
  return (
    <div
      className="w-full overflow-hidden rounded-full bg-[var(--meter-track)]"
      style={{ height }}
      role="meter"
      aria-valuenow={pct}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div
        ref={barRef}
        className="h-full w-full origin-left rounded-full"
        style={{ "--level": String(pct / 100), transform: "scaleX(var(--level, 0))", background: color } as React.CSSProperties}
      />
    </div>
  );
}

export function EmptyState({ icon, title, description, action }: {
  icon: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-[8px] border border-dashed border-[var(--stroke-control)] bg-[var(--bg-layer-alt)] px-5 py-7 text-center">
      <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-[8px] bg-[var(--bg-subtle)] text-[var(--text-muted)]">
        {icon}
      </div>
      <h3 className="text-sm leading-5 font-semibold text-[var(--text)]">{title}</h3>
      <p className="mt-1 max-w-md text-xs leading-4 text-[var(--text-muted)]">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Skeleton({ lines = 3, className = "" }: { lines?: number; className?: string }) {
  const widths = ["w-full", "w-5/6", "w-2/3", "w-4/5"];
  return (
    <div className={`space-y-2 ${className}`} aria-busy="true" aria-live="polite">
      {Array.from({ length: Math.max(1, lines) }, (_, idx) => (
        <div key={idx} className={`h-4 animate-pulse rounded-[4px] bg-[var(--bg-subtle)] ${widths[idx % widths.length]}`} />
      ))}
    </div>
  );
}

export function InlineError({ message, onRetry, className = "" }: {
  message: string;
  onRetry?: () => void;
  className?: string;
}) {
  return (
    <div
      role="alert"
      className={`flex items-center justify-between gap-3 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--danger-bg)] px-3 py-2 text-sm leading-5 text-[var(--danger-text)] ${className}`}
    >
      <div className="flex min-w-0 items-center gap-2">
        <AlertCircle className="h-4 w-4 shrink-0" />
        <span className="truncate">{message}</span>
      </div>
      {onRetry && (
        <Button size="sm" variant="secondary" onClick={onRetry}>
          <RotateCw className="h-3.5 w-3.5" />
          Tentar de novo
        </Button>
      )}
    </div>
  );
}

export function ListRow({ title, subtitle, meta, leading, trailing, selected = false, onClick, className = "" }: {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  meta?: React.ReactNode;
  leading?: React.ReactNode;
  trailing?: React.ReactNode;
  selected?: boolean;
  onClick?: () => void;
  className?: string;
}) {
  const base = `flex w-full items-center justify-between gap-3 border-b border-[var(--border)] px-3 py-2.5 text-left transition-colors ${
    selected ? "bg-[var(--bg-selected)]" : "bg-transparent hover:bg-[var(--bg-hover)]"
  } ${onClick ? "cursor-pointer" : ""} ${className}`;

  const body = (
    <>
      <div className="flex min-w-0 flex-1 items-center gap-3">
        {leading && <div className="shrink-0">{leading}</div>}
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm leading-5 font-medium text-[var(--text)]">{title}</div>
          {subtitle && <div className="mt-0.5 truncate text-xs leading-4 text-[var(--text-muted)]">{subtitle}</div>}
        </div>
      </div>
      {(meta || trailing) && (
        <div className="flex shrink-0 items-center gap-2 text-xs leading-4 text-[var(--text-muted)]">
          {meta}
          {trailing}
        </div>
      )}
    </>
  );

  if (onClick) return <button type="button" onClick={onClick} className={base}>{body}</button>;
  return <div className={base}>{body}</div>;
}

// Divisor arrastável via pointer events entre dois painéis (F6.3, 0B.8, 1F.2, contrato 9)
export function SplitPane({ ratio, min = 0.35, max = 0.75, onChange, left, right, className = "" }: {
  ratio: number;
  min?: number;
  max?: number;
  onChange: (nextRatio: number) => void;
  left: React.ReactNode;
  right: React.ReactNode;
  className?: string;
}) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);
  const clamp = (v: number) => Math.min(max, Math.max(min, Number(v.toFixed(3))));
  const clamped = clamp(ratio);

  const updateFromClientX = (clientX: number) => {
    const rect = containerRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return;
    onChange(clamp((clientX - rect.left) / rect.width));
  };

  return (
    <div ref={containerRef} className={`flex min-h-0 min-w-0 flex-1 ${className}`}>
      <div className="min-h-0 min-w-0 shrink-0" style={{ width: `${clamped * 100}%` }}>{left}</div>
      <div
        role="separator"
        aria-orientation="vertical"
        aria-valuenow={Math.round(clamped * 100)}
        aria-valuemin={Math.round(min * 100)}
        aria-valuemax={Math.round(max * 100)}
        tabIndex={0}
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); updateFromClientX(e.clientX); }}
        onPointerMove={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) updateFromClientX(e.clientX); }}
        onPointerUp={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId); }}
        onKeyDown={(e) => {
          if (e.key === "ArrowLeft") onChange(clamp(clamped - 0.02));
          if (e.key === "ArrowRight") onChange(clamp(clamped + 0.02));
        }}
        className="group relative flex w-2 shrink-0 cursor-col-resize items-center justify-center select-none touch-none"
      >
        <span className="h-full w-px bg-[var(--border)] transition-colors group-hover:w-0.5 group-hover:bg-[var(--accent)]" />
      </div>
      <div className="min-h-0 min-w-0 flex-1">{right}</div>
    </div>
  );
}

const STAMP_RE = /\[(\d{1,2}:\d{2}(?::\d{2})?)\]/g;

function parseStampToMs(stamp: string): number {
  const parts = stamp.split(":").map(Number);
  if (parts.length === 3) return (parts[0] * 3600 + parts[1] * 60 + parts[2]) * 1000;
  return (parts[0] * 60 + parts[1]) * 1000;
}

export function MarkdownView({ text, onSeek }: { text: string; onSeek?: (tMs: number) => void }) {
  if (!text.trim()) return null;
  const lines = text.split("\n");

  const renderInline = (line: string) => {
    const out: React.ReactNode[] = [];
    let last = 0;
    let m: RegExpExecArray | null;
    STAMP_RE.lastIndex = 0;
    while ((m = STAMP_RE.exec(line)) !== null) {
      if (m.index > last) out.push(line.slice(last, m.index));
      const ms = parseStampToMs(m[1]);
      out.push(
        <button
          key={`${m.index}-${ms}`}
          type="button"
          onClick={() => onSeek?.(ms)}
          className="mx-0.5 inline-flex items-center rounded-[4px] bg-[var(--accent-soft)] px-1.5 py-0.5 font-mono text-xs leading-4 text-[var(--accent)] hover:underline cursor-pointer tabular-nums"
          title={`Ouvir a partir de ${formatStamp(ms)}`}
        >
          [{m[1]}]
        </button>,
      );
      last = m.index + m[0].length;
    }
    if (last < line.length) out.push(line.slice(last));
    return out;
  };

  return (
    <div className="space-y-2 text-sm leading-5 text-[var(--text)]">
      {lines.map((raw, i) => {
        const line = raw.trimEnd();
        if (!line.trim()) return <div key={i} className="h-1" />;
        if (line.startsWith("### ")) return <h4 key={i} className="pt-2 text-sm leading-5 font-semibold text-[var(--text)]">{renderInline(line.slice(4))}</h4>;
        if (line.startsWith("## ")) return <h3 key={i} className="pt-3 text-base leading-[22px] font-semibold text-[var(--text)]">{renderInline(line.slice(3))}</h3>;
        if (line.startsWith("# ")) return <h2 key={i} className="font-[var(--font-display)] pt-2 text-xl leading-7 font-semibold text-[var(--text)]">{renderInline(line.slice(2))}</h2>;
        if (line.startsWith("- ") || line.startsWith("* ")) {
          return (
            <div key={i} className="flex gap-2 pl-2">
              <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--accent)]" />
              <p className="m-0">{renderInline(line.slice(2))}</p>
            </div>
          );
        }
        return <p key={i} className="m-0 text-[var(--text-secondary)]">{renderInline(line)}</p>;
      })}
    </div>
  );
}
