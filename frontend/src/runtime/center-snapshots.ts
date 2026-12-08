import { getRuntimeGeneration, subscribeRuntimeReset } from './config';

const clearers = new Set<() => void>();
let observing = false;
export function clearCenterSnapshots(): void {
  clearers.forEach(clear => clear());
}

/** Bounded, process-only snapshots. A read started at an old center cannot publish. */
export function createCenterSnapshots<T>(capacity = 16) {
  const values = new Map<string, T>();
  let generation = -1;
  const clear = () => values.clear();
  clearers.add(clear);
  function current() {
    if (!observing) {
      subscribeRuntimeReset(clearCenterSnapshots);
      observing = true;
    }
    const owner = getRuntimeGeneration();
    if (owner !== generation) {
      clear();
      generation = owner;
    }
    return owner;
  }
  return {
    peek(key: string): T | undefined {
      return generation === getRuntimeGeneration() ? values.get(key) : undefined;
    },
    get(key: string): T | undefined {
      current();
      const value = values.get(key);
      if (value !== undefined) { values.delete(key); values.set(key, value); }
      return value;
    },
    set(key: string, value: T, owner: number): void {
      if (owner !== current()) return;
      values.delete(key);
      values.set(key, value);
      if (values.size > capacity) {
        const oldest = values.keys().next();
        if (!oldest.done) values.delete(oldest.value);
      }
    },
    clear,
  };
}
