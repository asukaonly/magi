import { useCallback, useEffect, useRef, useState } from 'react';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';

type Page<T> = { items: T[]; next_cursor: string | null };

export function usePages<T>(scope: string, fetch: (cursor?: string) => Promise<Page<T>>) {
  const [result, setResult] = useState<(Page<T> & {scope: string}) | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const begin = useRequestOwner(scope);
  const read = useRef(fetch);
  read.current = fetch;
  const load = useCallback(async (cursor?: string) => {
    const current = begin('page');
    setLoading(true);
    setFailed(false);
    try {
      const data = await read.current(cursor);
      if (!current()) return;
      setResult(prev => ({
        scope, next_cursor: data.next_cursor,
        items: cursor && prev?.scope === scope ? [...prev.items, ...data.items] : data.items,
      }));
    } catch {
      if (current()) {setFailed(true); setResult(null);}
    } finally {if (current()) setLoading(false);}
  }, [begin, scope]);
  useEffect(() => { void load(); }, [load]);
  useTimelineInvalidation(() => {begin('page'); setResult(null); setLoading(true);});
  useCenterRefresh(() => {if (!result) return load();}, ['memory', 'sources', 'timeline', 'chat']);
  return {
    items: result?.scope === scope ? result.items : [], loading, failed,
    more: result?.next_cursor ? () => void load(result.next_cursor ?? undefined) : undefined,
    reload: () => void load(),
  };
}
