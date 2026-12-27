import { Sliders } from "lucide-react";
import type { CalendarEventItem, DeviceSnapshot, PreMeetingBriefing, SeriesItem } from "../../api/types";
import { MinutesTemplateSelect } from "../../components/MinutesTemplateSelect";
import { PreMeetingBriefingCard } from "../../components/PreMeetingBriefingCard";
import { Card, Switch } from "../../components/Primitives";
import { PreflightSeriesField } from "../../components/SeriesSelect";
import { MonitorPickerCard } from "../MonitorPickerCard";
import { CalendarTodayStrip } from "./CalendarTodayStrip";
import type { AutoTitleSource } from "./preflightDraft";
import type { PreflightCalendarState } from "./usePreflightCalendar";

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

function TitleField({
  title,
  isAutoTitle = false,
  autoTitleSource = null,
  windowTitleChip = null,
  onChangeTitle,
  onClearAutoTitle,
  onApplyWindowTitle,
}: {
  title: string;
  isAutoTitle?: boolean;
  autoTitleSource?: AutoTitleSource | null;
  windowTitleChip?: string | null;
  onChangeTitle: (v: string) => void;
  onClearAutoTitle?: () => void;
  onApplyWindowTitle?: (v: string) => void;
}) {
  const hintLabel = autoTitleSource === "calendar" ? "Sugerido pela agenda" : "Sugerido pela janela do Teams";
  return (
    <div>
      <label className="block">
        <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Título</span>
        <input value={title} onChange={(e) => onChangeTitle(e.target.value)} placeholder="Ex.: Alinhamento semanal de produto" className={INPUT_CLS} />
      </label>
      {isAutoTitle && (
        <div className="mt-1 flex items-center justify-between gap-2 text-xs leading-4 text-[var(--text-muted)]" data-testid="preflight-auto-title-hint">
          <span>{hintLabel}</span>
          {onClearAutoTitle && (
            <button
              type="button"
              onClick={onClearAutoTitle}
              data-testid="preflight-auto-title-clear"
              className="cursor-pointer font-medium text-[var(--accent)] hover:underline"
            >
              Limpar
            </button>
          )}
        </div>
      )}
      {!isAutoTitle && windowTitleChip && onApplyWindowTitle && (
        <button
          type="button"
          title={windowTitleChip}
          onClick={() => onApplyWindowTitle(windowTitleChip)}
          data-testid="preflight-window-title-chip"
          className="mt-1.5 inline-flex max-w-full cursor-pointer items-center gap-1 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-subtle)] px-2 py-0.5 text-xs leading-4 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
        >
          <span className="truncate">Usar título da janela: «{windowTitleChip}»</span>
        </button>
      )}
    </div>
  );
}

interface ContextCardProps {
  title: string;
  isAutoTitle?: boolean;
  autoTitleSource?: AutoTitleSource | null;
  windowTitleChip?: string | null;
  calendar?: PreflightCalendarState;
  participants: string;
  goal: string;
  language: string;
  minutesTemplate: string;
  series: SeriesItem[];
  seriesId: number | null;
  glossary: string;
  briefing: PreMeetingBriefing | null;
  glossaryBusy: boolean;
  glossaryStatus: string;
  onChangeTitle: (v: string) => void;
  onClearAutoTitle?: () => void;
  onApplyWindowTitle?: (v: string) => void;
  onApplyCalendarEvent?: (ev: CalendarEventItem) => void;
  onChangeParticipants: (v: string) => void;
  onChangeGoal: (v: string) => void;
  onChangeLanguage: (v: string) => void;
  onChangeMinutesTemplate: (v: string) => void;
  onSelectSeries: (id: number | null, createdItem?: SeriesItem) => void;
  onSeriesCreated: () => void;
  onChangeGlossary: (v: string) => void;
}

