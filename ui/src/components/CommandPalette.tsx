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

interface CommandGroup {
  group: string;
  items: { item: CommandItem; index: number }[];
}

function buildCommandItems(
  meetings: MeetingItem[],
  query: string,
  onNavigate: (s: NavSection) => void,
  onOpenMeeting: (id: number) => void,
  onCycleTheme: () => void,
): CommandItem[] {
  const base: CommandItem[] = [
    { id: "rec", group: "Ações", label: "Nova gravação (Pré-voo)", hint: "Gravar", icon: <Mic className="h-4 w-4" />, run: () => onNavigate("preflight") },
    { id: "meetings", group: "Navegação", label: "Reuniões", icon: <FolderClock className="h-4 w-4" />, run: () => onNavigate("meetings") },
    { id: "actions", group: "Navegação", label: "Ações abertas", icon: <CheckSquare className="h-4 w-4" />, run: () => onNavigate("actions") },
    { id: "ask", group: "Navegação", label: "Perguntar à base", icon: <Sparkles className="h-4 w-4" />, run: () => onNavigate("ask") },
    { id: "people", group: "Navegação", label: "Pessoas & Vozes", icon: <Users className="h-4 w-4" />, run: () => onNavigate("people") },
    { id: "activity", group: "Navegação", label: "Atividade & Custos", icon: <Activity className="h-4 w-4" />, run: () => onNavigate("activity") },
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
}

function groupCommandItems(items: CommandItem[]): CommandGroup[] {
  const byGroup = new Map<string, { item: CommandItem; index: number }[]>();
  items.forEach((item, index) => {
    const list = byGroup.get(item.group) ?? [];
    list.push({ item, index });
    byGroup.set(item.group, list);
  });
  return Array.from(byGroup.entries(), ([group, groupItems]) => ({ group, items: groupItems }));
}

function CommandPaletteList({
  groups,
  query,
  activeIndex,
  onHover,
  onSelect,
}: {
  groups: CommandGroup[];
  query: string;
  activeIndex: number;
  onHover: (index: number) => void;
  onSelect: (item: CommandItem) => void;
}) {
  if (groups.length === 0) {
    return (
      <div className="px-4 py-8 text-center text-xs leading-4 text-[var(--text-muted)]">
        Nenhum resultado para “{query}”.
      </div>
    );
  }
  return (
    <>
      {groups.map((grp) => (
        <div key={grp.group} className="mb-1 last:mb-0">
          <div className="px-3 pt-2 pb-1 text-xs leading-4 font-semibold text-[var(--text-muted)]">{grp.group}</div>
          {grp.items.map(({ item, index }) => (
            <button
              key={item.id}
              type="button"
              onMouseEnter={() => onHover(index)}
              onClick={() => onSelect(item)}
              className={`flex h-9 w-full items-center justify-between rounded-[4px] px-3 text-left text-sm leading-5 cursor-pointer ${
                index === activeIndex
                  ? "bg-[var(--bg-selected)] text-[var(--accent)]"
                  : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
              }`}
            >
              <span className="flex min-w-0 items-center gap-2.5">
                <span className="shrink-0 text-[var(--text-muted)]">{item.icon}</span>
                <span className="truncate font-medium">{item.label}</span>
              </span>
              {item.hint && <span className="shrink-0 pl-3 text-xs leading-4 text-[var(--text-muted)] tabular-nums">{item.hint}</span>}
            </button>
          ))}
        </div>
      ))}
    </>
  );
}

function handlePaletteKey(
  e: React.KeyboardEvent,
  count: number,
  idx: number,
  setIdx: React.Dispatch<React.SetStateAction<number>>,
  onExec: () => void,
  onClose: () => void,
) {
  if (e.key === "Escape") onClose();
  else if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => (i + 1) % Math.max(1, count)); }
  else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => (i - 1 + Math.max(1, count)) % Math.max(1, count)); }
  else if (e.key === "Enter" && count > 0 && idx >= 0) { e.preventDefault(); onExec(); }
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  meetings: MeetingItem[];
  onNavigate: (s: NavSection) => void;
  onOpenMeeting: (id: number) => void;
  onCycleTheme: () => void;
}

// Paleta de comandos com cabeçalhos de grupo e caixa de foco única no campo (F6.3, 1E.4, U-216)
export function CommandPalette({ open, onClose, meetings, onNavigate, onOpenMeeting, onCycleTheme }: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [idx, setIdx] = useState(0);
  const items = useMemo(
    () => buildCommandItems(meetings, query, onNavigate, onOpenMeeting, onCycleTheme),
    [meetings, onCycleTheme, onNavigate, onOpenMeeting, query],
  );
  const groups = useMemo(() => groupCommandItems(items), [items]);

  useEffect(() => { if (open) { setQuery(""); setIdx(0); } }, [open]);
  useEffect(() => { setIdx((prev) => Math.min(prev, Math.max(0, items.length - 1))); }, [items.length]);
  if (!open) return null;

  const exec = (item: CommandItem | undefined) => {
    if (!item) return;
    item.run();
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-[var(--scrim)] pt-[14vh] backdrop-blur-[2px]" onClick={onClose}>
      <div
        role="dialog"
        aria-label="Paleta de comandos"
        className="w-full max-w-xl overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => handlePaletteKey(e, items.length, idx, setIdx, () => exec(items[idx]), onClose)}
      >
        <div className="flex items-center gap-2.5 border-b border-[var(--border)] px-4 py-3 transition-colors focus-within:border-b-[var(--stroke-focus)]">
          <Search className="h-4 w-4 shrink-0 text-[var(--text-muted)]" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Digite um comando, página ou nome de reunião…"
            className="w-full bg-transparent text-sm leading-5 text-[var(--text)] placeholder:text-[var(--text-placeholder)] focus:!outline-none focus-visible:!outline-none"
          />
          <kbd className="rounded-[4px] bg-[var(--bg-subtle)] px-1.5 py-0.5 font-mono text-xs leading-4 text-[var(--text-muted)]">ESC</kbd>
        </div>
        <div className="max-h-80 overflow-y-auto p-2">
          <CommandPaletteList groups={groups} query={query} activeIndex={idx} onHover={setIdx} onSelect={exec} />
        </div>
      </div>
    </div>
  );
}
