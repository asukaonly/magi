import { useCallback, useEffect, useRef, useState } from 'react';
import { memoryApi, type MemorySearchQueryMode, type MemorySearchResultPayload } from '@/api/modules/memory';
import { APP_EVENTS } from '@/constants/events';

const DEFAULT_SEARCH_RESULTS: MemorySearchResultPayload = {
  l0_workbench: [],
  l1_events: [],
  l1_evidence_bundles: [],
  l1_timeline_summary: [],
  l2_entity_cards: [],
  l2_relationships: [],
  l2_assertions: [],
  l2_episodes: [],
  l2_experiences: [],
  l2_state_facts: [],
  l2_state_history: [],
  l3_reflections: [],
  l4_procedures: [],
  structured_results: [],
  trace: {},
};

export function useMemorySearch() {
  const [searchQuery, updateQuery] = useState('');
  const [includeConversation, updateConversation] = useState(false);
  const [searchResults, setSearchResults] = useState(DEFAULT_SEARCH_RESULTS);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState(false);
  const [searchInterrupted, setInterrupted] = useState(false);
  const pending = useRef<{ key: string; controller: AbortController } | null>(null);

  const invalidate = useCallback((interrupted: boolean) => {
    pending.current?.controller.abort();
    pending.current = null;
    setSearching(false);
    setSearchError(false);
    setInterrupted(interrupted);
    setSearchResults(DEFAULT_SEARCH_RESULTS);
  }, []);
  const setSearchQuery = useCallback((query: string) => {
    invalidate(false);
    updateQuery(query);
  }, [invalidate]);
  const setIncludeConversation = useCallback((enabled: boolean) => {
    invalidate(false);
    updateConversation(enabled);
  }, [invalidate]);
  const cancelSearch = useCallback(() => invalidate(true), [invalidate]);

  useEffect(() => {
    const onChanged = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (event.type === APP_EVENTS.CENTER_STATE_CHANGED && detail && typeof detail === 'object'
        && 'resource' in detail && typeof detail.resource === 'string'
        && !['memory', 'chat', 'plugins', 'config'].includes(detail.resource)) return;
      invalidate(true);
    };
    const events = [APP_EVENTS.CENTER_STATE_CHANGED, APP_EVENTS.MEMORY_CLEAR_STARTED, APP_EVENTS.CENTER_MAINTENANCE];
    events.forEach((event) => window.addEventListener(event, onChanged));
    return () => {
      events.forEach((event) => window.removeEventListener(event, onChanged));
      pending.current?.controller.abort();
      pending.current = null;
    };
  }, [invalidate]);

  const handleSearch = useCallback(async (queryMode?: MemorySearchQueryMode, archiveCursor?: string) => {
    const query = searchQuery.trim();
    if (!query) return;
    const key = JSON.stringify([queryMode, query, includeConversation, archiveCursor]);
    if (pending.current?.key === key) return;
    pending.current?.controller.abort();
    const controller = new AbortController();
    pending.current = { key, controller };
    setSearching(true);
    setSearchError(false);
    setInterrupted(false);
    // Each window gets a fresh authorization check. Never append stale results from an earlier page.
    setSearchResults(DEFAULT_SEARCH_RESULTS);
    try {
      const result = await memoryApi.search(query, {
        query_mode: queryMode,
        include_conversation: includeConversation,
        archive_cursor: archiveCursor,
        signal: controller.signal,
      });
      if (!controller.signal.aborted) setSearchResults(result);
    } catch {
      if (!controller.signal.aborted) setSearchError(true);
    } finally {
      if (!controller.signal.aborted) {
        pending.current = null;
        setSearching(false);
      }
    }
  }, [searchQuery, includeConversation]);

  return {
    searchQuery, setSearchQuery, searchResults, searching, searchError, handleSearch,
    includeConversation, setIncludeConversation, cancelSearch, searchInterrupted,
  };
}
