import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, Disc3, RefreshCw } from "lucide-react";
import { api, invokeTauri, setManualConnection, subscribeEvents } from "./api/client";
import type {
  AppStatus,
  MeetingItem,
  NavSection,
  PendingCallInfo,
  PersonItem,
  PresetItem,
  QueueSnapshot,
  RecordingState,
  RecordingSummary,
  SettingsBundle,
  ThemeMode,
} from "./api/types";
import { CommandPalette } from "./components/CommandPalette";
import { PostRecordingCard } from "./components/PostRecordingCard";
import { Button } from "./components/Primitives";
import { Sidebar } from "./components/Sidebar";
import { applyTheme } from "./lib/format";
import { LiveDrawerOverlay } from "./overlays/LiveDrawerOverlay";
import { RecordingIslandOverlay } from "./overlays/RecordingIslandOverlay";
import { SystemCardsOverlay } from "./overlays/SystemCardsOverlay";
import { ActionsPage } from "./pages/ActionsPage";
import { ActivityPage } from "./pages/ActivityPage";
import { AskBasePage } from "./pages/AskBasePage";
import { MeetingDetailView } from "./pages/MeetingDetailView";
import { MeetingsPage } from "./pages/MeetingsPage";
import { OnboardingPage } from "./pages/OnboardingPage";
import { PeoplePage } from "./pages/PeoplePage";
import { PreflightPage } from "./pages/PreflightPage";
import { SettingsPage } from "./pages/SettingsPage";