function ContextCard(props: ContextCardProps) {
  return (
    <Card title="Contexto da reunião (opcional)" subtitle="Ajuda a transcrição e os resumos nos nomes e termos">
      <div className="space-y-3">
        {props.calendar && props.onApplyCalendarEvent && (
          <CalendarTodayStrip
            events={props.calendar.events}
            activeEvent={props.calendar.activeEvent}
            selectedTitle={props.title}
            error={props.calendar.error}
            loading={props.calendar.loading}
            onSelectEvent={props.onApplyCalendarEvent}
            onRefresh={props.calendar.refresh}
          />
        )}
        <PreflightSeriesField
          series={props.series} seriesId={props.seriesId}
          onSelect={props.onSelectSeries} onCreated={props.onSeriesCreated} inputClass={INPUT_CLS}
        />
        <TitleField
          title={props.title}
          isAutoTitle={props.isAutoTitle}
          autoTitleSource={props.autoTitleSource}
          windowTitleChip={props.windowTitleChip}
          onChangeTitle={props.onChangeTitle}
          onClearAutoTitle={props.onClearAutoTitle}
          onApplyWindowTitle={props.onApplyWindowTitle}
        />
        <label className="block">
          <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Participantes esperados</span>
          <input value={props.participants} onChange={(e) => props.onChangeParticipants(e.target.value)} placeholder="Ana, Rodrigo, Camila" className={INPUT_CLS} />
        </label>
        <PreMeetingBriefingCard seriesId={props.seriesId} briefing={props.briefing} onSuggestGoal={props.onChangeGoal} />
        <label className="block">
          <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Meu objetivo nesta reunião</span>
          <input value={props.goal} onChange={(e) => props.onChangeGoal(e.target.value)} placeholder="Opcional: foco ou objetivo desta reunião" className={INPUT_CLS} />
        </label>
        <label className="block">
          <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">Modelo de ata</span>
          <MinutesTemplateSelect
            value={props.minutesTemplate}
            onChange={props.onChangeMinutesTemplate}
            testId="preflight-minutes-template"
            className={INPUT_CLS}
          />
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

interface RecordingOptionsCardProps {
  inRoom: boolean;
  monitors: DeviceSnapshot["monitors"];
  recordScreen: boolean;
  monitorKey: string;
  active: boolean;
  onToggleInRoom: (v: boolean) => void;
  onToggleScreen: (v: boolean) => void;
  onSelectMonitor: (k: string) => void;
}

function RecordingOptionsCard(props: RecordingOptionsCardProps) {
  return (
    <Card title="Opções de gravação e tela" subtitle="Tudo configurável sem reiniciar">
      <div className="space-y-3">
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

// F6.3 (1I.2, 1I.3, U-214): coluna direita do Pré-voo com Contexto e Opções de gravação
export function ContextAndLiveColumn(props: {
  title: string;
  isAutoTitle?: boolean;
  autoTitleSource?: AutoTitleSource | null;
  windowTitleChip?: string | null;
  calendar?: PreflightCalendarState;
  participants: string;
  goal: string;
  language: string;
  minutesTemplate: string;
  series: SeriesItem[];
  seriesId: number | null;
  glossary: string;
  briefing: PreMeetingBriefing | null;
  glossaryBusy: boolean;
  glossaryStatus: string;
  inRoom: boolean;
  monitors: DeviceSnapshot["monitors"];
  recordScreen: boolean;
  monitorKey: string;
  active: boolean;
  onChangeTitle: (v: string) => void;
  onClearAutoTitle?: () => void;
  onApplyWindowTitle?: (v: string) => void;
  onApplyCalendarEvent?: (ev: CalendarEventItem) => void;
  onChangeParticipants: (v: string) => void;
  onChangeGoal: (v: string) => void;
  onChangeLanguage: (v: string) => void;
  onChangeMinutesTemplate: (v: string) => void;
  onSelectSeries: (id: number | null, createdItem?: SeriesItem) => void;
  onSeriesCreated: () => void;
  onChangeGlossary: (v: string) => void;
  onToggleInRoom: (v: boolean) => void;
  onToggleScreen: (v: boolean) => void;
  onSelectMonitor: (k: string) => void;
}) {
  return (
    <div className="min-w-0 space-y-4 lg:col-span-5">
      <ContextCard {...props} />
      <RecordingOptionsCard {...props} />
    </div>
  );
}
