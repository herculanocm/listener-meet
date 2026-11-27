import { useEffect, useState } from "react";
import {
  Disc3,
  Headphones,
  Mic,
  Monitor,
  RefreshCw,
  Sliders,
  Sparkles,
  Square,
  Volume2,
} from "lucide-react";
import { api } from "../api/client";
import type { DeviceSnapshot, PresetItem, RecordingState } from "../api/types";
import { Badge, Button, Card, LevelMeter, Switch } from "../components/Primitives";
import { formatSeconds } from "../lib/format";

export function PreflightPage({
  recording,
  presets,
  onRecordingChange,
  onOpenMeeting,
}: {
  recording: RecordingState;
  presets: PresetItem[];
  onRecordingChange: () => void;
  onOpenMeeting: (id: number) => void;
}) {
  const [devices, setDevices] = useState<DeviceSnapshot>({ mics: [], outputs: [], apps: [], monitors: [] });
  const [micId, setMicId] = useState("follow");
  const [sourceKind, setSourceKind] = useState<"app" | "system">("system");
  const [sourcePid, setSourcePid] = useState<number | null>(null);
  const [sourceExe, setSourceExe] = useState("");
  const [sourceLabel, setSourceLabel] = useState("Sistema inteiro");
  const [title, setTitle] = useState("");
  const [participants, setParticipants] = useState("");
  const [goal, setGoal] = useState("");
  const [glossary, setGlossary] = useState("");
  const [language, setLanguage] = useState("pt-BR");
  const [inRoom, setInRoom] = useState(false);
  const [liveEnabled, setLiveEnabled] = useState(true);
  const [livePartial, setLivePartial] = useState(false);
  const [suggestEnabled, setSuggestEnabled] = useState(true);
  const [recordScreen, setRecordScreen] = useState(false);
  const [monitorKey, setMonitorKey] = useState("");
  const [micTest, setMicTest] = useState<{ rms: number; peak: number; has_signal: boolean } | null>(null);
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const loadDevices = async () => {
    try {
      const d = await api.get<DeviceSnapshot>("/api/devices");
      setDevices(d);
      if (!monitorKey && d.monitors.length > 0) {
        setMonitorKey((d.monitors.find((m) => m.primary) || d.monitors[0]).key);
      }
    } catch {
      // ignora em ambiente sem PortAudio
    }
  };

  useEffect(() => {
    loadDevices();
    const timer = window.setInterval(loadDevices, 2500);
    return () => window.clearInterval(timer);
  }, []);

  const applyPreset = (p: PresetItem) => {
    setMicId(p.mic_device_id || "follow");
    setSourceKind(p.source_kind === "app" ? "app" : "system");
    setSourceExe(p.source_exe || "");
    setSourceLabel(p.source_exe || p.name);
    setInRoom(Boolean(p.is_in_room));
    if (p.live_enabled != null) setLiveEnabled(Boolean(p.live_enabled));
  };

  const runMicTest = async () => {
    setTesting(true);
    setError("");
    try {
      const res = await api.post<{ rms: number; peak: number; has_signal: boolean }>("/api/recording/test-mic", {
        mic_device_id: micId,
        seconds: 1.5,
      });
      setMicTest(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Falha ao testar microfone");
    } finally {
      setTesting(false);
    }
  };

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      await api.post("/api/recording/start", {
        mic_device_id: micId,
        source_kind: sourceKind,
        source_pid: sourcePid,
        source_exe: sourceExe,
        source_label: sourceLabel,
        title,
        participants,
        goal,
        glossary,
        language,
        is_in_room: inRoom,
        live_enabled: liveEnabled,
        live_partial: livePartial,
        suggest_enabled: suggestEnabled,
        screen_monitor: recordScreen ? monitorKey : null,
      });
      onRecordingChange();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível iniciar a gravação");
    } finally {
      setBusy(false);
    }
  };

  if (recording.active) {
    return (
      <div className="mx-auto max-w-3xl space-y-4 p-6">
        <Card
          title="Gravação em andamento"
          subtitle={recording.title || `Reunião #${recording.meeting_id}`}
          action={<Badge tone="danger">Ao vivo · {formatSeconds(recording.elapsed_s)}</Badge>}
        >
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-[var(--border)] bg-[var(--bg-app)] p-3">
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <span className="font-medium text-[var(--text)]">Microfone (você)</span>
                  <Badge tone={recording.muted ? "warning" : "success"}>{recording.muted ? "Mudo" : recording.health?.L || "ok"}</Badge>
                </div>
                <LevelMeter value={recording.levels?.L || 0} height={8} />
              </div>
              <div className="rounded-lg border border-[var(--border)] bg-[var(--bg-app)] p-3">
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <span className="font-medium text-[var(--text)]">Saída ({recording.source_label || "R"})</span>
                  <Badge tone="success">{recording.health?.R || "ok"}</Badge>
                </div>
                <LevelMeter value={recording.levels?.R || 0} height={8} />
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button onClick={() => api.post("/api/recording/pause").then(onRecordingChange)}>
                {recording.paused ? "Retomar" : "Pausar"}
              </Button>
              <Button onClick={() => api.post("/api/recording/mute").then(onRecordingChange)}>
                {recording.muted ? "Desmutar microfone" : "Mudo global"}
              </Button>
              <Button onClick={() => api.post("/api/recording/mark", { note: "Marcador rápido" }).then(onRecordingChange)}>
                Criar marcador ({recording.markers || 0})
              </Button>
              <div className="flex-1" />
              <Button variant="danger" onClick={() => api.post("/api/recording/stop").then(onRecordingChange)}>
                <Square className="h-3.5 w-3.5 fill-current" /> Parar e salvar
              </Button>
            </div>
          </div>
        </Card>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text)]">Antes de gravar</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Escolha o microfone, o app ou saída de áudio e detalhes opcionais para melhorar a transcrição e a ata.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {presets.map((p) => (
            <button
              key={p.id}
              type="button"
              onClick={() => applyPreset(p)}
              className="rounded-full border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)] cursor-pointer"
            >
              {p.name}
            </button>
          ))}
        </div>
      </div>

      {recording.last_summary && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--success-bg)]/60 px-4 py-3 text-sm">
          <div>
            <span className="font-semibold text-[var(--success)]">Gravação salva: </span>
            <span className="text-[var(--text)]">{recording.last_summary.title}</span>
            <span className="ml-2 text-xs text-[var(--text-secondary)]">
              ({formatSeconds(recording.last_summary.duration_ms / 1000)})
            </span>
          </div>
          <Button size="sm" variant="primary" onClick={() => onOpenMeeting(recording.last_summary!.meeting_id)}>
            Abrir reunião
          </Button>
        </div>
      )}

      {error && (
        <div className="rounded-xl bg-[var(--danger-bg)] px-4 py-3 text-xs font-medium text-[var(--danger)]">{error}</div>
      )}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Coluna Áudio */}
        <div className="space-y-5 lg:col-span-7">
          <Card
            title={inRoom ? "Microfone: você e a sala" : "Microfone: você"}
            subtitle="Canal L (16 kHz mono)"
            action={
              <Button size="sm" disabled={testing} onClick={runMicTest}>
                <Mic className="h-3.5 w-3.5" /> {testing ? "Testando…" : "Testar microfone"}
              </Button>
            }
          >
            <div className="space-y-3">
              <select
                value={micId}
                onChange={(e) => setMicId(e.target.value)}
                className="h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
              >
                <option value="follow">Padrão do sistema (acompanha trocas)</option>
                {devices.mics.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name} {m.is_default ? "(padrão)" : ""}
                  </option>
                ))}
              </select>
              <LevelMeter value={micTest?.peak || 0} height={8} />
              {micTest && (
                <p className="text-xs text-[var(--text-muted)]">
                  {micTest.has_signal
                    ? `Sinal detectado (RMS ${micTest.rms.toFixed(3).replace(".", ",")}).`
                    : "Nenhum sinal detectado — verifique se o microfone está mutado."}
                </p>
              )}
            </div>
          </Card>

          <Card
            title="Saída: quem você ouve"
            subtitle="Escolha um app específico tocando agora ou capture o sistema inteiro"
            action={
              <Button size="sm" variant="ghost" onClick={loadDevices}>
                <RefreshCw className="h-3.5 w-3.5" /> Atualizar
              </Button>
            }
          >
            <div className="space-y-2">
              <button
                type="button"
                onClick={() => {
                  setSourceKind("system");
                  setSourcePid(null);
                  setSourceExe("");
                  setSourceLabel("Sistema inteiro");
                }}
                className={`flex w-full items-center justify-between rounded-xl border px-3.5 py-2.5 text-left transition-colors cursor-pointer ${
                  sourceKind === "system"
                    ? "border-[var(--accent)] bg-[var(--bg-selected)]"
                    : "border-[var(--border)] hover:bg-[var(--bg-hover)]"
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Volume2 className="h-4 w-4 text-[var(--accent)]" />
                  <span>
                    <div className="text-sm font-medium">Sistema inteiro</div>
                    <div className="text-xs text-[var(--text-muted)]">Captura todo o áudio da saída padrão</div>
                  </span>
                </span>
                {sourceKind === "system" && <Badge tone="accent">Selecionado</Badge>}
              </button>

              {devices.apps.map((app) => {
                const selected = sourceKind === "app" && sourcePid === app.pid;
                return (
                  <button
                    key={`${app.pid}-${app.exe}`}
                    type="button"
                    onClick={() => {
                      setSourceKind("app");
                      setSourcePid(app.pid);
                      setSourceExe(app.exe);
                      setSourceLabel(app.title || app.exe);
                    }}
                    className={`flex w-full items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5 text-left transition-colors cursor-pointer ${
                      selected
                        ? "border-[var(--accent)] bg-[var(--bg-selected)]"
                        : "border-[var(--border)] hover:bg-[var(--bg-hover)]"
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <Headphones className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                        <span className="truncate text-sm font-medium">{app.exe}</span>
                        {app.is_meeting && <Badge tone="info">Reunião</Badge>}
                      </div>
                      {app.title && <div className="truncate text-xs text-[var(--text-muted)]">{app.title}</div>}
                    </div>
                    <div className="w-24">
                      <LevelMeter value={app.level} height={6} />
                    </div>
                  </button>
                );
              })}

              {devices.apps.length === 0 && (
                <p className="px-1 pt-1 text-xs text-[var(--text-muted)]">
                  Nenhum app emitindo som detectado agora — assim que a chamada começar, ele aparece aqui.
                </p>
              )}
            </div>
          </Card>
        </div>

        {/* Coluna Contexto & Opções */}
        <div className="space-y-5 lg:col-span-5">
          <Card title="Contexto da reunião (opcional)" subtitle="Ajuda o Whisper e a IA nos nomes e jargões">
            <div className="space-y-3">
              <label className="block">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Título</span>
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="Ex.: Alinhamento semanal de produto"
                  className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Participantes esperados</span>
                <input
                  value={participants}
                  onChange={(e) => setParticipants(e.target.value)}
                  placeholder="Ana, Rodrigo, Camila"
                  className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Meu objetivo nesta reunião</span>
                <input
                  value={goal}
                  onChange={(e) => setGoal(e.target.value)}
                  placeholder="Usado pelas sugestões ao vivo"
                  className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
                />
              </label>
              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-xs font-medium text-[var(--text-secondary)]">Idioma</span>
                  <select
                    value={language}
                    onChange={(e) => setLanguage(e.target.value)}
                    className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-sm"
                  >
                    <option value="pt-BR">Português (Brasil)</option>
                    <option value="en">Inglês</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-xs font-medium text-[var(--text-secondary)]">Glossário</span>
                  <input
                    value={glossary}
                    onChange={(e) => setGlossary(e.target.value)}
                    placeholder="Siglas, termos…"
                    className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm"
                  />
                </label>
              </div>
            </div>
          </Card>

          <Card title="Recursos ao vivo & tela" subtitle="Tudo configurável sem reiniciar">
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-3">
                <span className="flex items-center gap-2 text-sm">
                  <Sparkles className="h-4 w-4 text-[var(--accent)]" /> Legenda ao vivo
                </span>
                <Switch checked={liveEnabled} onChange={setLiveEnabled} label="Legenda ao vivo" />
              </div>
              <div className="flex items-center justify-between gap-3">
                <span className="text-sm text-[var(--text-secondary)]">Sugestões ao vivo do que falar</span>
                <Switch checked={suggestEnabled} onChange={setSuggestEnabled} label="Sugestões ao vivo" />
              </div>
              <div className="flex items-center justify-between gap-3">
                <span className="text-sm text-[var(--text-secondary)]">Resumo parcial automático</span>
                <Switch checked={livePartial} onChange={setLivePartial} label="Resumo parcial" />
              </div>
              <div className="flex items-center justify-between gap-3">
                <span className="flex items-center gap-2 text-sm text-[var(--text-secondary)]">
                  <Sliders className="h-4 w-4" /> Sala de reunião presencial
                </span>
                <Switch checked={inRoom} onChange={setInRoom} label="Sala presencial" />
              </div>
              <div className="border-t border-[var(--border)] pt-3">
                <div className="flex items-center justify-between gap-3">
                  <span className="flex items-center gap-2 text-sm font-medium">
                    <Monitor className="h-4 w-4 text-[var(--accent)]" /> Gravar a tela (1 fps)
                  </span>
                  <Switch checked={recordScreen} onChange={setRecordScreen} label="Gravar a tela" />
                </div>
                {recordScreen && (
                  <div className="mt-3 grid grid-cols-2 gap-2">
                    {devices.monitors.length > 0 ? (
                      devices.monitors.map((mon) => (
                        <button
                          key={mon.key}
                          type="button"
                          onClick={() => setMonitorKey(mon.key)}
                          className={`rounded-lg border p-2.5 text-left text-xs cursor-pointer ${
                            monitorKey === mon.key
                              ? "border-[var(--accent)] bg-[var(--bg-selected)]"
                              : "border-[var(--border-strong)]"
                          }`}
                        >
                          <div className="font-medium text-[var(--text)]">{mon.label}</div>
                          <div className="text-[var(--text-muted)] tabular-nums">
                            {mon.width} × {mon.height} {mon.primary ? "· principal" : ""}
                          </div>
                        </button>
                      ))
                    ) : (
                      <p className="col-span-2 text-xs text-[var(--text-muted)]">
                        Monitores físicos disponíveis no Windows 11.
                      </p>
                    )}
                  </div>
                )}
              </div>
            </div>
          </Card>

          <div className="flex justify-end">
            <Button variant="primary" disabled={busy} onClick={start} className="h-11 px-6 text-sm">
              <Disc3 className="h-4 w-4" /> {busy ? "Iniciando…" : "Iniciar gravação"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
