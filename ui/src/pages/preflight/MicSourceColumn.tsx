import { Headphones, Mic, RefreshCw, Volume2 } from "lucide-react";
import type { DeviceSnapshot, MicTestResult } from "../../api/types";
import { Badge, Button, Card, LevelMeter } from "../../components/Primitives";

function MicTestFeedback({ micTest }: { micTest: MicTestResult | null }) {
  if (!micTest) return null;
  const echoClass = micTest.echo?.detected
    ? "bg-[var(--warning-bg)] text-[var(--warning)]"
    : micTest.echo?.status === "ok"
      ? "bg-[var(--success-bg)] text-[var(--success)]"
      : "bg-[var(--bg-subtle)] text-[var(--text-muted)]";

  return (
    <div className="space-y-1 text-xs leading-4">
      <p className="text-[var(--text-muted)]">
        {micTest.has_signal
          ? "Sinal detectado no microfone."
          : "Nenhum sinal detectado — verifique se o microfone está mutado."}
      </p>
      {micTest.echo && <p className={`rounded-[4px] px-2.5 py-1.5 ${echoClass}`}>{micTest.echo.message}</p>}
    </div>
  );
}

function MicConfigCard({
  inRoom,
  micId,
  mics,
  micTest,
  testing,
  onChangeMic,
  onRunMicTest,
}: {
  inRoom: boolean;
  micId: string;
  mics: DeviceSnapshot["mics"];
  micTest: MicTestResult | null;
  testing: boolean;
  onChangeMic: (id: string) => void;
  onRunMicTest: () => void;
}) {
  return (
    <Card
      title={inRoom ? "Microfone: você e a sala" : "Microfone: você"}
      subtitle={inRoom ? "Capta você e quem estiver na mesma sala" : "Capta a sua voz durante a reunião"}
      action={
        <Button size="sm" disabled={testing} onClick={onRunMicTest}>
          <Mic className="h-3.5 w-3.5" /> {testing ? "Testando 3 s…" : "Testar 3 s + eco"}
        </Button>
      }
    >
      <div className="space-y-3">
        <select
          value={micId}
          onChange={(e) => onChangeMic(e.target.value)}
          className="h-8 w-full min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-sm text-[var(--text)]"
        >
          <option value="follow">Padrão do sistema (acompanha trocas)</option>
          {mics.map((m) => (
            <option key={m.id} value={m.id}>{m.name} {m.is_default ? "(padrão)" : ""}</option>
          ))}
        </select>
        <LevelMeter value={micTest?.peak || 0} height={8} />
        <MicTestFeedback micTest={micTest} />
      </div>
    </Card>
  );
}

function AppSourceButton({
  app,
  selected,
  onSelect,
}: {
  app: DeviceSnapshot["apps"][number];
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`flex w-full items-center justify-between gap-3 rounded-[8px] border px-3 py-2.5 text-left transition-colors cursor-pointer ${
        selected ? "border-[var(--accent)] bg-[var(--bg-selected)]" : "border-[var(--stroke-card)] hover:bg-[var(--bg-hover)]"
      }`}
    >
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <Headphones className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
          <span className="truncate text-sm leading-5 font-medium text-[var(--text)]">{app.exe}</span>
          {app.is_meeting && <Badge tone="info">Reunião</Badge>}
        </div>
        {app.title && <div className="truncate text-xs leading-4 text-[var(--text-muted)]">{app.title}</div>}
      </div>
      <div className="w-20 shrink-0 sm:w-24"><LevelMeter value={app.level} height={6} /></div>
    </button>
  );
}

interface AudioOutputCardProps {
  apps: DeviceSnapshot["apps"];
  sourceKind: "app" | "system";
  sourcePid: number | null;
  onSelectSystem: () => void;
  onSelectApp: (app: DeviceSnapshot["apps"][number]) => void;
  onRefresh: () => void;
}

function AudioOutputCard({ apps, sourceKind, sourcePid, onSelectSystem, onSelectApp, onRefresh }: AudioOutputCardProps) {
  return (
    <Card
      title="Saída: quem você ouve"
      subtitle="Escolha um app específico tocando agora ou capture o sistema inteiro"
      action={
        <Button size="sm" variant="ghost" onClick={onRefresh}>
          <RefreshCw className="h-3.5 w-3.5" /> Atualizar
        </Button>
      }
    >
      <div className="space-y-2">
        <button
          type="button"
          onClick={onSelectSystem}
          className={`flex w-full items-center justify-between gap-2 rounded-[8px] border px-3 py-2.5 text-left transition-colors cursor-pointer ${
            sourceKind === "system" ? "border-[var(--accent)] bg-[var(--bg-selected)]" : "border-[var(--stroke-card)] hover:bg-[var(--bg-hover)]"
          }`}
        >
          <span className="flex min-w-0 items-center gap-2.5">
            <Volume2 className="h-4 w-4 shrink-0 text-[var(--accent)]" />
            <span className="min-w-0">
              <div className="text-sm leading-5 font-medium text-[var(--text)]">Sistema inteiro</div>
              <div className="text-xs leading-4 text-[var(--text-muted)]">Captura todo o áudio da saída padrão</div>
            </span>
          </span>
          {sourceKind === "system" && <Badge tone="accent">Selecionado</Badge>}
        </button>

        {apps.map((app) => (
          <AppSourceButton
            key={`${app.pid}-${app.exe}`}
            app={app}
            selected={sourceKind === "app" && sourcePid === app.pid}
            onSelect={() => onSelectApp(app)}
          />
        ))}

        {apps.length === 0 && (
          <p className="px-1 pt-1 text-xs leading-4 text-[var(--text-muted)]">
            Nenhum app emitindo som detectado agora — assim que a chamada começar, ele aparece aqui.
          </p>
        )}
      </div>
    </Card>
  );
}

// F6.3 (1I.3, U-211, U-214): coluna esquerda do Pré-voo sem jargão técnico
export function MicSourceColumn({
  inRoom,
  micId,
  devices,
  micTest,
  testing,
  sourceKind,
  sourcePid,
  onChangeMic,
  onRunMicTest,
  onSelectSystem,
  onSelectApp,
  onRefresh,
}: {
  inRoom: boolean;
  micId: string;
  devices: DeviceSnapshot;
  micTest: MicTestResult | null;
  testing: boolean;
  sourceKind: "app" | "system";
  sourcePid: number | null;
  onChangeMic: (id: string) => void;
  onRunMicTest: () => void;
  onSelectSystem: () => void;
  onSelectApp: (app: DeviceSnapshot["apps"][number]) => void;
  onRefresh: () => void;
}) {
  return (
    <div className="min-w-0 space-y-4 lg:col-span-7">
      <MicConfigCard
        inRoom={inRoom}
        micId={micId}
        mics={devices.mics}
        micTest={micTest}
        testing={testing}
        onChangeMic={onChangeMic}
        onRunMicTest={onRunMicTest}
      />
      <AudioOutputCard
        apps={devices.apps}
        sourceKind={sourceKind}
        sourcePid={sourcePid}
        onSelectSystem={onSelectSystem}
        onSelectApp={onSelectApp}
        onRefresh={onRefresh}
      />
    </div>
  );
}
