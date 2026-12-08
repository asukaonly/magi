import { useCallback, useSyncExternalStore, type SetStateAction } from 'react';
import { captureBrowserContentGeneration, subscribeBrowserContentReset } from '@/lib/browserContentGeneration';
import { getRuntimeGeneration, subscribeRuntimeReset } from '@/runtime/config';
import { createCenterSnapshots } from '@/runtime/center-snapshots';

export function createPageSnapshots<T>(initial: T, capacity = 16) {
  const cache = createCenterSnapshots<T>(capacity);
  const listeners = new Set<() => void>();
  const notify = () => listeners.forEach(listener => listener());
  const clear = () => { cache.clear(); notify(); };
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  };
  subscribeBrowserContentReset(clear);
  return { initial, cache, notify, subscribe, clear };
}

/** Keep only confirmed page reads in memory, scoped to the center and its content lifetime. */
export function usePageSnapshot<T>(store: ReturnType<typeof createPageSnapshots<T>>, key: string) {
  const owner = useSyncExternalStore(subscribeRuntimeReset, getRuntimeGeneration);
  const content = useSyncExternalStore(subscribeBrowserContentReset, captureBrowserContentGeneration);
  const read = useCallback(() => store.cache.peek(key), [key, store]);
  const cached = useSyncExternalStore(store.subscribe, read);
  const set = useCallback((update: SetStateAction<T>) => {
    if (owner !== getRuntimeGeneration() || content !== captureBrowserContentGeneration()) return;
    const next = typeof update === 'function'
      ? (update as (previous: T) => T)(store.cache.peek(key) ?? store.initial)
      : update;
    store.cache.set(key, next, owner);
    store.notify();
  }, [owner, content, store, key]);
  return [cached ?? store.initial, set, cached !== undefined] as const;
}
