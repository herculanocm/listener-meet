import { useState } from "react";
import { Flag, ZoomIn, ZoomOut } from "lucide-react";
import type { TimelineData } from "../api/types";
import { formatStamp, speakerColor } from "../lib/format";
import { Button, EmptyState } from "./Primitives";

export function TimelineView({
  data,
  cursorMs,
  onSeek,
}: {
  data: TimelineData | null;
  cursorMs: number;
  onSeek: (tMs: number) => void;
}) {
  const [zoom, setZoom] = useState(1);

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
  const ticks = 8;
  const cursorPct = Math.min(100, Math.max(0, (cursorMs / dur) * 100));

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-xs text-[var(--text-muted)]">Clique em qualquer ponto da faixa para ouvir aquele instante.</p>
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="ghost" disabled={zoom <= 1} onClick={() => setZoom((z) => Math.max(1, z / 1.5))}>
            <ZoomOut className="h-3.5 w-3.5" />
          </Button>
          <span className="w-10 text-center text-xs text-[var(--text-muted)] tabular-nums">{zoom.toFixed(1).replace(".", ",")}×</span>
          <Button size="sm" variant="ghost" disabled={zoom >= 8} onClick={() => setZoom((z) => Math.min(8, z * 1.5))}>
            <ZoomIn className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-3">
        <div style={{ width: `${zoom * 100}%`, minWidth: "100%" }}>
          {/* Régua */}
          <div className="mb-2 flex items-center">
            <div className="w-36 shrink-0 text-[11px] font-medium text-[var(--text-muted)]">Falante</div>
            <div className="relative h-5 flex-1 border-b border-[var(--border)]">
              {Array.from({ length: ticks + 1 }, (_, i) => {
                const t = Math.round((dur * i) / ticks);
                const left = (i / ticks) * 100;
                return (
                  <span
                    key={i}
                    className="absolute top-0 -translate-x-1/2 font-mono text-[10px] text-[var(--text-muted)] tabular-nums"
                    style={{ left: `${left}%` }}
                  >
                    {formatStamp(t)}
                  </span>
                );
              })}
            </div>
          </div>

          {/* Faixas */}
          <div className="relative space-y-2">
            {data.lanes.map((lane) => {
              const color = speakerColor(lane.label);
              return (
                <div key={lane.label} className="flex items-center">
                  <div className="w-36 shrink-0 pr-3">
                    <div className="flex items-center gap-1.5 truncate text-xs font-medium text-[var(--text)]">
                      <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />
                      <span className="truncate">{lane.label}</span>
                    </div>
                    {lane.role && <div className="truncate pl-3.5 text-[11px] text-[var(--text-muted)]">{lane.role}</div>}
                  </div>
                  <div
                    className="relative h-7 flex-1 cursor-pointer rounded-md bg-[var(--bg-subtle)]/70"
                    onClick={(e) => {
                      const rect = e.currentTarget.getBoundingClientRect();
                      const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
                      onSeek(Math.round(ratio * dur));
                    }}
                  >
                    {lane.bars.map((b) => {
                      const left = (b.t_start_ms / dur) * 100;
                      const width = Math.max(0.4, ((b.t_end_ms - b.t_start_ms) / dur) * 100);
                      return (
                        <div
                          key={b.segment_id}
                          title={`[${formatStamp(b.t_start_ms)}] ${lane.label}: ${b.text}`}
                          onClick={(ev) => {
                            ev.stopPropagation();
                            onSeek(b.t_start_ms);
                          }}
                          className="absolute top-1 bottom-1 rounded-sm opacity-90 hover:opacity-100"
                          style={{ left: `${left}%`, width: `${width}%`, background: color }}
                        />
                      );
                    })}

                    {/* Marcadores */}
                    {data.markers.map((mk) => (
                      <div
                        key={mk.id}
                        title={`Marcador [${formatStamp(mk.t_ms)}]: ${mk.note || "sem nota"}`}
                        onClick={(ev) => {
                          ev.stopPropagation();
                          onSeek(Math.max(0, mk.t_ms - 150));
                        }}
                        className="absolute top-0 bottom-0 w-0.5 bg-[var(--warning)]"
                        style={{ left: `${(mk.t_ms / dur) * 100}%` }}
                      />
                    ))}

                    {/* Playhead */}
                    <div
                      className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-[var(--accent)]"
                      style={{ left: `${cursorPct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
