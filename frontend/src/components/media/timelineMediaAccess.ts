import { createContext, useSyncExternalStore } from 'react';
import { invalidatePrivateResourceUrl } from '@/api/modules/privateResources';

// Preserve the reader, dialog and keyboard focus while the owner verifies account bindings.
export const TimelineMediaSuspended = createContext(false);

const mounts = new Map<string, number>();
function retire(ref: string) {
  invalidatePrivateResourceUrl({ kind: 'timeline_asset', asset_ref: ref });
}

// List, header, picker and chapter can share a single ticket.
export function trackTimelineImage(ref: string) {
  mounts.set(ref, (mounts.get(ref) ?? 0) + 1);
  return () => {
    const remaining = (mounts.get(ref) ?? 1) - 1;
    if (remaining) mounts.set(ref, remaining);
    else {
      mounts.delete(ref);
      retire(ref);
    }
  };
}

const listeners = new Set<() => void>();
let revision = 0;
let resumeTimer: number | undefined;
const notify = () => listeners.forEach(listener => listener());

// A WebView can return without a focus event. Hide old pixels immediately and coalesce
// visibility/focus signals before asking the host for the next binding and media tickets.
function recheck() {
  window.clearTimeout(resumeTimer);
  for (const ref of mounts.keys()) if (ref.includes('source-object://')) retire(ref);
  resumeTimer = window.setTimeout(() => {
    resumeTimer = undefined;
    revision++;
    notify();
  }, 80);
  notify();
}

function subscribe(listener: () => void) {
  if (!listeners.size) {
    window.addEventListener('focus', recheck);
    document.addEventListener('visibilitychange', recheck);
  }
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size) return;
    window.removeEventListener('focus', recheck);
    document.removeEventListener('visibilitychange', recheck);
    window.clearTimeout(resumeTimer);
    resumeTimer = undefined;
  };
}

export const timelineMediaRevision = () => document.visibilityState === 'hidden' || resumeTimer !== undefined ? -1 : revision;
export function useTimelineMediaRevision() {
  return useSyncExternalStore(subscribe, timelineMediaRevision);
}
