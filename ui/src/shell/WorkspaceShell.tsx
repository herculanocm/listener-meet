import React, { Profiler, useCallback, useEffect, useState } from "react";
import { Disc3 } from "lucide-react";
import { api, invokeTauri, isTauriShell } from "../api/client";
import type { NavSection, PendingCallInfo, ThemeMode } from "../api/types";
import { CommandPalette } from "../components/CommandPalette";
import { PostRecordingCard } from "../components/PostRecordingCard";
import { Button, InlineError } from "../components/Primitives";
import { ReconnectingBanner } from "../components/ReconnectingBanner";
import { Sidebar } from "../components/Sidebar";
import { UiToastHost } from "../components/UiToastHost";
import { pushErrorToast } from "../lib/actionError";
import { applyTheme } from "../lib/theme";
import { ActionsPage } from "../pages/ActionsPage";
import { ActivityPage } from "../pages/ActivityPage";
import { AskBasePage } from "../pages/AskBasePage";
import { MeetingsPage } from "../pages/MeetingsPage";
import { OnboardingPage } from "../pages/OnboardingPage";
import { PeoplePage } from "../pages/PeoplePage";
import { PreflightPage } from "../pages/PreflightPage";
import { SettingsPage } from "../pages/SettingsPage";
import { useRecording } from "../state/recording";
import { ConnectScreen } from "./ConnectScreen";
import { navigateHash, type AppRoute } from "./routes";
import { useWorkspaceData } from "./useWorkspaceData";

type WorkspaceRoute = Extract<AppRoute, { kind: "workspace" }>;

function useResponsiveSidebar(initialCollapsed: boolean | undefined) {
  const [manualCollapsed, setManualCollapsed] = useState(Boolean(initialCollapsed));
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && window.innerWidth < 900);
  const [narrowOverride, setNarrowOverride] = useState<boolean | null>(null);

  useEffect(() => {
    if (initialCollapsed !== undefined) setManualCollapsed(initialCollapsed);
  }, [initialCollapsed]);

  useEffect(() => {
    const mq = window.matchMedia?.("(max-width: 899px)");
    const sync = (matches: boolean) => {
      setNarrow(matches);
      setNarrowOverride(null);
    };
    if (!mq) return;
    sync(mq.matches);
    const onChange = (ev: MediaQueryListEvent) => sync(ev.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const persistCollapsed = useCallback((next: boolean, prev: boolean) => {
    setManualCollapsed(next);
    void api.patch("/api/settings", { settings: { "ui.sidebar_collapsed": String(next) } }).catch((err) => {
      setManualCollapsed(prev);
      pushErrorToast("salvar o estado da barra lateral", err, () => persistCollapsed(next, prev));
    });
  }, []);

  const toggle = useCallback(() => {
    if (narrow) { setNarrowOverride((prev) => !(prev ?? true)); return; }
    persistCollapsed(!manualCollapsed, manualCollapsed);
  }, [manualCollapsed, narrow, persistCollapsed]);

  return { collapsed: narrow ? (narrowOverride ?? true) : manualCollapsed, toggle };
}

function useShellEffects(
  theme: ThemeMode,
  onToggleCommand: () => void,
  onNavigate: (section: NavSection, meetingId: number | null) => void,
) {
  // Sinaliza main_ready após 2 quadros para exibir a janela já pintada no tema (F6.3, contrato 10)
  useEffect(() => {
    let raf1 = 0;
    let raf2 = 0;
    raf1 = window.requestAnimationFrame(() => {
      raf2 = window.requestAnimationFrame(() => {
        void invokeTauri("main_ready").catch(() => {});
      });
    });
    return () => {
      window.cancelAnimationFrame(raf1);
      window.cancelAnimationFrame(raf2);
    };
  }, []);

  useEffect(() => {
    const onListenerNavigate = (ev: Event) => {
      const detail = (ev as CustomEvent<{ section?: NavSection; meetingId?: number | null }>).detail;
      if (!detail) return;
      if (detail.meetingId != null) onNavigate("meetings", detail.meetingId);
      else if (detail.section) onNavigate(detail.section, null);
    };
    window.addEventListener("listener:navigate", onListenerNavigate);
    return () => window.removeEventListener("listener:navigate", onListenerNavigate);
  }, [onNavigate]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        onToggleCommand();
      }
    };
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    const onSys = () => {
      if (theme === "system") applyTheme("system");
    };
    window.addEventListener("keydown", onKey);
    mq?.addEventListener?.("change", onSys);
    return () => {
      window.removeEventListener("keydown", onKey);
      mq?.removeEventListener?.("change", onSys);
    };
  }, [theme, onToggleCommand]);
}

