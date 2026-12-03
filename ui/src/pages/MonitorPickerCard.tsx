import { useCallback, useEffect, useRef, useState } from "react";
import { Monitor } from "lucide-react";
import { authMediaUrl } from "../api/client";
import type { DeviceSnapshot } from "../api/types";
import { Switch } from "../components/Primitives";
import { usePolling } from "../lib/usePolling";

type MonitorItem = DeviceSnapshot["monitors"][number];

// Atualiza prévias apenas com Pré-voo visível, !document.hidden e sem gravação (F6.3, 1I.2)
function useMonitorPreviews(monitors: MonitorItem[], enabled: boolean): {
  previews: Record<string, string>;
  hidden: Record<string, boolean>;
  hidePreview: (key: string) => void;
} {
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [hidden, setHidden] = useState<Record<string, boolean>>({});
  const tickRef = useRef(0);
  const mountedRef = useRef(true);
  const monitorsRef = useRef(monitors);
  monitorsRef.current = monitors;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const refreshUrls = useCallback(async () => {
    const list = monitorsRef.current;
    if (!enabled || document.hidden || list.length === 0) return;
    const v = ++tickRef.current;
    const next: Record<string, string> = {};
    try {
      for (const mon of list) {
        next[mon.key] = await authMediaUrl(`/api/devices/monitor-preview?key=${encodeURIComponent(mon.key)}&v=${v}`);
      }
      if (mountedRef.current && !document.hidden) setPreviews(next);
    } catch {
      // polling passivo de prévia: erro transitório de conexão não bloqueia o Pré-voo
    }
  }, [enabled]);

  usePolling(refreshUrls, 2000, { enabled, immediate: true });

  const monitorKeys = monitors.map((m) => m.key).join("|");
  useEffect(() => {
    if (enabled && !document.hidden && monitorsRef.current.length > 0) {
      void refreshUrls();
    }
  }, [enabled, monitorKeys, refreshUrls]);

  const hidePreview = useCallback((key: string) => {
    setHidden((prev) => ({ ...prev, [key]: true }));
  }, []);

  return { previews, hidden, hidePreview };
}

function MonitorOptionButton({
  mon,
  selected,
  previewUrl,
  hidePreview,
  onSelect,
  onImgError,
}: {
  mon: MonitorItem;
  selected: boolean;
  previewUrl?: string;
  hidePreview: boolean;
  onSelect: () => void;
  onImgError: () => void;
}) {
  return (
    <button
      type="button"
      data-monitor-key={mon.key}
      aria-pressed={selected}
      onClick={onSelect}
      className={`min-w-0 rounded-[8px] border p-2 text-left text-xs leading-4 transition-colors cursor-pointer ${
        selected ? "border-[var(--accent)] bg-[var(--bg-selected)]" : "border-[var(--stroke-control)] hover:bg-[var(--bg-hover)]"
      }`}
    >
      {previewUrl && !hidePreview && (
        <img
          src={previewUrl}
          alt={mon.label}
          onError={onImgError}
          className="mb-1.5 h-16 w-full rounded-[4px] bg-[var(--bg-subtle)] object-cover"
        />
      )}
      <div className="truncate font-medium text-[var(--text)]">{mon.label}</div>
      <div className="text-[var(--text-muted)] tabular-nums">
        {mon.width} × {mon.height} {mon.primary ? "· principal" : ""}
      </div>
    </button>
  );
}

interface MonitorPickerCardProps {
  monitors: DeviceSnapshot["monitors"];
  recordScreen: boolean;
  monitorKey: string;
  onToggleScreen: (on: boolean) => void;
  onSelectMonitor: (key: string) => void;
  active?: boolean;
}

export function MonitorPickerCard({
  monitors, recordScreen, monitorKey, onToggleScreen, onSelectMonitor, active = true,
}: MonitorPickerCardProps) {
  const previewEnabled = active && recordScreen && monitors.length > 0;
  const { previews, hidden, hidePreview } = useMonitorPreviews(monitors, previewEnabled);

  return (
    <div className="border-t border-[var(--border)] pt-3">
      <div className="flex items-center justify-between gap-3">
        <span className="flex items-center gap-2 text-sm leading-5 font-medium text-[var(--text)]">
          <Monitor className="h-4 w-4 shrink-0 text-[var(--accent)]" /> Gravar a tela
        </span>
        <Switch checked={recordScreen} onChange={onToggleScreen} label="Gravar a tela" />
      </div>
      {recordScreen && (
        <div className="mt-3 space-y-2.5">
          {monitors.length > 0 ? (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {monitors.map((mon) => (
                <MonitorOptionButton
                  key={mon.key}
                  mon={mon}
                  selected={monitorKey === mon.key}
                  previewUrl={previews[mon.key]}
                  hidePreview={Boolean(hidden[mon.key])}
                  onSelect={() => onSelectMonitor(mon.key)}
                  onImgError={() => hidePreview(mon.key)}
                />
              ))}
            </div>
          ) : (
            <p className="text-xs leading-4 text-[var(--text-muted)]">Monitores físicos disponíveis no Windows 11.</p>
          )}
          <p className="text-xs leading-4 text-[var(--text-muted)]">
            Tudo o que aparecer neste monitor fica gravado, inclusive notificações. A bandeja, os avisos e as sugestões do listener-meet não aparecem.
          </p>
        </div>
      )}
    </div>
  );
}
