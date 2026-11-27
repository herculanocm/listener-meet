import React, { useEffect, useMemo, useState } from "react";
import {
  Activity,
  CheckSquare,
  FolderClock,
  Mic,
  Moon,
  Search,
  Settings,
  Sparkles,
  Users,
} from "lucide-react";
import type { MeetingItem, NavSection } from "../api/types";
import { formatDuration } from "../lib/format";

interface CommandItem {
  id: string;
  group: string;
  label: string;
  hint?: string;
  icon: React.ReactNode;
  run: () => void;
}

export function CommandPalette({
  open,
  onClose,
  meetings,
  onNavigate,
  onOpenMeeting,
  onCycleTheme,
}: {
  open: boolean;
  onClose: () => void;
  meetings: MeetingItem[];
  onNavigate: (s: NavSection) => void;
  onOpenMeeting: (id: number) => void;
  onCycleTheme: () => void;
}) {
  const [query, setQuery] = useState("");
  const [idx, setIdx] = useState(0);

  const items = useMemo<CommandItem[]>(() => {
    const base: CommandItem[] = [
      { id: "rec", group: "Ações", label: "Nova gravação (Pré-voo)", hint: "Gravar", icon: <Mic className="h-4 w-4" />, run: () => onNavigate("preflight") },
      { id: "meetings", group: "Navegação", label: "Reuniões", icon: <FolderClock className="h-4 w-4" />, run: () => onNavigate("meetings") },
      { id: "actions", group: "Navegação", label: "Ações abertas", icon: <CheckSquare className="h-4 w-4" />, run: () => onNavigate("actions") },
      { id: "ask", group: "Navegação", label: "Perguntar à base", icon: <Sparkles className="h-4 w-4" />, run: () => onNavigate("ask") },
      { id: "people", group: "Navegação", label: "Pessoas & Perfis de voz", icon: <Users className="h-4 w-4" />, run: () => onNavigate("people") },
      { id: "activity", group: "Navegação", label: "Atividade, Fila & Custos", icon: <Activity className="h-4 w-4" />, run: () => onNavigate("activity") },
      { id: "settings", group: "Navegação", label: "Configurações", icon: <Settings className="h-4 w-4" />, run: () => onNavigate("settings") },
      { id: "theme", group: "Aparência", label: "Alternar tema (Claro / Escuro / Sistema)", icon: <Moon className="h-4 w-4" />, run: onCycleTheme },
    ];
    const meetingItems: CommandItem[] = meetings.slice(0, 12).map((m) => ({
      id: `m-${m.id}`,
      group: "Reuniões recentes",
      label: m.title,
      hint: formatDuration(m.duration_ms),
      icon: <FolderClock className="h-4 w-4" />,
      run: () => onOpenMeeting(m.id),
    }));
    const all = [...base, ...meetingItems];
    const q = query.trim().toLowerCase();
    if (!q) return all.slice(0, 14);
    return all.filter((item) => item.label.toLowerCase().includes(q) || item.group.toLowerCase().includes(q));
  }, [meetings, onCycleTheme, onNavigate, onOpenMeeting, query]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setIdx(0);
    }
  }, [open]);

  useEffect(() => {
    setIdx((prev) => Math.min(prev, Math.max(0, items.length - 1)));
  }, [items.length]);

  if (!open) return null;

  const exec = (item: CommandItem | undefined) => {
    if (!item) return;
    item.run();
    onClose();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/45 pt-[14vh] backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl overflow-hidden rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === "Escape") onClose();
          else if (e.key === "ArrowDown") {
            e.preventDefault();
            setIdx((i) => (i + 1) % Math.max(1, items.length));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setIdx((i) => (i - 1 + Math.max(1, items.length)) % Math.max(1, items.length));
          } else if (e.key === "Enter") {
            e.preventDefault();
            exec(items[idx]);
          }
        }}
      >
        <div className="flex items-center gap-2.5 border-b border-[var(--border)] px-4 py-3">
          <Search className="h-4 w-4 text-[var(--text-muted)]" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Digite um comando, página ou nome de reunião…"
            className="w-full bg-transparent text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <kbd className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)]">ESC</kbd>
        </div>

        <div className="max-h-80 overflow-y-auto p-2">
          {items.length === 0 ? (
            <div className="px-4 py-8 text-center text-xs text-[var(--text-muted)]">Nenhum resultado para “{query}”.</div>
          ) : (
            items.map((item, i) => (
              <button
                key={item.id}
                type="button"
                onMouseEnter={() => setIdx(i)}
                onClick={() => exec(item)}
                className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm cursor-pointer ${
                  i === idx ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
                }`}
              >
                <span className="flex items-center gap-2.5 truncate">
                  <span className="text-[var(--text-muted)]">{item.icon}</span>
                  <span className="truncate font-medium">{item.label}</span>
                  <span className="text-[11px] text-[var(--text-muted)]">{item.group}</span>
                </span>
                {item.hint && <span className="text-xs text-[var(--text-muted)] tabular-nums">{item.hint}</span>}
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
