import { useEffect, useState } from "react";
import { Monitor } from "lucide-react";
import { authMediaUrl } from "../api/client";
import type { DeviceSnapshot } from "../api/types";
import { Switch } from "../components/Primitives";

export function MonitorPickerCard({
  monitors,
  recordScreen,
  monitorKey,
  onToggleScreen,
  onSelectMonitor,
}: {
  monitors: DeviceSnapshot["monitors"];
  recordScreen: boolean;
  monitorKey: string;
  onToggleScreen: (on: boolean) => void;
  onSelectMonitor: (key: string) => void;
}) {
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [hidden, setHidden] = useState<Record<string, boolean>>({});
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!recordScreen || monitors.length === 0) return;
    let active = true;
    const refreshUrls = async () => {
      const next: Record<string, string> = {};
      for (const mon of monitors) {
        next[mon.key] = await authMediaUrl(`/api/devices/monitor-preview?key=${encodeURIComponent(mon.key)}&v=${tick}`);
      }
      if (active) setPreviews(next);
    };
    refreshUrls();
    const timer = window.setInterval(() => setTick((v) => v + 1), 2000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [recordScreen, monitors, tick]);

  return (
    <div className="border-t border-[var(--border)] pt-3">
      <div className="flex items-center justify-between gap-3">
        <span className="flex items-center gap-2 text-sm font-medium">
          <Monitor className="h-4 w-4 text-[var(--accent)]" /> Gravar a tela (1 fps)
        </span>
        <Switch checked={recordScreen} onChange={onToggleScreen} label="Gravar a tela" />
      </div>
      {recordScreen && (
        <div className="mt-3 space-y-2.5">
          {monitors.length > 0 ? (
            <div className="grid grid-cols-2 gap-2">
              {monitors.map((mon) => {
                const url = previews[mon.key];
                return (
                  <button
                    key={mon.key}
                    type="button"
                    onClick={() => onSelectMonitor(mon.key)}
                    className={`rounded-lg border p-2 text-left text-xs cursor-pointer ${
                      monitorKey === mon.key ? "border-[var(--accent)] bg-[var(--bg-selected)]" : "border-[var(--border-strong)]"
                    }`}
                  >
                    {url && !hidden[mon.key] && (
                      <img
                        src={url}
                        alt={mon.label}
                        onError={() => setHidden((prev) => ({ ...prev, [mon.key]: true }))}
                        className="mb-1.5 h-16 w-full rounded bg-black/20 object-cover"
                      />
                    )}
                    <div className="truncate font-medium text-[var(--text)]">{mon.label}</div>
                    <div className="text-[var(--text-muted)] tabular-nums">
                      {mon.width} × {mon.height} {mon.primary ? "· principal" : ""}
                    </div>
                  </button>
                );
              })}
            </div>
          ) : (
            <p className="text-xs text-[var(--text-muted)]">Monitores físicos disponíveis no Windows 11.</p>
          )}
          <p className="text-[11px] leading-snug text-[var(--text-muted)]">
            Tudo o que aparecer neste monitor fica gravado, inclusive notificações. A bandeja, os avisos e as sugestões do listener-meet não aparecem.
          </p>
        </div>
      )}
    </div>
  );
}
