import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/tokens.css";
import { App } from "./App";
import { applyTheme, readStoredTheme } from "./lib/theme";

// Aplica tema salvo na primeira pintura e sincroniza a casca Tauri (F6.3, 1E.3, contrato 10)
applyTheme(readStoredTheme());

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
