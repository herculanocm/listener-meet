import React from "react";
import {
  Activity,
  CheckSquare,
  Command,
  Disc3,
  FolderClock,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Settings,
  Sparkles,
  Sun,
  Users,
} from "lucide-react";
import type { NavSection, QueueSnapshot, RecordingState, ThemeMode } from "../api/types";
import { formatSeconds } from "../lib/format";
import { useRecording } from "../state/recording";

export interface SidebarProps {
  section: NavSection;
  onSelect: (s: NavSection) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  onOpenCommand: () => void;
  recording?: RecordingState;
  queue: QueueSnapshot;
  overdueActions: number;
  theme: ThemeMode;
  onCycleTheme: () => void;
}

const NAV_ITEMS: { id: NavSection; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: "meetings", label: "Reuniões", icon: FolderClock },
  { id: "actions", label: "Ações abertas", icon: CheckSquare },
  { id: "ask", label: "Perguntar à base", icon: Sparkles },
  { id: "people", label: "Pessoas & Vozes", icon: Users },
  { id: "activity", label: "Atividade & Custos", icon: Activity },
];

function SidebarHeader({ collapsed, onToggleCollapse }: { collapsed: boolean; onToggleCollapse: () => void }) {
  return (
    <div className="flex h-12 items-center justify-between px-3">
      <div className="flex items-center gap-2.5 overflow-hidden">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] bg-[var(--accent)] text-[var(--on-accent)] shadow-[var(--shadow-sm)]">
          <Disc3 className="h-4 w-4" />
        </div>
        {!collapsed && (
          <div className="truncate">
            <div className="text-sm leading-5 font-semibold tracking-tight text-[var(--text)]">listener-meet</div>
            <div className="text-xs leading-4 text-[var(--text-muted)]">Workspace local</div>
          </div>
        )}
      </div>
      <button
        type="button"
        onClick={onToggleCollapse}
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[4px] text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer"
        title={collapsed ? "Expandir barra lateral" : "Recolher barra lateral"}
        aria-label={collapsed ? "Expandir barra lateral" : "Recolher barra lateral"}
      >
        {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
      </button>
    </div>
  );
}

// Relógio isolado no store externo para não re-renderizar a sidebar a cada segundo (F6.3, 0B.4)
function SidebarRecordingClock() {
  const elapsed = useRecording((s) => Math.floor(s.elapsed_s ?? 0));
  return <span className="tabular-nums">Gravando · {formatSeconds(elapsed)}</span>;
}

function SidebarRecordingCta({
  collapsed,
  onSelect,
}: {
  collapsed: boolean;
  onSelect: (s: NavSection) => void;
}) {
  const active = useRecording((s) => s.active);
  return (
    <button
      type="button"
      onClick={() => onSelect("preflight")}
      className={`flex h-10 w-full items-center justify-center gap-2 rounded-[4px] px-3 text-sm leading-5 font-medium transition-colors cursor-pointer ${
        active
          ? "bg-[var(--danger-fill)] text-[var(--on-danger)]"
          : "bg-[var(--accent)] text-[var(--on-accent)] hover:bg-[var(--accent-hover)] shadow-[var(--shadow-sm)]"
      }`}
      title="Nova gravação"
    >
      {active ? (
        <>
          <span className="h-2 w-2 shrink-0 rounded-full bg-[var(--on-danger)]" />
          {!collapsed && <SidebarRecordingClock />}
        </>
      ) : (
        <>
          <Plus className="h-4 w-4 shrink-0" />
          {!collapsed && <span>Nova gravação</span>}
        </>
      )}
    </button>
  );
}

function SidebarNavItem({
  label,
  icon: Icon,
  active,
  collapsed,
  badge,
  onClick,
}: {
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  active: boolean;
  collapsed: boolean;
  badge: { text: string; tone: string; dot: string } | null;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      className={`relative flex h-9 w-full items-center rounded-[4px] px-2.5 text-sm leading-5 transition-colors cursor-pointer ${
        collapsed ? "justify-center" : "justify-between"
      } ${
        active
          ? "bg-[var(--bg-selected)] font-semibold text-[var(--accent)]"
          : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
      }`}
    >
      <span className="flex items-center gap-2.5 truncate">
        <Icon className="h-5 w-5 shrink-0" />
        {!collapsed && <span className="truncate">{label}</span>}
      </span>
      {!collapsed && badge && (
        <span className={`rounded-full px-1.5 py-0.5 text-xs leading-4 font-semibold tabular-nums ${badge.tone}`}>
          {badge.text}
        </span>
      )}
      {collapsed && badge && (
        <span className={`absolute top-1.5 right-2 h-2 w-2 rounded-full ${badge.dot}`} aria-hidden="true" />
      )}
    </button>
  );
}

