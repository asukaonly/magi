import { useCallback, useEffect, useRef, useState } from 'react';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';

type Page<T> = { items: T[]; next_cursor: string | null };
type Snapshot<T> = Page<T> & { scope: string; depth: number };

export function usePages<T>(
  scope: string, fetch: (cursor?: string) => Promise<Page<T>>, initialDepth = 1,
  deferRefresh?: () => boolean,
) {
  const [result, setResult] = useState<Snapshot<T> | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const begin = useRequestOwner(scope);
  const read = useRef(fetch);
  read.current = fetch;
  const load = useCallback(async (append?: Snapshot<T>, depth = 1, background = false) => {
    if (background && deferRefresh?.()) return;
    const current = begin('page');
    if (depth === 1) setLoading(true);
    setFailed(false);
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
      setResult({scope, next_cursor: page.next_cursor, items, depth: (append?.depth ?? 0) + count});
    } catch {
      if (current()) {setFailed(true); setResult(null);}
    } finally {if (current()) setLoading(false);}
  }, [begin, scope, deferRefresh]);
  useEffect(() => {void load(undefined, initialDepth);}, [load, initialDepth]);
  useTimelineInvalidation(() => {begin('page'); setResult(null); setLoading(true);});
  const visible = result?.scope === scope ? result : null;
  useCenterRefresh(() => load(undefined, visible?.depth, true), ['memory', 'sources', 'timeline', 'chat']);
  return {
    items: visible?.items ?? [], depth: visible?.depth ?? 0, loading, failed,
    more: visible?.next_cursor ? () => void load(visible) : undefined,
    reload: () => void load(),
  };
}
