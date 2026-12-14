import { useEffect, useSyncExternalStore } from 'react';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';

// A reader can be a descendant of the very suggestion that will disappear.
// Keep only a refresh signal here, never original IDs or reader snapshots.
const subscribers = new Set<() => void>();
let readers = 0;
let queued = false;
let revision = 0;
let authority = 0;

function invalidate() {
  authority++;
  queued = false;
}

function flush() {
  if (!queued || readers) return;
  queued = false;
  revision++;
  subscribers.forEach(notify => notify());
}

export function useReaderLifetime() {
  useTimelineInvalidation(invalidate);
  useEffect(() => {
    readers++;
    return () => { readers--; flush(); };
  }, []);
}

/** A write can finish after the reader closes or while another reader is open. */
export function captureSuggestionRefresh() {
  const scope = authority;
  return () => {
    if (authority !== scope) return;
    queued = true;
    flush();
  };
}

/** Reconcile background reads after the dialog closes, preserving immediate undo. */
export function deferSuggestionRefresh() {
  if (!readers) return false;
  queued = true;
  return true;
}

function subscribe(notify: () => void) {
  subscribers.add(notify);
  return () => { subscribers.delete(notify); };
}

export function useSuggestionRevision() {
  useTimelineInvalidation(invalidate);
  return useSyncExternalStore(subscribe, () => revision);
}
