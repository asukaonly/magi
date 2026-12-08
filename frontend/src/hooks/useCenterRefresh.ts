import { useEffect, useRef } from 'react';
import { subscribeCenterRefresh } from '@/realtime/center-refresh';

/** Reconcile read snapshots without replaying mutations or remounting an editor. */
export function useCenterRefresh(refresh: (cycle: symbol) => Promise<unknown> | void, resources: readonly string[], enabled = true): void {
  const latest = useRef(refresh);
  latest.current = refresh;
  const resourceKey = resources.join("\0");
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    let running = false;
    let queued: symbol | undefined;
    const reconcile = async (cycle: symbol) => {
      if (!active) return;
      queued = cycle;
      if (running) return;
      running = true;
      try {
        while (queued && active) {
          const current = queued;
          queued = undefined;
          try { await latest.current(current); }
          catch { /* The owning loader reports read errors and retains its snapshot. */ }
        }
      } finally { running = false; }
    };
    const unsubscribe = subscribeCenterRefresh(cycle => { void reconcile(cycle); }, resourceKey.split("\0"));
    return () => { active = false; unsubscribe(); };
  }, [enabled, resourceKey]);
}
