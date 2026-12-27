import type { DemoSource } from '@/runtime/demo/contracts';

export const sourceGroups = [
  { title: 'connected', sources: ['browser', 'photo', 'music', 'calendar', 'git'] },
  { title: 'written', sources: ['note', 'chat'] },
] as const satisfies readonly { title: string; sources: readonly DemoSource[] }[];

export const demoSources = sourceGroups.flatMap(group => [...group.sources]);
