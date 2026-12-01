import { useEffect } from "react";
import { api, onEvent } from "../api/client";
import type { AppStatus, ThemeMode } from "../api/types";
import { applyTheme, readStoredTheme } from "../lib/theme";

let themeRefs = 0;
let stopThemeCleanup: (() => void) | null = null;

function fetchStatusTheme(signal: AbortSignal, onTheme: (mode: ThemeMode) => void): void {
  void api
    .get<AppStatus>("/api/status", { signal })
    .then((st) => {
      if (signal.aborted || !st?.theme) return;
      onTheme(st.theme);
      applyTheme(st.theme);
    })
    .catch(() => {});
}

// Sincroniza tema do /api/status e settings.changed sem fazer fetch com o overlay oculto (F6.3, 1H.5, contrato 10)
function bindOverlayTheme(): () => void {
  let currentMode: ThemeMode = readStoredTheme();
  let pendingFetch = false;
  let ctrl: AbortController | null = null;
  let disposed = false;

  const syncFromStatus = () => {
    if (disposed) return;
    if (document.visibilityState === "hidden") { pendingFetch = true; return; }
    pendingFetch = false;
    ctrl?.abort();
    ctrl = new AbortController();
    fetchStatusTheme(ctrl.signal, (m) => { currentMode = m; });
  };

  const onVisibility = () => { if (document.visibilityState === "visible" && pendingFetch) syncFromStatus(); };
  const onStorage = (ev: StorageEvent) => {
    if (ev.key === "listener.theme") {
      currentMode = readStoredTheme();
      applyTheme(currentMode);
    }
  };
  const mq = typeof window !== "undefined" ? window.matchMedia?.("(prefers-color-scheme: dark)") : null;
  const onSysTheme = () => { if (currentMode === "system") applyTheme("system"); };

  syncFromStatus();
  document.addEventListener("visibilitychange", onVisibility);
  window.addEventListener("storage", onStorage);
  mq?.addEventListener?.("change", onSysTheme);
  const offSettings = onEvent("settings.changed", (d) => {
    if (!Array.isArray(d.keys) || d.keys.includes("ui.theme")) syncFromStatus();
  });
  const offResync = onEvent("resync", syncFromStatus);

  return () => {
    disposed = true;
    ctrl?.abort();
    document.removeEventListener("visibilitychange", onVisibility);
    window.removeEventListener("storage", onStorage);
    mq?.removeEventListener?.("change", onSysTheme);
    offSettings();
    offResync();
  };
}

export function startOverlayThemeSync(): () => void {
  themeRefs += 1;
  if (!stopThemeCleanup) stopThemeCleanup = bindOverlayTheme();

  let released = false;
  return () => {
    if (released) return;
    released = true;
    themeRefs = Math.max(0, themeRefs - 1);
    if (themeRefs === 0 && stopThemeCleanup) {
      stopThemeCleanup();
      stopThemeCleanup = null;
    }
  };
}

export function useOverlayTheme(): void {
  useEffect(() => startOverlayThemeSync(), []);
}
