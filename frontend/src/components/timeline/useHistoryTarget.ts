import { useCallback, useState } from 'react';
import { historyApi, type HistoryQuery, type HistoryResults } from '@/api/modules/timelineHistory';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useHistoryDiscovery } from './HistoryDiscovery';

function mergeExperiences(previous: HistoryResults, page: HistoryResults) {
  if (page.experience_search === 'unavailable') return [];
  const encounters = new Map(previous.experiences.map(item => [item.experience_id, item]));
  for (const item of page.experiences) {
    const first = encounters.get(item.experience_id);
    // Refresh the title but retain the earliest search hit. A title-only
    // encounter has no anchor until a later page includes a matching record.
    encounters.set(item.experience_id, {...item, focus_event_id:first?.focus_event_id ?? item.focus_event_id});
  }
  return [...encounters.values()];
}

/** Each user-supplied target owns its literal cursor and independent semantic search. */
export function useHistoryTarget() {
  const begin = useRequestOwner();
  const {state: discovery, run: discover, reset: cancel, refresh} = useHistoryDiscovery();
  const [results, setResults] = useState<HistoryResults | null>(null);
  const [pending, setPending] = useState(false);
  const reset = useCallback(() => {
    begin('page');
    cancel();
    setResults(null);
    setPending(false);
  }, [begin, cancel]);
  const read = useCallback(async (
    request: HistoryQuery, invalidate: () => void, rememberSources: (sources: string[]) => void, cursor?: string,
  ) => {
    const current = begin('page');
    setPending(true);
    try {
      const reading = historyApi.find(request, cursor);
      if (!cursor && request.query) void discover(request, invalidate);
      const page = await reading;
      if (!current()) return;
      rememberSources(page.events.map(row => row.source_type));
      setResults(prev => prev && cursor ? {
        ...page,
        coverage: prev.coverage === 'partial' ? 'partial' : page.coverage,
        events: [...prev.events, ...page.events],
        experiences: mergeExperiences(prev, page),
      } : page);
    } catch {
      if (current()) invalidate();
    } finally {
      if (current()) setPending(false);
    }
  }, [begin, discover]);
  return {results, pending, read, reset, discovery, discover, refresh};
}
