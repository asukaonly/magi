import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { memoryApi, type L1Event, type SourceRecordsQuery } from '@/api/modules/memory';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import type { SourceDetailTimeRange } from '@/components/sources/records/SourceRecordFilters';

const SOURCE_DETAIL_PAGE_SIZE = 50;

const parseDateString = (value: string): Date => {
  const [year, month, day] = value.split('-').map((part) => Number.parseInt(part, 10));
  if (!year || !month || !day) {
    return new Date();
  }
  return new Date(year, month - 1, day);
};

const formatDateString = (date: Date): string => {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
};

const shiftDateString = (value: string, offsetDays: number): string => {
  const date = parseDateString(value);
  date.setDate(date.getDate() + offsetDays);
  return formatDateString(date);
};

const buildSourceDetailEventParams = ({
  sourceName,
  timeRange,
  query,
  anchorDate,
  customStartDate,
  customEndDate,
  connection,
}: {
  sourceName: string;
  timeRange: SourceDetailTimeRange;
  query: string;
  anchorDate: string;
  customStartDate: string;
  customEndDate: string;
  connection: string | null;
}): SourceRecordsQuery => {
  const params: SourceRecordsQuery = {
    source: sourceName,
    limit: SOURCE_DETAIL_PAGE_SIZE,
    ...(connection !== null && { source_connection_id: connection }),
  };
  if (timeRange === 'today') {
    params.start_date = anchorDate;
    params.end_date = anchorDate;
  } else if (timeRange === 'last7Days') {
    params.start_date = shiftDateString(anchorDate, -6);
    params.end_date = anchorDate;
  } else if (timeRange === 'last30Days') {
    params.start_date = shiftDateString(anchorDate, -29);
    params.end_date = anchorDate;
  } else if (timeRange === 'custom') {
    if (customStartDate) {
      params.start_date = customStartDate;
    }
    if (customEndDate) {
      params.end_date = customEndDate;
    }
  }
  const normalizedQuery = query.trim();
  if (normalizedQuery) {
    params.query = normalizedQuery;
  }
  return params;
};

type HistoryFilter = Omit<Parameters<typeof buildSourceDetailEventParams>[0], 'anchorDate'> & {
  anchorDate?: string;
  enabled: boolean;
};

interface Snapshot {
  scope: string;
  records: L1Event[];
  cursor: string | null;
  partial: boolean;
  depth: number;
}

const empty = { scope: '', records: [], cursor: null, partial: false, depth: 0 };

/** Scope records and opaque continuations to the exact connection and filters that produced them. */
export function useSourceHistory({
  sourceName, connection, timeRange, query, anchorDate, customStartDate, customEndDate, enabled,
}: HistoryFilter) {
  const filter = useMemo(() => buildSourceDetailEventParams({
    sourceName, connection, timeRange, query, anchorDate: anchorDate || formatDateString(new Date()),
    customStartDate, customEndDate,
  }), [sourceName, connection, timeRange, query, anchorDate, customStartDate, customEndDate]);
  const scope = JSON.stringify([enabled, filter]);
  const own = useRequestOwner(scope);
  const latest = useRef<Snapshot>(empty);
  const [snapshot, setSnapshot] = useState<Snapshot>(empty);
  const [phase, setPhase] = useState<'loading' | 'more' | 'ready' | 'invalid' | 'failed'>('loading');
  const publish = useCallback((next: Snapshot) => {
    latest.current = next;
    setSnapshot(next);
  }, []);

  const read = useCallback(async (mode: 'initial' | 'more' | 'refresh') => {
    if (!enabled) return;
    const previous = latest.current.scope === scope ? latest.current : empty;
    const append = mode === 'more';
    if (append && !previous.cursor) return;
    const current = own('history');
    if (!current()) return;
    if (append) setPhase('more');
    else if (!previous.depth || mode === 'initial') setPhase('loading');
    const records = append ? [...previous.records] : [];
    let cursor = append ? previous.cursor : null;
    let partial = append && previous.partial;
    let depth = append ? previous.depth : 0;
    const target = mode === 'refresh' ? previous.depth : depth + 1;
    // If a change invalidates a pending append, reconcile up to the requested page with fresh cursors.
    if (append) latest.current = { ...previous, depth: target };
    try {
      do {
        const page = await memoryApi.getSourceRecords(cursor ? { ...filter, cursor } : filter);
        if (!current()) return;
        records.push(...page.items);
        partial ||= page.partial;
        cursor = page.next_cursor;
        depth++;
      } while (cursor && depth < target);
      publish({ scope, records, cursor, partial, depth });
      setPhase('ready');
    } catch {
      if (!current()) return;
      // A rejected read, including an expired continuation, retires the old snapshot.
      publish({ ...empty, scope });
      setPhase('failed');
    }
  }, [enabled, filter, own, publish, scope]);

  useEffect(() => { void read('initial'); }, [read]);
  useTimelineInvalidation(reason => {
    own('history');
    if (reason === 'reset') publish(empty);
    setPhase('invalid');
  }, { includePlugins: true });

  function remove(id?: string) {
    const current = own('history');
    if (!current()) return;
    const previous = latest.current;
    if (!id) {
      publish(empty);
      return;
    }
    publish({ ...previous, cursor: null, records: previous.records.filter(row => row.event_id !== id) });
    setPhase('ready');
    if (previous.cursor) void read('refresh');
  }

  const visible = scope === snapshot.scope;
  return {
    records: visible ? snapshot.records : [],
    verified: visible && (phase === 'ready' || phase === 'more'),
    loading: !visible || phase === 'loading',
    loadingMore: phase === 'more',
    failed: phase === 'failed',
    partial: visible && snapshot.partial,
    hasMore: visible && !!snapshot.cursor && phase !== 'invalid',
    refresh: () => read('refresh'),
    loadMore: () => { void read('more'); },
    remove,
  };
}
