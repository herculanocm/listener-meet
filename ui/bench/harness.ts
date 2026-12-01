import React, { Profiler } from "react";
import { createRoot, type Root } from "react-dom/client";

export interface MountedBench {
  unmount: () => void;
  rerender: (node: React.ReactNode) => Promise<void>;
}

export interface ProfiledBench {
  unmount: () => void;
  rerender: (render: () => React.ReactNode) => Promise<void>;
  renders: () => number;
  durationsMs: () => number[];
  resetStats: () => void;
}

export interface FakeSseBus {
  emit: (name: string, data: Record<string, unknown>) => void;
  subscribe: (fn: (name: string, data: Record<string, unknown>) => void) => () => void;
}

export interface BenchContext {
  rootEl: HTMLElement;
  mount: (node: React.ReactNode) => Promise<MountedBench>;
  mountProfiled: (id: string, render: () => React.ReactNode) => Promise<ProfiledBench>;
  fakeSse: FakeSseBus;
  measureMs: (fn: () => void | Promise<void>) => Promise<number>;
  nextFrame: () => Promise<void>;
  flush: () => Promise<void>;
}

const nextFrame = (): Promise<void> => new Promise((resolve) => window.requestAnimationFrame(() => resolve()));

const flush = async (): Promise<void> => {
  await Promise.resolve();
  await nextFrame();
  await nextFrame();
};

export function createFakeSse(): FakeSseBus {
  const listeners = new Set<(name: string, data: Record<string, unknown>) => void>();
  return {
    emit: (name, data) => {
      for (const fn of [...listeners]) fn(name, data);
    },
    subscribe: (fn) => {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
  };
}

async function mountWithRoot(
  host: HTMLElement,
  activeRoots: Set<Root>,
  node: React.ReactNode,
): Promise<MountedBench> {
  const container = document.createElement("div");
  host.appendChild(container);
  const root = createRoot(container);
  activeRoots.add(root);
  root.render(node);
  await flush();
  return {
    rerender: async (nextNode) => { root.render(nextNode); await flush(); },
    unmount: () => { root.unmount(); activeRoots.delete(root); container.remove(); },
  };
}

// Cria contexto isolado de montagem, <Profiler> e SSE falso para *.bench.tsx (F6.3, sondas da Onda 0)
export function createBenchContext(host: HTMLElement): BenchContext & { cleanup: () => void } {
  const activeRoots = new Set<Root>();
  const fakeSse = createFakeSse();
  const mount = (node: React.ReactNode) => mountWithRoot(host, activeRoots, node);

  const mountProfiled = async (id: string, render: () => React.ReactNode): Promise<ProfiledBench> => {
    let count = 0;
    const durations: number[] = [];
    const onRender: React.ProfilerOnRenderCallback = (_id, _phase, actualDuration) => {
      count += 1;
      durations.push(actualDuration);
    };
    const wrap = (fn: () => React.ReactNode) => React.createElement(Profiler, { id, onRender }, fn());
    const mounted = await mount(wrap(render));
    return {
      rerender: (nextRender) => mounted.rerender(wrap(nextRender)),
      unmount: mounted.unmount,
      renders: () => count,
      durationsMs: () => [...durations],
      resetStats: () => { count = 0; durations.length = 0; },
    };
  };

  const measureMs = async (fn: () => void | Promise<void>): Promise<number> => {
    const t0 = performance.now();
    await fn();
    return Number((performance.now() - t0).toFixed(3));
  };

  return {
    rootEl: host, mount, mountProfiled, fakeSse, measureMs, nextFrame, flush,
    cleanup: () => { for (const r of activeRoots) r.unmount(); activeRoots.clear(); host.innerHTML = ""; },
  };
}
