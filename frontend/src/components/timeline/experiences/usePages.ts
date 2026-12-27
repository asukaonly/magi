import { useCallback, useEffect, useRef, useState } from 'react';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';

type Page<T> = { items: T[]; next_cursor: string | null };
type Snapshot<T> = Page<T> & { depth: number };
type PageState<T> = { scope: string } & (
  | { status: 'loading'; snapshot: Snapshot<T> | null; targetDepth: number }
  | { status: 'ready'; snapshot: Snapshot<T> }
  | { status: 'failed'; snapshot: null }
);

export function usePages<T>(
  scope: string, fetch: (cursor?: string) => Promise<Page<T>>, initialDepth = 1,
  deferRefresh?: () => boolean,
) {
  const [state, setState] = useState<PageState<T> | null>(null);
  const begin = useRequestOwner(scope);
  const read = useRef(fetch);
  read.current = fetch;
  const load = useCallback(async (append?: Snapshot<T>, depth = 1, background = false) => {
    if (background && deferRefresh?.()) return;
    const current = begin('page');
    const previousDepth = append?.depth ?? 0;
    if (!background) {
      setState(previous => ({
        scope, status: 'loading', targetDepth: previousDepth + depth,
        snapshot: previous?.scope === scope ? previous.snapshot : null,
      }));
    }
    try {
      let page = await read.current(append?.next_cursor ?? undefined);
      if (!current()) return;
      let count = 1;
      // Refresh all displayed pages together, using fresh continuation tokens.
      const items = [...(append?.items ?? []), ...page.items];
      while (count < depth && page.next_cursor) {
        page = await read.current(page.next_cursor);
        if (!current()) return;
        items.push(...page.items);
        count++;
      }
      if (background && deferRefresh?.()) return;
      setState({ scope, status: 'ready', snapshot: { next_cursor: page.next_cursor, items, depth: previousDepth + count } });
    } catch {
      if (current()) setState({ scope, status: 'failed', snapshot: null });
    }
  }, [begin, scope, deferRefresh]);
  useEffect(() => { void load(undefined, initialDepth); }, [load, initialDepth]);
  useTimelineInvalidation(reason => {
    begin('page');
    // A resource hint can mean deletion. Only a settled empty page has no private rows or continuation.
    setState(previous => {
      if (reason === 'reset' || previous?.scope !== scope) return null;
      if (previous.status === 'ready' && !previous.snapshot.items.length && !previous.snapshot.next_cursor) return previous;
      const targetDepth = previous.status === 'loading' ? previous.targetDepth : previous.snapshot?.depth ?? 1;
      return { scope, status: 'loading', snapshot: null, targetDepth };
    });
  }, { includePlugins: true });
  const visible = state?.scope === scope ? state : null;
  const page = visible?.snapshot;
  const refreshDepth = visible?.status === 'loading' ? visible.targetDepth : page?.depth;
  useCenterRefresh(() => load(undefined, refreshDepth, true), ['memory', 'sources', 'timeline', 'chat', 'plugins']);
  return {
    items: page?.items ?? [], depth: page?.depth ?? 0,
    loading: !visible || visible.status === 'loading', failed: visible?.status === 'failed',
    more: page?.next_cursor ? () => void load(page) : undefined,
    reload: () => void load(),
  };
}
