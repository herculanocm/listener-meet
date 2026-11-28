import React from "react";
import { formatStamp } from "../lib/format";

export type Tone = "neutral" | "accent" | "success" | "warning" | "danger" | "info";

const TONE_STYLES: Record<Tone, string> = {
  neutral: "bg-[var(--bg-subtle)] text-[var(--text-secondary)] border-[var(--border)]",
  accent: "bg-[var(--accent-soft)] text-[var(--accent)] border-transparent",
  success: "bg-[var(--success-bg)] text-[var(--success)] border-transparent",
  warning: "bg-[var(--warning-bg)] text-[var(--warning)] border-transparent",
  danger: "bg-[var(--danger-bg)] text-[var(--danger)] border-transparent",
  info: "bg-[var(--info-bg)] text-[var(--info)] border-transparent",
};

export function Badge({
  children,
  tone = "neutral",
  className = "",
}: {
  children: React.ReactNode;
  tone?: Tone;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${TONE_STYLES[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

export function Button({
  children,
  variant = "secondary",
  size = "md",
  className = "",
  ...rest
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  size?: "sm" | "md" | "icon";
}) {
  const variants = {
    primary: "bg-[var(--accent)] text-[var(--on-accent)] hover:bg-[var(--accent-hover)] border-transparent shadow-xs",
    secondary: "bg-[var(--bg-surface)] text-[var(--text)] hover:bg-[var(--bg-hover)] border-[var(--border-strong)]",
    ghost: "bg-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] border-transparent",
    danger: "bg-[var(--danger)] text-white hover:opacity-90 border-transparent",
  };
  const sizes = {
    sm: "h-7 px-2.5 text-xs gap-1.5 rounded-md",
    md: "h-9 px-3.5 text-sm gap-2 rounded-lg",
    icon: "h-8 w-8 p-0 justify-center rounded-lg",
  };
  return (
    <button
      type="button"
      className={`inline-flex items-center font-medium border transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${variants[variant]} ${sizes[size]} ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
}

export function Card({
  title,
  subtitle,
  action,
  children,
  className = "",
}: {
  title?: string;
  subtitle?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] shadow-[var(--shadow-sm)] ${className}`}
    >
      {(title || action) && (
        <header className="flex items-start justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
          <div>
            {title && <h3 className="text-sm font-semibold text-[var(--text)]">{title}</h3>}
            {subtitle && <p className="mt-0.5 text-xs text-[var(--text-muted)]">{subtitle}</p>}
          </div>
          {action}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Switch({
  checked,
  onChange,
  disabled,
  label,
}: {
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
      className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors cursor-pointer disabled:opacity-50 ${
        checked ? "bg-[var(--accent)]" : "bg-[var(--border-strong)]"
      }`}
    >
      <span
        className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white shadow transition-transform ${
          checked ? "translate-x-4.5" : "translate-x-0.5"
        }`}
      />
    </button>
  );
}

export function LevelMeter({ value, height = 6 }: { value: number; height?: number }) {
  const pct = Math.min(100, Math.max(0, Math.round(Math.sqrt(Math.max(0, value)) * 100)));
  const color = pct > 82 ? "var(--danger)" : pct > 58 ? "var(--warning)" : "var(--success)";
  return (
    <div
      className="w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]"
      style={{ height }}
      role="meter"
      aria-valuenow={pct}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div
        className="h-full w-full origin-left rounded-full"
        style={{ transform: `scaleX(${pct / 100})`, background: color }}
      />
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-surface)]/50 px-6 py-12 text-center">
      <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-[var(--bg-subtle)] text-[var(--text-muted)]">
        {icon}
      </div>
      <h3 className="text-sm font-semibold text-[var(--text)]">{title}</h3>
      <p className="mt-1 max-w-md text-xs text-[var(--text-muted)]">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

const STAMP_RE = /\[(\d{1,2}:\d{2}(?::\d{2})?)\]/g;

function parseStampToMs(stamp: string): number {
  const parts = stamp.split(":").map(Number);
  if (parts.length === 3) return (parts[0] * 3600 + parts[1] * 60 + parts[2]) * 1000;
  return (parts[0] * 60 + parts[1]) * 1000;
}

export function MarkdownView({
  text,
  onSeek,
}: {
  text: string;
  onSeek?: (tMs: number) => void;
}) {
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
          className="mx-0.5 inline-flex items-center rounded bg-[var(--accent-soft)] px-1.5 py-0.2 font-mono text-xs text-[var(--accent)] hover:underline cursor-pointer tabular-nums"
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
    <div className="space-y-2 text-sm leading-relaxed text-[var(--text)]">
      {lines.map((raw, i) => {
        const line = raw.trimEnd();
        if (!line.trim()) return <div key={i} className="h-1" />;
        if (line.startsWith("### ")) {
          return <h4 key={i} className="pt-2 text-sm font-semibold text-[var(--text)]">{renderInline(line.slice(4))}</h4>;
        }
        if (line.startsWith("## ")) {
          return <h3 key={i} className="pt-3 text-base font-semibold text-[var(--text)]">{renderInline(line.slice(3))}</h3>;
        }
        if (line.startsWith("# ")) {
          return <h2 key={i} className="pt-2 text-lg font-semibold text-[var(--text)]">{renderInline(line.slice(2))}</h2>;
        }
        if (line.startsWith("- ") || line.startsWith("* ")) {
          return (
            <div key={i} className="flex gap-2 pl-2">
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--accent)]" />
              <p className="m-0">{renderInline(line.slice(2))}</p>
            </div>
          );
        }
        return <p key={i} className="m-0 text-[var(--text-secondary)]">{renderInline(line)}</p>;
      })}
    </div>
  );
}