function SidebarQueueBanner({
  collapsed,
  queue,
  onSelect,
}: {
  collapsed: boolean;
  queue: QueueSnapshot;
  onSelect: (s: NavSection) => void;
}) {
  if (collapsed || (queue.active_count <= 0 && queue.index_active_count <= 0)) return null;
  return (
    <button
      type="button"
      onClick={() => onSelect("activity")}
      className="flex w-full items-center justify-between rounded-[4px] bg-[var(--info-bg)] px-2.5 py-1.5 text-xs leading-4 text-[var(--info)] cursor-pointer"
    >
      <span className="truncate font-medium">
        {queue.active_count > 0 ? `${queue.active_count} na fila` : `Indexando ${queue.index_active_count}`}
      </span>
      <Activity className="h-4 w-4 shrink-0" />
    </button>
  );
}

function SidebarFooter({
  section,
  collapsed,
  queue,
  theme,
  onSelect,
  onCycleTheme,
}: {
  section: NavSection;
  collapsed: boolean;
  queue: QueueSnapshot;
  theme: ThemeMode;
  onSelect: (s: NavSection) => void;
  onCycleTheme: () => void;
}) {
  return (
    <div className="space-y-1 border-t border-[var(--border)] p-2.5">
      <SidebarQueueBanner collapsed={collapsed} queue={queue} onSelect={onSelect} />
      <div className={`flex items-center ${collapsed ? "flex-col gap-1" : "justify-between gap-1"}`}>
        <button
          type="button"
          onClick={() => onSelect("settings")}
          title="Configurações"
          className={`flex h-9 flex-1 items-center gap-2.5 rounded-[4px] px-2.5 text-sm leading-5 transition-colors cursor-pointer ${
            collapsed ? "justify-center" : ""
          } ${
            section === "settings"
              ? "bg-[var(--bg-selected)] font-semibold text-[var(--accent)]"
              : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
          }`}
        >
          <Settings className="h-5 w-5 shrink-0" />
          {!collapsed && <span>Configurações</span>}
        </button>

        <button
          type="button"
          onClick={onCycleTheme}
          title={`Tema: ${theme === "system" ? "Sistema" : theme === "dark" ? "Escuro" : "Claro"}`}
          aria-label="Alternar tema"
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[4px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer"
        >
          {theme === "dark" ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
        </button>
      </div>
    </div>
  );
}

function SidebarNav({
  section,
  collapsed,
  queue,
  overdueActions,
  onSelect,
}: {
  section: NavSection;
  collapsed: boolean;
  queue: QueueSnapshot;
  overdueActions: number;
  onSelect: (s: NavSection) => void;
}) {
  return (
    <nav className="flex-1 space-y-1 px-2.5" aria-label="Navegação principal">
      {NAV_ITEMS.map(({ id, label, icon }) => {
        const badge =
          id === "actions" && overdueActions > 0
            ? { text: String(overdueActions), tone: "bg-[var(--danger-bg)] text-[var(--danger-text)]", dot: "bg-[var(--danger-fill)]" }
            : id === "activity" && queue.active_count > 0
              ? { text: String(queue.active_count), tone: "bg-[var(--info-bg)] text-[var(--info)]", dot: "bg-[var(--info)]" }
              : null;
        return (
          <SidebarNavItem
            key={id}
            label={label}
            icon={icon}
            active={section === id}
            collapsed={collapsed}
            badge={badge}
            onClick={() => onSelect(id)}
          />
        );
      })}
    </nav>
  );
}

// Sidebar sobre Mica com ponto no estado recolhido e CTA isolado (F6.3, 1E.4, U-206, U-209)
export function Sidebar({
  section,
  onSelect,
  collapsed,
  onToggleCollapse,
  onOpenCommand,
  queue,
  overdueActions,
  theme,
  onCycleTheme,
}: SidebarProps) {
  return (
    <aside
      data-collapsed={collapsed ? "true" : "false"}
      className={`flex shrink-0 flex-col border-r border-[var(--border)] bg-[var(--bg-mica)] transition-[width] duration-150 ${
        collapsed ? "w-16" : "w-60"
      }`}
    >
      <SidebarHeader collapsed={collapsed} onToggleCollapse={onToggleCollapse} />
      <div className="space-y-2 px-2.5 pb-3">
        <SidebarRecordingCta collapsed={collapsed} onSelect={onSelect} />
        <button
          type="button"
          onClick={onOpenCommand}
          className={`flex h-8 w-full items-center rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2.5 text-xs leading-4 text-[var(--text-muted)] hover:border-[var(--border-strong)] hover:text-[var(--text)] cursor-pointer ${
            collapsed ? "justify-center" : "justify-between"
          }`}
          title="Abrir paleta de comandos (Ctrl+K)"
        >
          <span className="flex items-center gap-2 truncate">
            <Command className="h-4 w-4 shrink-0" />
            {!collapsed && <span>Ir para ou buscar…</span>}
          </span>
          {!collapsed && <kbd className="rounded-[4px] bg-[var(--bg-subtle)] px-1.5 py-0.5 font-mono text-xs leading-4">Ctrl+K</kbd>}
        </button>
      </div>
      <SidebarNav section={section} collapsed={collapsed} queue={queue} overdueActions={overdueActions} onSelect={onSelect} />
      <SidebarFooter section={section} collapsed={collapsed} queue={queue} theme={theme} onSelect={onSelect} onCycleTheme={onCycleTheme} />
    </aside>
  );
}
