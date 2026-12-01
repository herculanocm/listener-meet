import { useCallback, useEffect, useRef, useState } from "react";
import { Disc3, Headphones, Mic, RefreshCw, Sliders, Sparkles, Volume2 } from "lucide-react";
import { api } from "../api/client";
import type {
  BriefingResponse,
  DeviceSnapshot,
  GlossarySuggestResponse,
  MicTestResult,
  PreMeetingBriefing,
  PresetItem,
  RecordingState,
} from "../api/types";

function mergeTerms(terms: string[], current: string): string {
  const existing = current
    .split(/[,;\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
  const seen = new Set(existing.map((s) => s.toLowerCase()));
  const out = [...existing];
  for (const term of terms) {
    const clean = term.trim();
    if (clean && !seen.has(clean.toLowerCase())) {
      seen.add(clean.toLowerCase());
      out.push(clean);
    }
  }
  return out.join(", ");
}
import { PreMeetingBriefingCard } from "../components/PreMeetingBriefingCard";
import { Badge, Button, Card, LevelMeter, Switch } from "../components/Primitives";
import { formatSeconds } from "../lib/format";
import { ActiveRecordingView } from "./ActiveRecordingView";
import { MonitorPickerCard } from "./MonitorPickerCard";

export function PreflightPage({
  recording,
  presets,
  sourceHint,
  onConsumeHint,
  onRecordingChange,
  onOpenMeeting,
}: {
  recording: RecordingState;
  presets: PresetItem[];
  sourceHint?: { exe: string; label?: string } | null;
  onConsumeHint?: () => void;
  onRecordingChange: () => void;
  onOpenMeeting: (id: number) => void;
}) {
  const [devices, setDevices] = useState<DeviceSnapshot>({ mics: [], outputs: [], apps: [], monitors: [] });
  const [devicesLoaded, setDevicesLoaded] = useState(false);
  const [micId, setMicId] = useState("follow");
  const [sourceKind, setSourceKind] = useState<"app" | "system">("system");
  const [sourcePid, setSourcePid] = useState<number | null>(null);
  const [sourceExe, setSourceExe] = useState("");
  const [sourceLabel, setSourceLabel] = useState("Sistema inteiro");
  const [title, setTitle] = useState("");
  const [participants, setParticipants] = useState("");
  const [goal, setGoal] = useState("");
  const [glossary, setGlossary] = useState("");
  const [glossaryStatus, setGlossaryStatus] = useState("");
  const [glossaryBusy, setGlossaryBusy] = useState(false);
  const [expectedPeopleIds, setExpectedPeopleIds] = useState<number[]>([]);
  const [glossaryCallIds, setGlossaryCallIds] = useState<number[]>([]);
  const [briefing, setBriefing] = useState<PreMeetingBriefing | null>(null);
  const glossaryRef = useRef(glossary);
  glossaryRef.current = glossary;
  const [language, setLanguage] = useState("pt-BR");
  const [inRoom, setInRoom] = useState(false);
  // F6.3 (D-129): legenda ao vivo desativada por padrão no pré-voo
  const [liveEnabled, setLiveEnabled] = useState(false);
  const [livePartial, setLivePartial] = useState(false);
  const [suggestEnabled, setSuggestEnabled] = useState(true);
  const [recordScreen, setRecordScreen] = useState(false);
  const [monitorKey, setMonitorKey] = useState("");
  const [micTest, setMicTest] = useState<MicTestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // F6.3 (1I.1): sem closure stale de monitorKey; mantém escolha do usuário
  const loadDevices = useCallback(async () => {
    try {
      const d = await api.get<DeviceSnapshot>("/api/devices");
      setDevices(d);
      setDevicesLoaded(true);
      if (d.monitors.length > 0) {
        const fallback = (d.monitors.find((m) => m.primary) || d.monitors[0]).key;
        setMonitorKey((prev) => prev || fallback);
      }
    } catch {
      setDevicesLoaded(true);
    }
  }, []);

  // F6.3 (1I.1): polling de dispositivos apenas fora da gravação e com janela visível
  useEffect(() => {
    if (recording.active) return;
    if (!document.hidden) void loadDevices();
    const timer = window.setInterval(() => {
      if (!document.hidden) void loadDevices();
    }, 2500);
    const onVisibility = () => {
      if (!document.hidden) void loadDevices();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [recording.active, loadDevices]);

  useEffect(() => {
    if (!sourceHint || !devicesLoaded) return;
    const wanted = sourceHint.exe.toLowerCase();
    const match = devices.apps.find((a) => a.exe.toLowerCase() === wanted);
    if (match) {
      setSourceKind("app");
      setSourcePid(match.pid);
      setSourceExe(match.exe);
      setSourceLabel(match.title || match.exe);
    } else if (sourceHint.label) {
      setSourceExe(sourceHint.exe);
      setSourceLabel(sourceHint.label);
    }
    onConsumeHint?.();
  }, [sourceHint, devicesLoaded, devices.apps, onConsumeHint]);

  useEffect(() => {
    const raw = participants.trim();
    if (!raw) {
      setBriefing(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const res = await api.post<BriefingResponse>("/api/recording/briefing", { participants: raw });
        if (!cancelled) setBriefing(res.briefing);
      } catch {
        if (!cancelled) setBriefing(null);
      }
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [participants]);

  useEffect(() => {
    const t = title.trim();
    const p = participants.trim();
    if (!t && !p) {
      setGlossaryStatus("");
      setGlossaryBusy(false);
      setExpectedPeopleIds([]);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setGlossaryBusy(true);
      try {
        const res = await api.post<GlossarySuggestResponse>("/api/recording/glossary", {
          title: t,
          participants: p,
          language,
          glossary: glossaryRef.current,
        });
        if (cancelled) return;
        if (res.terms.length > 0) {
          setGlossary((prev) => mergeTerms(res.terms, prev));
        }
        if (res.call_id != null) {
          setGlossaryCallIds((prev) => (prev.includes(res.call_id!) ? prev : [...prev, res.call_id!]));
        }
        if (res.expected_people_ids.length > 0) {
          setExpectedPeopleIds(res.expected_people_ids);
          api
            .post<BriefingResponse>("/api/recording/briefing", {
              participants: p,
              person_ids: res.expected_people_ids,
            })
            .then((br) => {
              if (!cancelled && br.briefing) setBriefing(br.briefing);
            })
            .catch(() => {});
        }
        if (res.error) {
          setGlossaryStatus(res.error);
        } else {
          const n = res.terms.length;
          const k = res.people.length;
          const peopleNote = k > 0 ? `; ${k} ${k === 1 ? "participante com ficha" : "participantes com ficha"}` : "";
          setGlossaryStatus(`${n} ${n === 1 ? "termo sugerido" : "termos sugeridos"} pela IA${peopleNote}`);
        }
      } catch {
        if (!cancelled) setGlossaryStatus("Glossário indisponível agora.");
      } finally {
        if (!cancelled) setGlossaryBusy(false);
      }
    }, 1500);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [title, participants, language]);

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
      const res = await api.post<MicTestResult>("/api/recording/test-mic", {
        mic_device_id: micId,
        seconds: 3.0,
        source_kind: sourceKind,
        source_pid: sourcePid,
        check_echo: true,
      });
      setMicTest(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Falha ao testar microfone e eco");
    } finally {
      setTesting(false);
    }
  };

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      await api.post("/api/recording/start", {
        mic_device_id: micId, source_kind: sourceKind, source_pid: sourcePid, source_exe: sourceExe,
        source_label: sourceLabel, title, participants, goal, glossary, language,
        expected_people_ids: expectedPeopleIds, glossary_call_ids: glossaryCallIds,
        is_in_room: inRoom, live_enabled: liveEnabled, live_partial: livePartial,
        suggest_enabled: suggestEnabled, screen_monitor: recordScreen ? monitorKey : null,
      });
      onRecordingChange();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível iniciar a gravação");
    } finally {
      setBusy(false);
    }
  };

  if (recording.active) {
    return <ActiveRecordingView recording={recording} devices={devices} onRecordingChange={onRecordingChange} />;
  }

  return (
    <div className="w-full space-y-4 p-4">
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
            <span className="ml-2 text-xs text-[var(--text-secondary)]">({formatSeconds(recording.last_summary.duration_ms / 1000)})</span>
          </div>
          <Button size="sm" variant="primary" onClick={() => onOpenMeeting(recording.last_summary!.meeting_id)}>Abrir reunião</Button>
        </div>
      )}

      {error && <div className="rounded-xl bg-[var(--danger-bg)] px-4 py-3 text-xs font-medium text-[var(--danger)]">{error}</div>}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="space-y-5 lg:col-span-7">
          <Card
            title={inRoom ? "Microfone: você e a sala" : "Microfone: você"}
            subtitle="Canal L (16 kHz mono)"
            action={
              <Button size="sm" disabled={testing} onClick={runMicTest}>
                <Mic className="h-3.5 w-3.5" /> {testing ? "Testando 3 s…" : "Testar 3 s + eco"}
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
                  <option key={m.id} value={m.id}>{m.name} {m.is_default ? "(padrão)" : ""}</option>
                ))}
              </select>
              <LevelMeter value={micTest?.peak || 0} height={8} />
              {micTest && (
                <div className="space-y-1 text-xs">
                  <p className="text-[var(--text-muted)]">
                    {micTest.has_signal
                      ? `Sinal detectado (RMS ${micTest.rms.toFixed(3).replace(".", ",")}).`
                      : "Nenhum sinal detectado — verifique se o microfone está mutado."}
                  </p>
                  {micTest.echo && (
                    <p
                      className={`rounded-md px-2.5 py-1.5 ${
                        micTest.echo.detected
                          ? "bg-[var(--warning-bg)] text-[var(--warning)]"
                          : micTest.echo.status === "ok"
                            ? "bg-[var(--success-bg)] text-[var(--success)]"
                            : "bg-[var(--bg-subtle)] text-[var(--text-muted)]"
                      }`}
                    >
                      {micTest.echo.message}
                    </p>
                  )}
                </div>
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
                onClick={() => { setSourceKind("system"); setSourcePid(null); setSourceExe(""); setSourceLabel("Sistema inteiro"); }}
                className={`flex w-full items-center justify-between rounded-xl border px-3.5 py-2.5 text-left transition-colors cursor-pointer ${
                  sourceKind === "system" ? "border-[var(--accent)] bg-[var(--bg-selected)]" : "border-[var(--border)] hover:bg-[var(--bg-hover)]"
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
                    onClick={() => { setSourceKind("app"); setSourcePid(app.pid); setSourceExe(app.exe); setSourceLabel(app.title || app.exe); }}
                    className={`flex w-full items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5 text-left transition-colors cursor-pointer ${
                      selected ? "border-[var(--accent)] bg-[var(--bg-selected)]" : "border-[var(--border)] hover:bg-[var(--bg-hover)]"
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
                    <div className="w-24"><LevelMeter value={app.level} height={6} /></div>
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

        <div className="space-y-5 lg:col-span-5">
          <Card title="Contexto da reunião (opcional)" subtitle="Ajuda o Whisper e a IA nos nomes e jargões">
            <div className="space-y-3">
              <label className="block">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Título</span>
                <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Ex.: Alinhamento semanal de produto"
                       className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm" />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Participantes esperados</span>
                <input value={participants} onChange={(e) => setParticipants(e.target.value)} placeholder="Ana, Rodrigo, Camila"
                       className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm" />
              </label>
              <PreMeetingBriefingCard briefing={briefing} onSuggestGoal={(text) => setGoal(text)} />
              <label className="block">
                <span className="text-xs font-medium text-[var(--text-secondary)]">Meu objetivo nesta reunião</span>
                <input value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="Usado pelas sugestões ao vivo"
                       className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm" />
              </label>
              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-xs font-medium text-[var(--text-secondary)]">Idioma</span>
                  <select value={language} onChange={(e) => setLanguage(e.target.value)}
                          className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-sm">
                    <option value="pt-BR">Português (Brasil)</option>
                    <option value="en">Inglês</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-xs font-medium text-[var(--text-secondary)]">Glossário</span>
                  <input value={glossary} onChange={(e) => setGlossary(e.target.value)} placeholder="Siglas, termos…"
                         className="mt-1 h-9 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-3 text-sm" />
                </label>
              </div>
              {(glossaryBusy || glossaryStatus) && (
                <p className="m-0 text-[11px] text-[var(--text-muted)]">
                  {glossaryBusy ? "Pedindo termos prováveis à IA…" : glossaryStatus}
                </p>
              )}
            </div>
          </Card>

          <Card title="Recursos ao vivo & tela" subtitle="Tudo configurável sem reiniciar">
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-3">
                <span className="flex items-center gap-2 text-sm"><Sparkles className="h-4 w-4 text-[var(--accent)]" /> Legenda ao vivo</span>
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
                <span className="flex items-center gap-2 text-sm text-[var(--text-secondary)]"><Sliders className="h-4 w-4" /> Sala de reunião presencial</span>
                <Switch checked={inRoom} onChange={setInRoom} label="Sala presencial" />
              </div>
              <MonitorPickerCard
                monitors={devices.monitors}
                recordScreen={recordScreen}
                monitorKey={monitorKey}
                onToggleScreen={setRecordScreen}
                onSelectMonitor={setMonitorKey}
              />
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
