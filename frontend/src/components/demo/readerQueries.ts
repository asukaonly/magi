import { useInfiniteQuery } from '@tanstack/react-query';
import type { DemoClient } from '@/runtime/demo/client';
import type { DemoSearchParams, DemoTurn } from '@/runtime/demo/contracts';

// Originals never change within a visit. Reset and close discard the entire visit cache.
export const evidenceKey = (ids: readonly string[]) => ['demo', 'evidence', ids] as const;

export function originalIds(turn: DemoTurn) {
  return [...new Set(turn.parts.flatMap(part => part.refs ?? []))];
}

// The visit owns its QueryClient. A new answer changes the transcript, not the originals.
export function useOriginalPages(client: DemoClient, filters: Omit<DemoSearchParams, 'cursor'>) {
  return useInfiniteQuery({
    queryKey: ['demo', 'originals', filters],
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) => client.search({ ...filters, cursor: pageParam }, signal),
    getNextPageParam: page => page.next_cursor,
    gcTime: Infinity,
  });
}
