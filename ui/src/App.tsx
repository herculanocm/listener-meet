import { useEffect, useState } from "react";
import { parseHashRoute } from "./shell/routes";
import { StandaloneMeeting } from "./shell/StandaloneMeeting";
import { WorkspaceShell } from "./shell/WorkspaceShell";

// Roteador raiz da janela principal e avulsa; overlays ficam no entry próprio (F6.3, 1E.2, contrato 13)
export function App() {
  const [route, setRoute] = useState(() => parseHashRoute());

  useEffect(() => {
    const onHash = () => setRoute(parseHashRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  if (route.kind === "standalone") {
    return <StandaloneMeeting meetingId={route.meetingId} />;
  }

  return <WorkspaceShell route={route} />;
}
