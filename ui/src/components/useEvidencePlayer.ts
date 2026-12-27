import { useCallback, useEffect, useRef, useState } from "react";
import { authMediaUrl, onEvent } from "../api/client";
import { applyAudioSink, getPreferredAudioSink } from "../lib/audioOutput";

export function useEvidencePlayer<T extends { meeting_id: number; t_ms: number | null }>() {
  const audio = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<T>();
  const [error, setError] = useState(false);
  const stop = useCallback(() => {
    const el = audio.current;
    audio.current = null;
    if (el) {
      el.onended = el.onerror = null;
      el.pause();
      el.removeAttribute("src");
      el.load();
    }
    setPlaying(undefined);
  }, []);
  useEffect(() => {
    const off = onEvent("recording.state", (data) => { if (data.active) stop(); });
    const onPlay = (e: Event) => { if (e.target instanceof HTMLAudioElement && e.target !== audio.current) stop(); };
    document.addEventListener("play", onPlay, true);
    return () => { off(); document.removeEventListener("play", onPlay, true); stop(); };
  }, [stop]);
  const toggle = async (item: T) => {
    stop();
    setError(false);
    if (item === playing || item.t_ms == null) return;
    document.querySelectorAll("audio").forEach((el) => { if (!el.paused) el.pause(); });
    const el = new Audio();
    audio.current = el;
    setPlaying(item);
    const fail = () => { if (audio.current === el) { stop(); setError(true); } };
    try {
      const path = `/api/meetings/${item.meeting_id}/audio?t0_ms=${item.t_ms}&t1_ms=${item.t_ms + 12000}`;
      const [url] = await Promise.all([authMediaUrl(path), applyAudioSink(el, getPreferredAudioSink())]);
      if (audio.current !== el) return;
      el.onended = stop;
      el.onerror = fail;
      el.src = url;
      await el.play();
    } catch { fail(); }
  };
  return { playing, toggle, error, stop };
}
