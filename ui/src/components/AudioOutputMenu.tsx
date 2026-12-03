import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { Check, RefreshCw, Volume2 } from "lucide-react";
import { onEvent } from "../api/client";
import { listAudioOutputs, supportsAudioSinkSelection, type AudioOutputList } from "../lib/audioOutput";

const INITIAL_LIST: AudioOutputList = { supported: supportsAudioSinkSelection(), needsPermission: false, devices: [] };

function useDismissMenu(open: boolean, boxRef: RefObject<HTMLDivElement | null>, onClose: () => void): void {
  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("mousedown", onDocClick);
    window.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDocClick); window.removeEventListener("keydown", onKey); };
  }, [boxRef, onClose, open]);
}

function useOutputMenuDevices(open: boolean) {
  const [list, setList] = useState<AudioOutputList>(INITIAL_LIST);
  const [requesting, setRequesting] = useState(false);

  const requestLabels = useCallback(() => {
    setRequesting(true);
    void listAudioOutputs({ requestPermission: true })
      .then(setList)
      .finally(() => setRequesting(false));
  }, []);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    const load = () => { void listAudioOutputs().then((res) => { if (alive) setList(res); }); };
    load();
    const md = typeof navigator !== "undefined" ? navigator.mediaDevices : undefined;
    md?.addEventListener?.("devicechange", load);
    const offDevices = onEvent("devices.changed", load);
    return () => { alive = false; md?.removeEventListener?.("devicechange", load); offDevices(); };
  }, [open]);

  return { list, requesting, requestLabels };
}

function OutputOption({ label, selected, onClick }: { label: string; selected: boolean; onClick: () => void }) {
  return (
    <button
      type="button" role="menuitemradio" aria-checked={selected} title={label} onClick={onClick}
      className={`flex w-full items-center gap-2 rounded-[4px] px-2 py-1.5 text-left text-xs leading-4 font-medium cursor-pointer ${
        selected ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
      }`}
    >
      <Check className={`h-3.5 w-3.5 shrink-0 ${selected ? "opacity-100" : "opacity-0"}`} aria-hidden="true" />
      <span className="truncate">{label}</span>
    </button>
  );
}

function OutputMenuPopover({
  sinkId, list, requesting, onPickDefault, onPickDevice, onRequestLabels, onRebindClose,
}: {
  sinkId: string; list: AudioOutputList; requesting: boolean;
  onPickDefault: () => void; onPickDevice: (id: string) => void;
  onRequestLabels: () => void; onRebindClose: () => void;
}) {
  return (
    <div
      role="menu"
      className="absolute right-0 bottom-10 z-30 w-64 max-w-[calc(100vw-2rem)] rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] p-1 shadow-[var(--shadow-md)]"
    >
      <div className="px-2 py-1 text-[11px] leading-4 font-medium text-[var(--text-muted)]">
        Saída de áudio do player
      </div>
      <OutputOption label="Padrão do sistema (acompanhar)" selected={sinkId === ""} onClick={onPickDefault} />
      {list.supported && list.devices.map((d) => (
        <OutputOption key={d.deviceId} label={d.label} selected={sinkId === d.deviceId} onClick={() => onPickDevice(d.deviceId)} />
      ))}
      {list.supported && list.needsPermission && (
        <div className="mt-1 border-t border-[var(--border)] pt-1">
          <button
            type="button" role="menuitem" disabled={requesting} onClick={onRequestLabels}
            className="flex w-full items-center gap-2 rounded-[4px] px-2 py-1.5 text-left text-xs leading-4 font-medium text-[var(--accent)] hover:bg-[var(--bg-hover)] cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 shrink-0 ${requesting ? "animate-spin" : ""}`} />
            <span className="truncate">{requesting ? "Carregando fones…" : "Mostrar nomes dos fones"}</span>
          </button>
        </div>
      )}
      {!list.supported && (
        <div className="mt-1 border-t border-[var(--border)] pt-1">
          <button
            type="button" role="menuitem" onClick={onRebindClose}
            className="flex w-full items-center gap-2 rounded-[4px] px-2 py-1.5 text-left text-xs leading-4 font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer"
          >
            <RefreshCw className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate">Reaplicar saída padrão do Windows</span>
          </button>
        </div>
      )}
    </div>
  );
}

// Menu compacto de seleção de saída de áudio do player (padrão do Windows ou fone específico)
export function AudioOutputMenu({
  sinkId, onSelectSink, onRebind,
}: {
  sinkId: string; onSelectSink: (sinkId: string) => void; onRebind: () => void;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const close = useCallback(() => setOpen(false), []);
  useDismissMenu(open, boxRef, close);
  const { list, requesting, requestLabels } = useOutputMenuDevices(open);

  const pickDefault = () => { if (sinkId === "") onRebind(); else onSelectSink(""); setOpen(false); };
  const pickDevice = (id: string) => { onSelectSink(id); setOpen(false); };
  const rebindClose = () => { onRebind(); setOpen(false); };

  return (
    <div ref={boxRef} className="relative shrink-0">
      <button
        type="button" data-testid="player-output-btn" aria-label="Saída de áudio do player"
        aria-haspopup="menu" aria-expanded={open} title="Saída de áudio do player"
        onClick={() => setOpen((v) => !v)}
        className={`inline-flex h-8 w-8 items-center justify-center rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] hover:bg-[var(--bg-hover)] cursor-pointer ${
          sinkId ? "text-[var(--accent)]" : "text-[var(--text-secondary)] hover:text-[var(--text)]"
        }`}
      >
        <Volume2 className="h-4 w-4" />
      </button>
      {open && (
        <OutputMenuPopover
          sinkId={sinkId} list={list} requesting={requesting}
          onPickDefault={pickDefault} onPickDevice={pickDevice}
          onRequestLabels={requestLabels} onRebindClose={rebindClose}
        />
      )}
    </div>
  );
}