function PendingCallBanner({ pendingCall }: { pendingCall: PendingCallInfo | null }) {
  const recordingActive = useRecording((s) => s.active);
  if (!pendingCall || recordingActive) return null;

  const runCallAction = (path: string, body: Record<string, unknown>, label: string) => {
    void api.post(path, body).catch((err) => {
      pushErrorToast(label, err, () => runCallAction(path, body, label));
    });
  };

  return (
    <div className="mx-6 mt-4 flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--accent-soft)] px-4 py-2.5 text-xs leading-4 text-[var(--text)]">
      <div className="flex items-center gap-2.5">
        <Disc3 className="h-4 w-4 shrink-0 text-[var(--accent)]" />
        <span>
          <strong>Reunião detectada no {pendingCall.label}</strong> — áudio ativo há {pendingCall.seconds} s sem gravação.
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" onClick={() => runCallAction("/api/calls/ignore-app", { exe: pendingCall.exe }, "ignorar avisos deste app")}>
          Não avisar para {pendingCall.off_label}
        </Button>
        <Button size="sm" variant="ghost" onClick={() => runCallAction("/api/calls/dismiss", { exe: pendingCall.exe }, "dispensar o aviso de reunião")}>
          Agora não
        </Button>
        <Button size="sm" variant="primary" onClick={() => runCallAction("/api/calls/record", { exe: pendingCall.exe, via: "aviso" }, "abrir a gravação")}>
          Gravar agora
        </Button>
      </div>
    </div>
  );
}

// Isola leitura completa do store de gravação no Pré-voo para evitar re-render nas outras páginas (0B.4)
function PreflightSection({
  data,
  onOpenMeeting,
}: {
  data: ReturnType<typeof useWorkspaceData>;
  onOpenMeeting: (id: number) => void;
}) {
  const recording = useRecording();
  return (
    <PreflightPage
      recording={recording}
      presets={data.presets}
      series={data.series}
      onSeriesCreated={data.refreshSeries}
      sourceHint={data.preflightHint}
      onConsumeHint={() => data.setPreflightHint(null)}
      onRecordingChange={data.refreshRecording}
      onOpenMeeting={onOpenMeeting}
    />
  );
}

function ActivePageView({
  section,
  meetingId,
  seekMs,
  data,
  onSelectSection,
  onOpenMeeting,
}: {
  section: NavSection;
  meetingId: number | null;
  seekMs: number | null;
  data: ReturnType<typeof useWorkspaceData>;
  onSelectSection: (s: NavSection) => void;
  onOpenMeeting: (id: number | null, seek?: number | null) => void;
}) {
  if (section === "preflight") return <PreflightSection data={data} onOpenMeeting={(id) => onOpenMeeting(id)} />;
  if (section === "meetings") {
    return (
      <MeetingsPage
        meetings={data.meetings}
        people={data.people}
        series={data.series}
        selectedId={meetingId}
        initialSeekMs={seekMs}
        playbackRate={data.playbackRate}
        onChangeRate={data.changeRate}
        onSelectMeeting={onOpenMeeting}
        onNewRecording={() => onSelectSection("preflight")}
        onRefresh={data.refreshMeetings}
      />
    );
  }
  if (section === "actions") {
    return (
      <ActionsPage
        people={data.people} series={data.series}
        onOpenMeeting={(id, s) => onOpenMeeting(id, s ?? null)} onChanged={data.refreshActions}
      />
    );
  }
  if (section === "ask") {
    return <AskBasePage series={data.series} people={data.people} onOpenMeeting={(id, s) => onOpenMeeting(id, s ?? null)} />;
  }
  if (section === "people") {
    return <PeoplePage people={data.people} meetings={data.meetings} onChanged={data.refreshPeople} onOpenMeeting={(id) => onOpenMeeting(id)} />;
  }
  if (section === "activity") {
    return <ActivityPage queue={data.queue} onOpenMeeting={(id) => onOpenMeeting(id)} onRefresh={data.refreshQueue} />;
  }
  return <SettingsPage onThemeChange={data.setTheme} />;
}

interface ShellLayoutProps {
  route: WorkspaceRoute;
  seekState: { meetingId: number | null; seekMs: number | null };
  data: ReturnType<typeof useWorkspaceData>;
  sidebar: { collapsed: boolean; toggle: () => void };
  commandOpen: boolean;
  onSetCommandOpen: (open: boolean) => void;
  onSelectSection: (s: NavSection) => void;
  onOpenMeeting: (id: number | null, seekMs?: number | null) => void;
  onPageRender?: React.ProfilerOnRenderCallback;
}

