import type { DemoTurn } from '@/runtime/demo/contracts';

// Originals never change within a visit. Reset and close discard the entire visit cache.
export const evidenceKey = (ids: readonly string[]) => ['demo', 'evidence', ids] as const;

export function originalIds(turn: DemoTurn) {
  return [...new Set(turn.parts.flatMap(part => part.refs ?? []))];
}
