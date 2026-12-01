import { StrictMode, Suspense, lazy, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles/tokens.css";
import { useOverlayTheme } from "./overlays/overlayTheme";

const RecordingIslandOverlay = lazy(() =>
  import("./overlays/RecordingIslandOverlay").then((m) => ({ default: m.RecordingIslandOverlay })),
);
const LiveDrawerOverlay = lazy(() =>
  import("./overlays/LiveDrawerOverlay").then((m) => ({ default: m.LiveDrawerOverlay })),
);
const SystemCardsOverlay = lazy(() =>
  import("./overlays/SystemCardsOverlay").then((m) => ({ default: m.SystemCardsOverlay })),
);

function getOverlayRoute(): string {
  const clean = window.location.hash.replace(/^#/, "").split(/[?&]/)[0];
  return clean.startsWith("/") ? clean : "/";
}

function renderRoute(route: string) {
  if (route === "/overlay/island") return <RecordingIslandOverlay />;
  if (route === "/overlay/drawer") return <LiveDrawerOverlay />;
  if (route === "/overlay/toast") return <SystemCardsOverlay mode="toast" />;
  if (route === "/overlay/call-prompt") return <SystemCardsOverlay mode="call-prompt" />;
  return null;
}

// Entrada enxuta exclusiva das janelas overlay sem importar páginas do Workspace (F6.3, 1H.1, 1H.5, contrato 11)
function OverlayRoot() {
  const [route, setRoute] = useState(getOverlayRoute);
  useOverlayTheme();

  useEffect(() => {
    const onHash = () => setRoute(getOverlayRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  return <Suspense fallback={null}>{renderRoute(route)}</Suspense>;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <OverlayRoot />
  </StrictMode>,
);
