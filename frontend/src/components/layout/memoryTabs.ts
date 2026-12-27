// Consumer tabs only. Operator routes and aliases belong to the live router.
export const memoryTabs = [
  { id: 'overview', label: 'memory.nav.overview' },
  { id: 'portrait', label: 'memory.nav.portrait' },
  { id: 'pending', label: 'memory.nav.pending' },
  { id: 'stories', label: 'memory.nav.memories' },
  { id: 'recall', label: 'memory.nav.recall' },
  { id: 'sources', label: 'memory.nav.sources' },
] as const;

export type MemoryTabId = typeof memoryTabs[number]['id'];
