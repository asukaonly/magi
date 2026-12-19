import { useSyncExternalStore } from 'react';
import { captureBrowserContentGeneration, subscribeBrowserContentReset } from '@/lib/browserContentGeneration';
import { getRuntimeGeneration, subscribeRuntimeReset } from '@/runtime/config';

// Drafts and open details belong to one center and content lifetime, never the snapshot cache.
export function useTaskContentKey() {
  const center = useSyncExternalStore(subscribeRuntimeReset, getRuntimeGeneration);
  const content = useSyncExternalStore(subscribeBrowserContentReset, captureBrowserContentGeneration);
  return `${center}:${content}`;
}
