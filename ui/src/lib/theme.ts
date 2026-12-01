import { invokeTauri } from "../api/client";
import type { ThemeMode } from "../api/types";

export const THEME_STORAGE_KEY = "listener.theme";

// Resolve e aplica o tema na casca e no DOM antes/depois da primeira pintura (F6.3, contrato 10)
export function resolveEffectiveTheme(mode: ThemeMode): "light" | "dark" {
  if (mode === "light" || mode === "dark") return mode;
  const prefersDark = typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches;
  return prefersDark ? "dark" : "light";
}

export function readStoredTheme(): ThemeMode {
  try {
    const raw = localStorage.getItem(THEME_STORAGE_KEY);
    if (raw === "light" || raw === "dark" || raw === "system") return raw;
  } catch {
    // armazenamento indisponível
  }
  return "system";
}

export function applyTheme(mode: ThemeMode): void {
  try {
    localStorage.setItem(THEME_STORAGE_KEY, mode);
  } catch {
    // armazenamento indisponível
  }
  const effective = resolveEffectiveTheme(mode);
  document.documentElement.setAttribute("data-theme", effective);
  document.documentElement.style.colorScheme = effective;
  void invokeTauri("set_window_theme", { theme: effective }).catch(() => {});
}