function WorkspaceShellLayout({
  route, seekState, data, sidebar, commandOpen,
  onSetCommandOpen, onSelectSection, onOpenMeeting, onPageRender,
}: ShellLayoutProps) {
  const section = route.section;
  const err = data.sectionError[section as keyof typeof data.sectionError] ?? null;
  const seekMs = route.meetingId != null && seekState.meetingId === route.meetingId ? seekState.seekMs : null;
  const pageNode = (
    <ActivePageView
      section={section} meetingId={route.meetingId} seekMs={seekMs}
      data={data} onSelectSection={onSelectSection} onOpenMeeting={onOpenMeeting}
    />
  );

  return (
    <div className="flex h-full overflow-hidden">
      <Sidebar
        section={section} onSelect={onSelectSection} collapsed={sidebar.collapsed}
        onToggleCollapse={sidebar.toggle} onOpenCommand={() => onSetCommandOpen(true)}
        queue={data.queue} overdueActions={data.overdueActions} theme={data.theme} onCycleTheme={data.cycleTheme}
      />
      <main className="min-w-0 flex-1 overflow-y-auto bg-[var(--bg-layer)]">
        {data.reconnecting && <ReconnectingBanner />}
        <PendingCallBanner pendingCall={data.pendingCall} />
        {err && <div className="px-6 pt-4"><InlineError message={err.message} onRetry={err.retry} /></div>}
        {onPageRender ? <Profiler id="open-page" onRender={onPageRender}>{pageNode}</Profiler> : pageNode}
      </main>
      <CommandPalette
        open={commandOpen} onClose={() => onSetCommandOpen(false)} meetings={data.meetings}
        onNavigate={onSelectSection} onOpenMeeting={(id) => onOpenMeeting(id)} onCycleTheme={data.cycleTheme}
      />
      {data.postSummary && (
        <div className="fixed bottom-4 right-4 z-40 w-[376px] max-w-[calc(100vw-2rem)]">
          <PostRecordingCard
            summary={data.postSummary}
            onDismiss={() => data.setPostSummary(null)}
            onOpen={(id) => { onOpenMeeting(id); data.setPostSummary(null); }}
          />
        </div>
      )}
      <UiToastHost />
    </div>
  );
}

// F6.4 (B1): mantém ConnectScreen montada durante as recargas de 2 s enquanto não houver `status`.
function useLastConnectError(hasStatus: boolean, statusError: Error | null): string | null {
  const [lastError, setLastError] = useState<string | null>(null);
  useEffect(() => {
    if (hasStatus) setLastError(null);
    else if (statusError) setLastError(statusError.message);
  }, [hasStatus, statusError]);
  return statusError?.message ?? lastError;
}

// Shell principal do Workspace com Mica na sidebar, camada opaca e roteamento por URL (F6.3, 1E, F6.5 C)
export function WorkspaceShell({
  route,
  onPageRender,
}: {
  route: WorkspaceRoute;
  onPageRender?: React.ProfilerOnRenderCallback;
}) {
  const [commandOpen, setCommandOpen] = useState(false);
  const [seekState, setSeekState] = useState<{ meetingId: number | null; seekMs: number | null }>({ meetingId: null, seekMs: null });
  const openMeeting = useCallback((id: number | null, seekMs: number | null = null) => {
    setSeekState({ meetingId: id, seekMs });
    navigateHash("meetings", id);
  }, []);
  const selectSection = useCallback((section: NavSection) => {
    setSeekState({ meetingId: null, seekMs: null });
    navigateHash(section, null);
  }, []);
  const handleNavigate = useCallback((section: NavSection, meetingId: number | null) => {
    setSeekState({ meetingId, seekMs: null });
    navigateHash(section, meetingId);
  }, []);

  const data = useWorkspaceData(selectSection);
  const sidebar = useResponsiveSidebar(data.status?.sidebar_collapsed);
  const toggleCommand = useCallback(() => setCommandOpen((v) => !v), []);
  useShellEffects(data.theme, toggleCommand, handleNavigate);
  const connectError = useLastConnectError(Boolean(data.status), data.statusError);

  if (isTauriShell() && data.tauriServiceError) {
    return <ConnectScreen error={data.tauriServiceError} tauriMode onRetry={data.retryTauriConnection} />;
  }
  if (!data.status && connectError) return <ConnectScreen error={connectError} onRetry={data.reloadStatus} />;
  if (!data.status) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--bg-layer)] text-sm leading-5 text-[var(--text-muted)]">
        Iniciando listener-meet…
      </div>
    );
  }
  if (data.status.first_run) return <OnboardingPage onDone={data.reloadStatus} />;

  return (
    <WorkspaceShellLayout
      route={route} seekState={seekState} data={data} sidebar={sidebar} commandOpen={commandOpen}
      onSetCommandOpen={setCommandOpen} onSelectSection={selectSection} onOpenMeeting={openMeeting} onPageRender={onPageRender}
    />
  );
}
