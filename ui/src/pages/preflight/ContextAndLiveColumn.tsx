import { Sliders, Sparkles } from "lucide-react";
import type { DeviceSnapshot, PreMeetingBriefing } from "../../api/types";
import { PreMeetingBriefingCard } from "../../components/PreMeetingBriefingCard";
import { Card, Switch } from "../../components/Primitives";
import { MonitorPickerCard } from "../MonitorPickerCard";

const INPUT_CLS =
  "mt-1 h-8 w-full min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 text-sm text-[var(--text)]";

function LanguageGlossaryRow({
  language,
  glossary,
  onChangeLanguage,
  onChangeGlossary,
}: {
  language: string;
  glossary: string;
  onChangeLanguage: (v: string) => void;
  onChangeGlossary: (v: string) => void;
}) {
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <label className="block min-w-0">
        <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Idioma</span>
        <select value={language} onChange={(e) => onChangeLanguage(e.target.value)} className={INPUT_CLS}>
          <option value="pt-BR">Português (Brasil)</option>
          <option value="en">Inglês</option>
        </select>
      </label>
      <label className="block min-w-0">
        <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Glossário</span>
        <input value={glossary} onChange={(e) => onChangeGlossary(e.target.value)} placeholder="Siglas, termos…" className={INPUT_CLS} />
      </label>
    </div>
  );
}

function ContextCard(props: {
  title: string;
  participants: string;
  goal: string;
  language: string;
  glossary: string;
  briefing: PreMeetingBriefing | null;
  glossaryBusy: boolean;
  glossaryStatus: string;
  onChangeTitle: (v: string) => void;
  onChangeParticipants: (v: string) => void;
  onChangeGoal: (v: string) => void;
  onChangeLanguage: (v: string) => void;
  onChangeGlossary: (v: string) => void;
}) {
  return (
    <Card title="Contexto da reunião (opcional)" subtitle="Ajuda a transcrição e os resumos nos nomes e termos">
      <div className="space-y-3">
        <label className="block">
          <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Título</span>
          <input value={props.title} onChange={(e) => props.onChangeTitle(e.target.value)} placeholder="Ex.: Alinhamento semanal de produto" className={INPUT_CLS} />
        </label>
        <label className="block">
          <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Participantes esperados</span>
          <input value={props.participants} onChange={(e) => props.onChangeParticipants(e.target.value)} placeholder="Ana, Rodrigo, Camila" className={INPUT_CLS} />
        </label>
        <PreMeetingBriefingCard briefing={props.briefing} onSuggestGoal={props.onChangeGoal} />
        <label className="block">
          <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Meu objetivo nesta reunião</span>
          <input value={props.goal} onChange={(e) => props.onChangeGoal(e.target.value)} placeholder="Usado pelas sugestões ao vivo" className={INPUT_CLS} />
        </label>
        <LanguageGlossaryRow
          language={props.language}
          glossary={props.glossary}
          onChangeLanguage={props.onChangeLanguage}
          onChangeGlossary={props.onChangeGlossary}
        />
        {(props.glossaryBusy || props.glossaryStatus) && (
          <p className="m-0 text-xs leading-4 text-[var(--text-muted)]">
            {props.glossaryBusy ? "Pedindo termos prováveis à IA…" : props.glossaryStatus}
          </p>
        )}
      </div>
    </Card>
  );
}

interface LiveFeaturesCardProps {
  liveEnabled: boolean;
  suggestEnabled: boolean;
  livePartial: boolean;
  inRoom: boolean;
  monitors: DeviceSnapshot["monitors"];
  recordScreen: boolean;
  monitorKey: string;
  active: boolean;
  onToggleLive: (v: boolean) => void;
  onToggleSuggest: (v: boolean) => void;
  onTogglePartial: (v: boolean) => void;
  onToggleInRoom: (v: boolean) => void;
  onToggleScreen: (v: boolean) => void;
  onSelectMonitor: (k: string) => void;
}

function LiveFeaturesCard(props: LiveFeaturesCardProps) {
  return (
    <Card title="Recursos ao vivo e tela" subtitle="Tudo configurável sem reiniciar">
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-3">
          <span className="flex items-center gap-2 text-sm leading-5 text-[var(--text)]">
            <Sparkles className="h-4 w-4 shrink-0 text-[var(--accent)]" /> Legenda ao vivo
          </span>
          <Switch checked={props.liveEnabled} onChange={props.onToggleLive} label="Legenda ao vivo" />
        </div>
        <div className="flex items-center justify-between gap-3">
          <span className="text-sm leading-5 text-[var(--text-secondary)]">Sugestões ao vivo do que falar</span>
          <Switch checked={props.suggestEnabled} onChange={props.onToggleSuggest} label="Sugestões ao vivo" />
        </div>
        <div className="flex items-center justify-between gap-3">
          <span className="text-sm leading-5 text-[var(--text-secondary)]">Resumo parcial automático</span>
          <Switch checked={props.livePartial} onChange={props.onTogglePartial} label="Resumo parcial" />
        </div>
        <div className="flex items-center justify-between gap-3">
          <span className="flex items-center gap-2 text-sm leading-5 text-[var(--text-secondary)]">
            <Sliders className="h-4 w-4 shrink-0" /> Sala de reunião presencial
          </span>
          <Switch checked={props.inRoom} onChange={props.onToggleInRoom} label="Sala presencial" />
        </div>
        <MonitorPickerCard
          monitors={props.monitors}
          recordScreen={props.recordScreen}
          monitorKey={props.monitorKey}
          active={props.active}
          onToggleScreen={props.onToggleScreen}
          onSelectMonitor={props.onSelectMonitor}
        />
      </div>
    </Card>
  );
}

// F6.3 (1I.2, 1I.3, U-214): coluna direita do Pré-voo com Contexto e Recursos ao vivo
export function ContextAndLiveColumn(props: {
  title: string;
  participants: string;
  goal: string;
  language: string;
  glossary: string;
  briefing: PreMeetingBriefing | null;
  glossaryBusy: boolean;
  glossaryStatus: string;
  liveEnabled: boolean;
  suggestEnabled: boolean;
  livePartial: boolean;
  inRoom: boolean;
  monitors: DeviceSnapshot["monitors"];
  recordScreen: boolean;
  monitorKey: string;
  active: boolean;
  onChangeTitle: (v: string) => void;
  onChangeParticipants: (v: string) => void;
  onChangeGoal: (v: string) => void;
  onChangeLanguage: (v: string) => void;
  onChangeGlossary: (v: string) => void;
  onToggleLive: (v: boolean) => void;
  onToggleSuggest: (v: boolean) => void;
  onTogglePartial: (v: boolean) => void;
  onToggleInRoom: (v: boolean) => void;
  onToggleScreen: (v: boolean) => void;
  onSelectMonitor: (k: string) => void;
}) {
  return (
    <div className="min-w-0 space-y-4 lg:col-span-5">
      <ContextCard {...props} />
      <LiveFeaturesCard {...props} />
    </div>
  );
}
