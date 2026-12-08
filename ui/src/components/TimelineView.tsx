import { useMemo, useState } from "react";
import { Flag, ZoomIn, ZoomOut } from "lucide-react";
import type { TimelineData } from "../api/types";
import { formatStamp, speakerColorsByOrder } from "../lib/format";
import { resolveSpeakerColor, roleInDisplayName, speakerIdentityKey } from "../lib/speakerNames";
import { usePlayerTime } from "../pages/meeting/playerTimeStore";
import { Button, EmptyState } from "./Primitives";

function TimelinePlayhead({ durationMs, cursorMs }: { durationMs: number; cursorMs?: number }) {
  const storeMs = usePlayerTime();
  const activeMs = cursorMs ?? storeMs;
  const pct = Math.min(100, Math.max(0, (activeMs / Math.max(1, durationMs)) * 100));
  return <div className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-[var(--accent)]" style={{ left: `${pct}%` }} />;
}

function TimelineZoomToolbar({ zoom, onZoom }: { zoom: number; onZoom: (next: (z: number) => number) => void }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <p className="text-xs leading-4 text-[var(--text-muted)]">Clique em qualquer ponto da faixa para ouvir aquele instante.</p>
      <div className="flex shrink-0 items-center gap-1.5">
        <Button size="sm" variant="ghost" disabled={zoom <= 1} onClick={() => onZoom((z) => Math.max(1, z / 1.5))}>
          <ZoomOut className="h-3.5 w-3.5" />
        </Button>
        <span className="w-10 text-center text-xs leading-4 text-[var(--text-muted)] tabular-nums">
          {zoom.toFixed(1).replace(".", ",")}×
        </span>
        <Button size="sm" variant="ghost" disabled={zoom >= 8} onClick={() => onZoom((z) => Math.min(8, z * 1.5))}>
          <ZoomIn className="h-3.5 w-3.5" />
        </Button>
      </div>
    </div>
  );
}

function TimelineRuler({ durationMs }: { durationMs: number }) {
  const ticks = 8;
  return (
    <div className="mb-2 flex items-center">
      <div className="w-36 shrink-0 text-xs leading-4 font-medium text-[var(--text-muted)]">Falante</div>
      <div className="relative h-5 flex-1 border-b border-[var(--border)]">
        {Array.from({ length: ticks + 1 }, (_, i) => {
          const t = Math.round((durationMs * i) / ticks);
          return (
            <span
              key={i}
              className="absolute top-0 -translate-x-1/2 font-mono text-xs leading-4 text-[var(--text-muted)] tabular-nums"
              style={{ left: `${(i / ticks) * 100}%` }}
            >
              {formatStamp(t)}
            </span>
          );
        })}
      </div>
    </div>
  );
}

function TimelineLaneTrack({
  lane, color, durationMs, markers, cursorMs, onSeek,
}: {
  lane: TimelineData["lanes"][number]; color: string; durationMs: number;
  markers: TimelineData["markers"]; cursorMs?: number; onSeek: (tMs: number) => void;
}) {
  return (
    <div
      className="relative h-7 flex-1 cursor-pointer rounded-[4px] bg-[var(--bg-subtle)]"
      onClick={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        if (rect.width > 0) onSeek(Math.round(Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)) * durationMs));
      }}
    >
      {lane.bars.map((b) => (
        <div
          key={b.segment_id} title={`[${formatStamp(b.t_start_ms)}] ${lane.label}: ${b.text}`}
          onClick={(ev) => { ev.stopPropagation(); onSeek(b.t_start_ms); }}
          className="absolute top-1 bottom-1 rounded-[4px] opacity-90 hover:opacity-100"
          style={{
            left: `${(b.t_start_ms / durationMs) * 100}%`,
            width: `${Math.max(0.4, ((b.t_end_ms - b.t_start_ms) / durationMs) * 100)}%`,
            background: color,
          }}
        />
      ))}
      {markers.map((mk) => (
        <div
          key={mk.id} title={`Marcador [${formatStamp(mk.t_ms)}]: ${mk.note || "sem nota"}`}
          onClick={(ev) => { ev.stopPropagation(); onSeek(Math.max(0, mk.t_ms - 150)); }}
          className="absolute top-0 bottom-0 w-0.5 bg-[var(--warning)]"
          style={{ left: `${(mk.t_ms / durationMs) * 100}%` }}
        />
      ))}
      <TimelinePlayhead durationMs={durationMs} cursorMs={cursorMs} />
    </div>
  );
}

function TimelineLaneRow(props: {
  lane: TimelineData["lanes"][number]; color: string; durationMs: number;
  markers: TimelineData["markers"]; cursorMs?: number; onSeek: (tMs: number) => void;
}) {
  const shownName = props.lane.display_name || props.lane.label;
  const showRole = Boolean(props.lane.role && !roleInDisplayName(shownName, props.lane.role));
  return (
    <div className="flex items-center">
      <div className="w-36 shrink-0 pr-3">
        <div className="flex items-center gap-1.5 truncate text-xs leading-4 font-medium text-[var(--text)]">
          <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: props.color }} />
          <span className="truncate" title={shownName !== props.lane.label ? props.lane.label : undefined}>{shownName}</span>
        </div>
        {showRole && <div className="truncate pl-3.5 text-xs leading-4 text-[var(--text-muted)]">{props.lane.role}</div>}
      </div>
      <TimelineLaneTrack {...props} />
    </div>
  );
}

// Linha do tempo por falante com cores em ordem de fala e playhead isolado (F6.3, 1F.3, U-211, F6.14)
export function TimelineView({
  data, cursorMs, speakerColors, onSeek,
}: {
  data: TimelineData | null; cursorMs?: number; speakerColors?: Map<string, string>; onSeek: (tMs: number) => void;
}) {
  const [zoom, setZoom] = useState(1);
  const colorMap = useMemo(() => {
    if (!data) return new Map<string, string>();
    if (speakerColors && speakerColors.size > 0) return speakerColors;
    return speakerColorsByOrder(data.lanes.map((l) => speakerIdentityKey(l.person_id, l.label)));
  }, [data, speakerColors]);

  if (!data || data.lanes.length === 0) {
    return (
      <EmptyState
        icon={<Flag className="h-5 w-5" />}
        title="Sem falas nesta linha do tempo"
        description="Quando a transcrição terminar, as faixas por falante e os marcadores aparecem aqui."
      />
    );
  }

  const dur = Math.max(1, data.duration_ms);
  return (
    <div className="space-y-3">
      <TimelineZoomToolbar zoom={zoom} onZoom={setZoom} />
      <div className="overflow-x-auto rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-3">
        <div style={{ width: `${zoom * 100}%`, minWidth: "100%" }}>
          <TimelineRuler durationMs={dur} />
          <div className="relative space-y-2">
            {data.lanes.map((lane, idx) => {
              const laneKey = speakerIdentityKey(lane.person_id, lane.label);
              return (
                <TimelineLaneRow
                  key={laneKey} lane={lane}
                  color={resolveSpeakerColor(colorMap, lane.person_id, lane.label, `var(--speaker-${idx % 8})`)}
                  durationMs={dur} markers={data.markers} cursorMs={cursorMs} onSeek={onSeek}
                />
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
