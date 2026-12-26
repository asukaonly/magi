import { useCallback, useRef } from 'react';
import type { PersonalityConfig } from '@/api/modules/personas';
import { isRecord } from '@/utils/value-guards';

export interface DraftCheckpoint {
  config: PersonalityConfig;
  authoredFields?: string[];
}

// Group a typing burst in one field. A proposed patch is always one separate step.
function changedField(before: unknown, after: unknown, path = ''): string | null {
  if (!isRecord(before) || !isRecord(after)) return typeof after === 'string' ? path : null;
  const keys = Object.keys(after).filter(key => JSON.stringify(before[key]) !== JSON.stringify(after[key]));
  if (keys.length !== 1) return null;
  const key = keys[0];
  return changedField(before[key], after[key], path + '/' + key);
}

function emptyUndo(scope: string) {
  return { scope, stack: [] as DraftCheckpoint[], field: null as string | null, time: 0 };
}

/** In-memory only. A different person or authoring revision starts a new history. */
export function useDraftUndo(scope: string) {
  const undo = useRef(emptyUndo(scope));
  if (undo.current.scope !== scope) undo.current = emptyUndo(scope);

  const remember = useCallback((previous: DraftCheckpoint, next?: PersonalityConfig) => {
    const state = undo.current;
    const field = next && previous.config.name !== next.name
      ? 'name' : next && changedField(previous.config, next);
    const now = Date.now();
    if (!field || state.field !== field || now - state.time > 850) {
      state.stack.push(previous);
      if (state.stack.length > 40) state.stack.shift();
    }
    state.field = field ?? null;
    state.time = now;
  }, []);

  const pop = useCallback(() => {
    undo.current.field = null;
    return undo.current.stack.pop();
  }, []);
  const clear = useCallback(() => { undo.current = emptyUndo(undo.current.scope); }, []);
  return { canUndo: Boolean(undo.current.stack.length), remember, pop, clear };
}