function getHashRoute(): string {
  const clean = window.location.hash.replace(/^#/, "").split("?")[0];
  return clean.startsWith("/") ? clean : "/";
}

export function App() {
  const [route, setRoute] = useState(getHashRoute);

  useEffect(() => {
    const onHash = () => setRoute(getHashRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  if (route === "/overlay/island") return <RecordingIslandOverlay />;
  if (route === "/overlay/drawer") return <LiveDrawerOverlay />;
  if (route === "/overlay/toast") return <SystemCardsOverlay mode="toast" />;
  if (route === "/overlay/call-prompt") return <SystemCardsOverlay mode="call-prompt" />;

  const standaloneMatch = route.match(/^\/meeting\/(\d+)$/);
  if (standaloneMatch) {
    return <StandaloneMeeting meetingId={Number(standaloneMatch[1])} />;
  }

  return <WorkspaceShell />;
}

function StandaloneMeeting({ meetingId }: { meetingId: number }) {
  const [people, setPeople] = useState<PersonItem[]>([]);
  const [rate, setRate] = useState(1);

  useEffect(() => {
    api.get<{ people: PersonItem[] }>("/api/people").then((r) => setPeople(r.people)).catch(() => {});
    api.get<AppStatus>("/api/status").then((st) => {
      applyTheme(st.theme);
      setRate(st.playback_rate || 1);
    }).catch(() => {});
  }, []);

  return (
    <div className="h-full">
      <MeetingDetailView
        meetingId={meetingId}
        people={people}
        playbackRate={rate}
        onChangeRate={(r) => {
          setRate(r);
          api.patch("/api/settings", { settings: { "ui.playback_rate": String(r) } }).catch(() => {});
        }}
        onBack={() => window.close()}
        onDeleted={() => window.close()}
      />
    </div>
  );
}

function WorkspaceShell() {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [connectErr, setConnectErr] = useState("");
  const [manualUrl, setManualUrl] = useState("http://127.0.0.1:8765");
  const [manualToken, setManualToken] = useState("");
  const [section, setSection] = useState<NavSection>("meetings");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [meetings, setMeetings] = useState<MeetingItem[]>([]);
  const [people, setPeople] = useState<PersonItem[]>([]);
  const [presets, setPresets] = useState<PresetItem[]>([]);
  const [overdueActions, setOverdueActions] = useState(0);
  const [selectedMeeting, setSelectedMeeting] = useState<{ id: number | null; seekMs: number | null }>({ id: null, seekMs: null });
  const [theme, setTheme] = useState<ThemeMode>("system");
  const [playbackRate, setPlaybackRate] = useState(1);
  const [preflightHint, setPreflightHint] = useState<{ exe: string; label?: string } | null>(null);
  const [postSummary, setPostSummary] = useState<RecordingSummary | null>(null);
  const wasActiveRef = useRef(false);

  const syncOverlays = useCallback((rec: RecordingState) => {
    void invokeTauri("set_tray_state", { state: rec.state || "idle" }).catch(() => {});
    if (rec.active && !wasActiveRef.current) {
      wasActiveRef.current = true;
      setPostSummary(null);
      void invokeTauri("sync_recording_overlays", {
        active: true,
        showDrawer: Boolean(rec.live_enabled && rec.caption_tray !== false),
        state: rec.state,
      }).catch(() => {});
    } else if (!rec.active && wasActiveRef.current) {
      wasActiveRef.current = false;
      void invokeTauri("sync_recording_overlays", { active: false, showDrawer: false, state: "idle" }).catch(() => {});
    }
  }, []);

  const loadWorkspace = useCallback(async () => {
    try {
      const st = await api.get<AppStatus>("/api/status");
      setStatus(st);
      syncOverlays(st.recording);
      setConnectErr("");
      setTheme(st.theme);
      applyTheme(st.theme);
      setPlaybackRate(st.playback_rate || 1);
      if (!st.first_run) {
        const [mRes, pRes, aRes, sRes] = await Promise.all([
          api.get<{ meetings: MeetingItem[] }>("/api/meetings"),
          api.get<{ people: PersonItem[] }>("/api/people"),
          api.get<{ overdue_count: number }>("/api/actions"),
          api.get<SettingsBundle>("/api/settings"),
        ]);
        setMeetings(mRes.meetings);
        setPeople(pRes.people);
        setOverdueActions(aRes.overdue_count);
        setPresets(sRes.presets);
      }
    } catch (e) {
      setConnectErr(e instanceof Error ? e.message : "Serviço local inacessível");
    }
  }, [syncOverlays]);

  useEffect(() => {
    loadWorkspace();
  }, [loadWorkspace]);

  useEffect(() => {
    const onNavigate = (ev: Event) => {
      const detail = (ev as CustomEvent<{ section?: NavSection; meetingId?: number | null }>).detail;
      if (!detail) return;
      if (detail.meetingId != null) {
        setSelectedMeeting({ id: detail.meetingId, seekMs: null });
        setSection("meetings");
      } else if (detail.section) {
        setSection(detail.section);
        if (detail.section !== "meetings") setSelectedMeeting({ id: null, seekMs: null });
      }
    };
    window.addEventListener("listener:navigate", onNavigate);
    return () => window.removeEventListener("listener:navigate", onNavigate);
  }, []);

  // Atalho global Ctrl+K (U-197) e escuta de tema do sistema
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen((v) => !v);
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
  }, [theme]);

  // Eventos SSE em tempo real
  useEffect(() => {
    if (!status) return;
    let unsub: (() => void) | null = null;
    subscribeEvents((name, data) => {
      if (name === "recording.state") {
        const rec = data as unknown as RecordingState;
        syncOverlays(rec);
        setStatus((prev) => (prev ? { ...prev, recording: rec } : prev));
      } else if (name === "recording.tick") {
        const patch = data as Partial<RecordingState>;
        setStatus((prev) => {
          if (!prev) return prev;
          const cur = prev.recording;
          const nextSec = Math.floor(patch.elapsed_s ?? cur.elapsed_s ?? 0);
          const prevSec = Math.floor(cur.elapsed_s ?? 0);
          const changed =
            !cur.active ||
            nextSec !== prevSec ||
            patch.paused !== cur.paused ||
            patch.muted !== cur.muted ||
            patch.markers !== cur.markers;
          if (!changed) return prev;
          return { ...prev, recording: { ...cur, ...patch, active: true } };
        });
      } else if (name === "recording.stopped") {
        const summary = data as unknown as RecordingSummary;
        setPostSummary(summary);
        void invokeTauri("show_overlay", { label: "toast" }).catch(() => {});
        loadWorkspace();
      } else if (name === "meetings.changed" || name === "queue.changed") {
        loadWorkspace();
      } else if (name === "call.detected") {
        setStatus((prev) => (prev ? { ...prev, pending_call: data as unknown as PendingCallInfo } : prev));
        void invokeTauri("show_overlay", { label: "call-prompt" }).catch(() => {});
      } else if (name === "call.dismissed") {
        setStatus((prev) => {
          if (!prev?.pending_call) return prev;
          if (data.exe && prev.pending_call.exe !== data.exe) return prev;
          return { ...prev, pending_call: null };
        });
        void invokeTauri("hide_overlay", { label: "call-prompt" }).catch(() => {});
      } else if (name === "hotkey.action") {
        const action = String(data.action || "");
        if (action === "start") {
          if (data.source_exe) {
            setPreflightHint({ exe: String(data.source_exe), label: data.source_label ? String(data.source_label) : undefined });
          }
          setSelectedMeeting({ id: null, seekMs: null });
          setSection("preflight");
          void invokeTauri("focus_main", { section: "preflight" }).catch(() => {});
        } else if (action === "history") {
          setSelectedMeeting({ id: null, seekMs: null });
          setSection("meetings");
          void invokeTauri("focus_main", { section: "meetings" }).catch(() => {});
        } else if ((action === "suggest" || action === "suggest_screen") && data.open_drawer) {
          void invokeTauri("show_overlay", { label: "drawer" }).catch(() => {});
        }
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => unsub?.();
  }, [Boolean(status), loadWorkspace, syncOverlays]);

  const cycleTheme = async () => {
    const next: ThemeMode = theme === "system" ? "dark" : theme === "dark" ? "light" : "system";
    setTheme(next);
    applyTheme(next);
    await api.patch("/api/settings", { settings: { "ui.theme": next } }).catch(() => {});
  };

  const changeRate = async (r: number) => {
    setPlaybackRate(r);
    await api.patch("/api/settings", { settings: { "ui.playback_rate": String(r) } }).catch(() => {});
  };

  const openMeeting = (id: number | null, seekMs: number | null = null) => {
    setSelectedMeeting({ id, seekMs });
    setSection("meetings");
  };

  if (connectErr && !status) {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <div className="w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-6 shadow-[var(--shadow-md)] space-y-4">
          <div className="flex items-center gap-2.5 text-[var(--danger)]">
            <AlertCircle className="h-5 w-5" />
            <h1 className="text-base font-semibold">Conectando ao core Python…</h1>
          </div>
          <p className="text-xs text-[var(--text-muted)]">
            {connectErr}. Inicie o serviço com <code className="font-mono">python -m listener --service --open-browser</code> ou informe o endereço e o token da sessão:
          </p>
          <div className="space-y-2">
            <input
              value={manualUrl}
              onChange={(e) => setManualUrl(e.target.value)}
              placeholder="http://127.0.0.1:..."
              className="h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 font-mono text-xs"
            />
            <input
              value={manualToken}
              onChange={(e) => setManualToken(e.target.value)}
              placeholder="Token Bearer da sessão"
              className="h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 font-mono text-xs"
            />
          </div>
          <Button
            variant="primary"
            className="w-full justify-center"
            onClick={() => {
              setManualConnection(manualUrl, manualToken);
              loadWorkspace();
            }}
          >
            <RefreshCw className="h-4 w-4" /> Conectar
          </Button>
        </div>
      </div>
    );
  }

  if (!status) {
    return <div className="flex h-full items-center justify-center text-sm text-[var(--text-muted)]">Iniciando listener-meet…</div>;
  }

  if (status.first_run) {
    return <OnboardingPage onDone={loadWorkspace} />;
  }

  const refreshQueue = () => {
    api.get<QueueSnapshot>("/api/queue").then((q) => {
      setStatus((prev) => (prev ? { ...prev, queue: q } : prev));
    });
  };

  return (
    <div className="flex h-full overflow-hidden bg-[var(--bg-app)]">
      <Sidebar
        section={section}
        onSelect={(s) => {
          setSection(s);
          if (s !== "meetings") setSelectedMeeting({ id: null, seekMs: null });
        }}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        onOpenCommand={() => setCommandOpen(true)}
        recording={status.recording}
        queue={status.queue}
        overdueActions={overdueActions}
        theme={theme}
        onCycleTheme={cycleTheme}
      />

      <main className="min-w-0 flex-1 overflow-y-auto">
        {status.pending_call && !status.recording.active && (
          <div className="mx-6 mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-strong)] bg-[var(--accent-soft)]/50 px-4 py-2.5 text-xs">
            <div className="flex items-center gap-2.5">
              <Disc3 className="h-4 w-4 text-[var(--accent)]" />
              <span>
                <strong>Reunião detectada no {status.pending_call.label}</strong> — áudio ativo há {status.pending_call.seconds} s sem gravação.
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                size="sm"
                variant="ghost"
                onClick={() => api.post("/api/calls/ignore-app", { exe: status.pending_call!.exe }).catch(() => {})}
              >
                Não avisar para {status.pending_call.off_label}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => api.post("/api/calls/dismiss", { exe: status.pending_call!.exe }).catch(() => {})}
              >
                Agora não
              </Button>
              <Button
                size="sm"
                variant="primary"
                onClick={() => api.post("/api/calls/record", { exe: status.pending_call!.exe, via: "aviso" }).catch(() => {})}
              >
                Gravar agora
              </Button>
            </div>
          </div>
        )}
        {section === "preflight" && (
          <PreflightPage
            recording={status.recording}
            presets={presets}
            sourceHint={preflightHint}
            onConsumeHint={() => setPreflightHint(null)}
            onRecordingChange={loadWorkspace}
            onOpenMeeting={(id) => openMeeting(id)}
          />
        )}
        {section === "meetings" && (
          <MeetingsPage
            meetings={meetings}
            people={people}
            selectedId={selectedMeeting.id}
            initialSeekMs={selectedMeeting.seekMs}
            playbackRate={playbackRate}
            onChangeRate={changeRate}
            onSelectMeeting={(id, seekMs) => openMeeting(id, seekMs ?? null)}
            onNewRecording={() => setSection("preflight")}
            onRefresh={loadWorkspace}
          />
        )}
        {section === "actions" && (
          <ActionsPage
            people={people}
            onOpenMeeting={(id, seekMs) => openMeeting(id, seekMs ?? null)}
            onChanged={loadWorkspace}
          />
        )}
        {section === "ask" && <AskBasePage onOpenMeeting={(id, seekMs) => openMeeting(id, seekMs ?? null)} />}
        {section === "people" && (
          <PeoplePage people={people} meetings={meetings} onChanged={loadWorkspace} onOpenMeeting={(id) => openMeeting(id)} />
        )}
        {section === "activity" && (
          <ActivityPage queue={status.queue} onOpenMeeting={(id) => openMeeting(id)} onRefresh={refreshQueue} />
        )}
        {section === "settings" && <SettingsPage onThemeChange={setTheme} />}
      </main>

      <CommandPalette
        open={commandOpen}
        onClose={() => setCommandOpen(false)}
        meetings={meetings}
        onNavigate={(s) => {
          setSection(s);
          if (s !== "meetings") setSelectedMeeting({ id: null, seekMs: null });
        }}
        onOpenMeeting={(id) => openMeeting(id)}
        onCycleTheme={cycleTheme}
      />

      {postSummary && (
        <div className="fixed bottom-4 right-4 z-40 w-[376px] max-w-[calc(100vw-2rem)]">
          <PostRecordingCard
            summary={postSummary}
            onDismiss={() => setPostSummary(null)}
            onOpen={(id) => {
              openMeeting(id);
              setPostSummary(null);
            }}
          />
        </div>
      )}
    </div>
  );
}
