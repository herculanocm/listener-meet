import { useEffect, useRef } from "react";

// Polling consciente de visibilidade: para quando document.hidden e retoma ao voltar visível (F6.3, contrato 3)
export function usePolling(
  fn: () => void | Promise<void>,
  ms: number,
  options: { enabled: boolean; immediate?: boolean },
): void {
  const fnRef = useRef(fn);
  fnRef.current = fn;

  const { enabled, immediate = false } = options;

  useEffect(() => {
    if (!enabled) return;

    let timer: number | null = null;

    const startTimer = () => {
      if (timer !== null || document.hidden) return;
      timer = window.setInterval(() => {
        if (!document.hidden) void fnRef.current();
      }, ms);
    };

    const stopTimer = () => {
      if (timer === null) return;
      window.clearInterval(timer);
      timer = null;
    };

    const onVisibility = () => {
      if (document.hidden) {
        stopTimer();
      } else {
        void fnRef.current();
        startTimer();
      }
    };

    if (!document.hidden) {
      if (immediate) void fnRef.current();
      startTimer();
    }

    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopTimer();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [enabled, immediate, ms]);
}
