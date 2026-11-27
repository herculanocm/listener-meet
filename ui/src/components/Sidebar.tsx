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

interface SidebarProps {
  section: NavSection;
  onSelect: (s: NavSection) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  onOpenCommand: () => void;
  recording: RecordingState;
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

export function Sidebar({
  section,
  onSelect,
  collapsed,
  onToggleCollapse,
  onOpenCommand,
  recording,
  queue,
  overdueActions,
  theme,
  onCycleTheme,
}: SidebarProps) {
  return (
    <aside
      className={`flex shrink-0 flex-col border-r border-[var(--border)] bg-[var(--bg-sidebar)] backdrop-blur-xl transition-[width] duration-150 ${
        collapsed ? "w-16" : "w-60"
      }`}
    >
      {/* Topo / Marca */}
      <div className="flex h-13 items-center justify-between px-3">
        <div className="flex items-center gap-2.5 overflow-hidden">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--accent)] text-[var(--on-accent)] shadow-xs">
            <Disc3 className="h-4.5 w-4.5" />
          </div>
          {!collapsed && (
            <div className="truncate">
              <div className="text-sm font-semibold tracking-tight text-[var(--text)]">listener-meet</div>
              <div className="text-[11px] text-[var(--text-muted)]">Workspace local</div>
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={onToggleCollapse}
          className="flex h-7 w-7 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer"
          title={collapsed ? "Expandir barra lateral" : "Recolher barra lateral"}
        >
          {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </button>
      </div>

      {/* CTA + Nova gravação + Busca Ctrl+K */}
      <div className="space-y-2 px-2.5 pb-3">
        <button
          type="button"
          onClick={() => onSelect("preflight")}
          className={`flex w-full items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors cursor-pointer ${
            recording.active
              ? "bg-[var(--danger)] text-white"
              : "bg-[var(--accent)] text-[var(--on-accent)] hover:bg-[var(--accent-hover)] shadow-xs"
          }`}
          title="Nova gravação"
        >
          {recording.active ? (
            <>
              <span className="rec-dot h-2 w-2 rounded-full bg-white" />
              {!collapsed && <span className="tabular-nums">Gravando · {formatSeconds(recording.elapsed_s)}</span>}
            </>
          ) : (
            <>
              <Plus className="h-4 w-4 shrink-0" />
              {!collapsed && <span>Nova gravação</span>}
            </>
          )}
        </button>

        <button
          type="button"
          onClick={onOpenCommand}
          className="flex w-full items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--text-muted)] hover:border-[var(--border-strong)] hover:text-[var(--text)] cursor-pointer"
          title="Abrir paleta de comandos (Ctrl+K)"
        >
          <span className="flex items-center gap-2 truncate">
            <Command className="h-3.5 w-3.5 shrink-0" />
            {!collapsed && <span>Ir para ou buscar…</span>}
          </span>
          {!collapsed && (
            <kbd className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 font-mono text-[10px]">Ctrl+K</kbd>
          )}
        </button>
      </div>

      {/* Navegação principal */}
      <nav className="flex-1 space-y-0.5 px-2.5" aria-label="Navegação principal">
        {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
          const active = section === id;
          const badge =
            id === "actions" && overdueActions > 0
              ? { text: String(overdueActions), tone: "bg-[var(--danger-bg)] text-[var(--danger)]" }
              : id === "activity" && queue.active_count > 0
                ? { text: String(queue.active_count), tone: "bg-[var(--info-bg)] text-[var(--info)]" }
                : null;
          return (
            <button
              key={id}
              type="button"
              onClick={() => onSelect(id)}
              title={label}
              className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-sm transition-colors cursor-pointer ${
                active
                  ? "bg-[var(--bg-selected)] font-medium text-[var(--accent)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
              }`}
            >
              <span className="flex items-center gap-2.5 truncate">
                <Icon className="h-4 w-4 shrink-0" />
                {!collapsed && <span className="truncate">{label}</span>}
              </span>
              {!collapsed && badge && (
                <span className={`rounded-full px-1.5 py-0.2 text-[11px] font-semibold tabular-nums ${badge.tone}`}>
                  {badge.text}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Rodapé: estado da fila + Configurações + Tema */}
      <div className="border-t border-[var(--border)] p-2.5 space-y-1">
        {!collapsed && (queue.active_count > 0 || queue.index_active_count > 0) && (
          <button
            type="button"
            onClick={() => onSelect("activity")}
            className="flex w-full items-center justify-between rounded-lg bg-[var(--info-bg)] px-2.5 py-1.5 text-xs text-[var(--info)] cursor-pointer"
          >
            <span className="truncate font-medium">
              {queue.active_count > 0 ? `${queue.active_count} na fila` : `Indexando ${queue.index_active_count}`}
            </span>
            <Activity className="h-3.5 w-3.5 shrink-0" />
          </button>
        )}

        <div className={`flex items-center ${collapsed ? "flex-col gap-1" : "justify-between gap-1"}`}>
          <button
            type="button"
            onClick={() => onSelect("settings")}
            title="Configurações"
            className={`flex flex-1 items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors cursor-pointer ${
              section === "settings"
                ? "bg-[var(--bg-selected)] font-medium text-[var(--accent)]"
                : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
            }`}
          >
            <Settings className="h-4 w-4 shrink-0" />
            {!collapsed && <span>Configurações</span>}
          </button>

          <button
            type="button"
            onClick={onCycleTheme}
            title={`Tema: ${theme === "system" ? "Sistema" : theme === "dark" ? "Escuro" : "Claro"}`}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer"
          >
            {theme === "dark" ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
          </button>
        </div>
      </div>
    </aside>
  );
}
