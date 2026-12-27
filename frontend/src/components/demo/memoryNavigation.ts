import type { MemoryTabId } from '@/components/layout/memoryTabs';
import type { ReadingPosition } from './useReadingPosition';

export type MemorySection = Exclude<MemoryTabId, 'recall'>;

export const memoryAnchor = (id: string) => `memory-${id}`;
export const storyAnchor = (id: string) => `story-${id}`;

export function memoryPosition(section: MemorySection, id?: string): ReadingPosition {
  if (!id) return {};
  return {
    anchor: section === 'stories' ? storyAnchor(id) : memoryAnchor(id),
    expandedDetails: section === 'portrait' ? { [id]: true } : undefined,
  };
}
