import { useCallback, useEffect, useRef, useState } from 'react';
import { memoryApi, type L1Event } from '@/api/modules/memory';
import { historyImportsApi } from '@/api/modules/historyImports';
import { APP_EVENTS } from '@/constants/events';
import type { FirstChatHandoffSource } from '@/domain/chat/first-context';

const MAX_PREVIEW_ITEMS = 3;
const SOURCE_BATCH_SIZE = 3;
const MAX_CONNECTION_PAGES = 3;

type Trace = Pick<L1Event, 'event_id' | 'event_type' | 'timestamp' | 'source' | 'content' | 'author_type' | 'metadata_json'>;

type PreviewQuery = { historyJobId: string } | {
  source: string;
  connections: string[];
};

export function firstTraceScope(sources: FirstChatHandoffSource[], historyPreparedCount: number, historyJobId?: string): PreviewQuery[] {
  const bySource = new Map<string, Set<string>>();
  for (const { sourceName, connectionId } of sources) {
    const name = sourceName?.trim();
    if (!name || name === 'chat' || name === 'history_import') continue;
    const connections = bySource.get(name) ?? new Set<string>();
    if (connectionId) connections.add(connectionId);
    bySource.set(name, connections);
  }
  const scope: PreviewQuery[] = [...bySource].map(([source, ids]) => ({ source, connections: [...ids] }));
  if (historyPreparedCount > 0 && historyJobId?.trim()) scope.push({ historyJobId: historyJobId.trim() });
  return scope;
}

async function fetchPreview(query: PreviewQuery, current: () => boolean): Promise<Trace[]> {
  if ('historyJobId' in query) {
    try {
      return await historyImportsApi.getEvents(query.historyJobId);
    } catch (error) {
      // Another client can delete this job while its preview is open.
      if (error && typeof error === 'object' && 'status' in error && error.status === 404
        && 'details' in error && error.details === 'history_import_not_found') return [];
      throw error;
    }
  }
  const { source, connections } = query;
  const matches: L1Event[] = [];
  // The L1 list is paginated by source. Look past other connections without scanning the whole source.
  for (let page = 0; page < MAX_CONNECTION_PAGES && current(); page++) {
    const offset = page * MAX_PREVIEW_ITEMS;
    const { items, total } = await memoryApi.getL1Events({
      source, limit: MAX_PREVIEW_ITEMS, ...(offset ? { offset } : {}),
    });
    for (const event of items) {
      if (!event?.event_id || event.source !== source || !event.content?.trim()) continue;
      const connection = event.metadata_json?.source_connection_id;
      if (connections.length ? typeof connection !== 'string' || !connections.includes(connection) : !!connection) continue;
      matches.push(event);
    }
    if (!connections.length || matches.length >= MAX_PREVIEW_ITEMS || !items.length || offset + items.length >= total) break;
  }
  return matches;
}

/** Mount the reader keyed by its source scope. Never substitute other recent activity. */
export function useFirstTracePreview(queries: PreviewQuery[]) {
  const [scope] = useState(queries);
  const [status, setStatus] = useState<'loading' | 'ready' | 'partial' | 'error' | 'blocked'>('loading');
  const [items, setItems] = useState<Trace[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [blocked, setBlocked] = useState(false);
  const removed = useRef(new Set<string>());
  const refresh = useCallback(() => setAttempt(value => value + 1), []);
  const remove = useCallback((id: string) => {
    removed.current.add(id);
    setItems(records => records.filter(row => row.event_id !== id));
  }, []);

  useEffect(() => {
    let active = true;
    const invalidate = () => {
      active = false;
      setItems([]);
      setBlocked(true);
      setStatus('blocked');
    };
    const handleMaintenance = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'status' in detail && detail.status === 'idle') {
        setBlocked(false);
        refresh();
      } else invalidate();
    };
    const handleChange = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'resource' in detail && detail.resource !== 'memory') return;
      active = false;
      refresh();
    };
    const load = async () => {
      setStatus('loading');
      const byId = new Map<string, Trace>();
      let failed = false;
      for (let offset = 0; offset < scope.length; offset += SOURCE_BATCH_SIZE) {
        const batch = scope.slice(offset, offset + SOURCE_BATCH_SIZE);
        const results = await Promise.allSettled(batch.map(query => fetchPreview(query, () => active)));
        if (!active) return;
        for (const result of results) {
          if (result.status === 'rejected') {
            failed = true;
            continue;
          }
          for (const event of result.value) byId.set(event.event_id, event);
        }
      }
      const merged = [...byId.values()]
        .filter(row => !removed.current.has(row.event_id))
        .sort((left, right) => right.timestamp - left.timestamp)
        .slice(0, MAX_PREVIEW_ITEMS);
      setItems(merged);
      setStatus(failed ? (merged.length ? 'partial' : 'error') : 'ready');
    };
    if (!blocked) void load();
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_MAINTENANCE, handleMaintenance);
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, handleChange);
    return () => {
      active = false;
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_MAINTENANCE, handleMaintenance);
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, handleChange);
    };
  }, [scope, refresh, attempt, blocked]);
  return { items, status, refresh, remove };
}
