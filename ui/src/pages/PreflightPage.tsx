import { useCallback } from "react";
import type { PresetItem, RecordingState, SeriesItem } from "../api/types";
import { InlineError } from "../components/Primitives";
import { ActiveRecordingView } from "./ActiveRecordingView";
import { ContextAndLiveColumn } from "./preflight/ContextAndLiveColumn";
import { MicSourceColumn } from "./preflight/MicSourceColumn";
import { PreflightFooter } from "./preflight/PreflightFooter";
import { PreflightHeader } from "./preflight/PreflightHeader";
import { usePreflightDevices } from "./preflight/usePreflightDevices";
import { usePreflightForm } from "./preflight/usePreflightForm";

function PreflightContent({
  recording,
  presets,
  series,
  onSeriesCreated,
  dev,
  form,
  onOpenMeeting,
}: {
  recording: RecordingState;
  presets: PresetItem[];
  series: SeriesItem[];
  onSeriesCreated: () => void;
  dev: ReturnType<typeof usePreflightDevices>;
  form: ReturnType<typeof usePreflightForm>;
  onOpenMeeting: (id: number) => void;
}) {
  return (
    <div className="flex-1 space-y-4 p-4 sm:p-6">
      <PreflightHeader presets={presets} lastSummary={recording.last_summary} onApplyPreset={form.applyPreset} onOpenMeeting={onOpenMeeting} />
      {dev.devicesError && <InlineError message={dev.devicesError} onRetry={() => void dev.loadDevices()} />}
      {form.actionError && <InlineError message={form.actionError.message} onRetry={form.actionError.retry} />}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <MicSourceColumn
          inRoom={form.inRoom} micId={dev.micId} devices={dev.devices} micTest={form.micTest} testing={form.testing}
          sourceKind={dev.sourceKind} sourcePid={dev.sourcePid} onChangeMic={dev.setMicId}
          onRunMicTest={() => void form.runMicTest()}
          onSelectSystem={() => { dev.setSourceKind("system"); dev.setSourcePid(null); dev.setSourceExe(""); dev.setSourceLabel("Sistema inteiro"); }}
          onSelectApp={(app) => {
            dev.setSourceKind("app"); dev.setSourcePid(app.pid); dev.setSourceExe(app.exe); dev.setSourceLabel(app.title || app.exe);
            form.applyAutoTitle(app.suggested_title || "");
          }}
          onRefresh={() => void dev.loadDevices()}
        />
        <ContextAndLiveColumn
          title={form.title} isAutoTitle={form.isAutoTitle} autoTitleSource={form.titleAutoSource}
          windowTitleChip={form.windowTitleChip} calendar={form.calendar}
          participants={form.participants} goal={form.goal} language={form.language}
          minutesTemplate={form.minutesTemplate} series={series} seriesId={form.seriesId}
          glossary={form.glossary} briefing={form.briefing} glossaryBusy={form.glossaryBusy} glossaryStatus={form.glossaryStatus}
          inRoom={form.inRoom} monitors={dev.devices.monitors} recordScreen={form.recordScreen}
          monitorKey={dev.monitorKey} active={!recording.active}
          onChangeTitle={form.setTitle} onClearAutoTitle={form.clearAutoTitle}
          onApplyWindowTitle={form.applyWindowTitleChip} onApplyCalendarEvent={form.applyCalendarEvent}
          onChangeParticipants={form.setParticipants} onChangeGoal={form.setGoal}
          onChangeLanguage={form.setLanguage} onChangeMinutesTemplate={form.setMinutesTemplate}
          onSelectSeries={form.selectSeries} onSeriesCreated={onSeriesCreated} onChangeGlossary={form.setGlossary}
          onToggleInRoom={form.setInRoom}
          onToggleScreen={form.setRecordScreen} onSelectMonitor={dev.setMonitorKey}
        />
      </div>
    </div>
  );
}

// F6.3 (1I.1–1I.3, D-128, D-129): fachada fina do Pré-voo preservando props exportados
export function PreflightPage({
  recording,
  presets,
  series = [],
  onSeriesCreated = () => {},
  sourceHint,
  onConsumeHint,
  onRecordingChange,
  onOpenMeeting,
}: {
  recording: RecordingState;
  presets: PresetItem[];
  series?: SeriesItem[];
  onSeriesCreated?: () => void;
  sourceHint?: { exe: string; label?: string } | null;
  onConsumeHint?: () => void;
  onRecordingChange: () => void;
  onOpenMeeting: (id: number) => void;
}) {
  const dev = usePreflightDevices({ recordingActive: recording.active, sourceHint, onConsumeHint });
  const applyPresetDevices = useCallback((p: PresetItem) => {
    dev.setMicId(p.mic_device_id || "follow");
    dev.setSourceKind(p.source_kind === "app" ? "app" : "system");
    dev.setSourcePid(null);
    dev.setSourceExe(p.source_exe || "");
    dev.setSourceLabel(p.source_exe || p.name);
  }, [dev.setMicId, dev.setSourceExe, dev.setSourceKind, dev.setSourceLabel, dev.setSourcePid]);

  const form = usePreflightForm({
    micId: dev.micId, sourceKind: dev.sourceKind, sourcePid: dev.sourcePid,
    sourceExe: dev.sourceExe, sourceLabel: dev.sourceLabel, monitorKey: dev.monitorKey,
    calendarActive: !recording.active, apps: dev.devices.apps, series, onRecordingChange, onApplyPresetDevices: applyPresetDevices,
  });

  if (recording.active) {
    return (
      <ActiveRecordingView
        recording={recording} devices={dev.devices}
        onRecordingChange={onRecordingChange} onRefreshDevices={() => void dev.loadDevices()}
      />
    );
  }

  return (
    <div className="flex min-h-full w-full flex-col">
      <PreflightContent
        recording={recording} presets={presets} series={series} onSeriesCreated={onSeriesCreated}
        dev={dev} form={form} onOpenMeeting={onOpenMeeting}
      />
      <PreflightFooter
        sourceLabel={dev.sourceLabel} recordScreen={form.recordScreen}
        busy={form.busy} onStart={() => void form.start()}
      />
    </div>
  );
}
