import { useCallback, useEffect, useRef, useState } from 'react';
import { memoryApi, type MemorySearchQueryMode, type MemorySearchResultPayload } from '@/api/modules/memory';
import { subscribeRecallInvalidation } from './recallInvalidation';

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

interface SearchSnapshot {
  phase: 'idle' | 'searching' | 'interrupted' | 'result' | 'error' | 'denied';
  results: MemorySearchResultPayload;
}

function shouldRecheckOriginals(result: MemorySearchResultPayload): boolean {
  const { archive_coverage, grounding_filter, model_budget, recall_issues } = result.trace;
  // An applied relevance check can legitimately reject every literal hit.
  if (grounding_filter?.applied || (archive_coverage && archive_coverage.status !== 'complete')) return false;
  // An outer plan deadline or malformed model response can leave the transport budget healthy.
  const incomplete = model_budget?.degraded || recall_issues?.some(issue =>
    issue === 'expansion_incomplete' || issue === 'retrieval_incomplete');
  return Boolean(incomplete) && !Object.values(result).some(value => Array.isArray(value) && value.length);
}

export function useMemorySearch(progressive = false) {
  const [searchQuery, updateQuery] = useState('');
  const [includeConversation, updateConversation] = useState(false);
  const [{ phase, results: searchResults }, setSnapshot] = useState<SearchSnapshot>({
    phase: 'idle', results: DEFAULT_SEARCH_RESULTS,
  });
  const pending = useRef<{ key: string; controller: AbortController } | null>(null);

  const invalidate = useCallback((interrupted: boolean) => {
    pending.current?.controller.abort();
    pending.current = null;
    const phase = interrupted ? 'interrupted' : 'idle';
    setSnapshot(previous => previous.phase === phase ? previous : { phase, results: DEFAULT_SEARCH_RESULTS });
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
    const unsubscribe = subscribeRecallInvalidation(resetOwner => {
      cancelSearch();
      if (resetOwner) {
        updateQuery('');
        updateConversation(false);
      }
    });
    return () => {
      unsubscribe();
      pending.current?.controller.abort();
      pending.current = null;
    };
  }, [cancelSearch]);

  const handleSearch = useCallback(async (queryMode?: MemorySearchQueryMode, archiveCursor?: string) => {
    const query = searchQuery.trim();
    if (!query) return;
    const key = JSON.stringify([queryMode, query, includeConversation, archiveCursor]);
    if (pending.current?.key === key) return;
    pending.current?.controller.abort();
    const controller = new AbortController();
    pending.current = { key, controller };
    // Each window gets a fresh authorization check. Never append stale results from an earlier page.
    setSnapshot({ phase: 'searching', results: DEFAULT_SEARCH_RESULTS });
    const scope = { include_conversation: includeConversation, signal: controller.signal };
    const previewIds = new Set<string>();
    const revokeIfDenied = (error: unknown) => {
      if (controller.signal.aborted || pending.current?.controller !== controller) return;
      if (!error || typeof error !== 'object' || !('status' in error)
        || (error.status !== 401 && error.status !== 403)) return;
      // A denial on any read supersedes every in-flight response for this search.
      pending.current = null;
      controller.abort();
      updateQuery('');
      updateConversation(false);
      setSnapshot({ phase: 'denied', results: DEFAULT_SEARCH_RESULTS });
    };
    const readOriginals = async () => {
      try {
        return (await memoryApi.previewSearch(query, scope)).l1_events;
      } catch (error) {
        revokeIfDenied(error);
        // Other preview failures leave the complete search in charge.
        return [];
      }
    };
    const recheckOriginals = async () => {
      if (!previewIds.size || controller.signal.aborted) return [];
      // Reread under the current policy. Never restore old text, even for a known event.
      const fresh = await readOriginals();
      return fresh.filter(row => typeof row.event_id === 'string' && previewIds.has(row.event_id));
    };
    if (progressive && !archiveCursor && !queryMode) {
      void readOriginals().then(l1_events => {
        if (controller.signal.aborted || !l1_events.length) return;
        for (const row of l1_events) if (typeof row.event_id === 'string') previewIds.add(row.event_id);
        setSnapshot({ phase: 'searching', results: { ...DEFAULT_SEARCH_RESULTS, l1_events } });
      });
    }
    try {
      let result = await memoryApi.search(query, {
        ...scope,
        query_mode: queryMode,
        archive_cursor: archiveCursor,
      });
      if (controller.signal.aborted) return;
      if (previewIds.size && shouldRecheckOriginals(result)) {
        result = { ...result, l1_events: await recheckOriginals() };
      }
      if (!controller.signal.aborted) setSnapshot({ phase: 'result', results: result });
    } catch (error) {
      revokeIfDenied(error);
      if (controller.signal.aborted) return;
      // Only retain verified originals on transport failures. Rejections, including
      // permission and connection changes, must clear the entire snapshot.
      const offline = error && typeof error === 'object' && 'kind' in error && error.kind === 'network';
      const results = offline && previewIds.size
        ? { ...DEFAULT_SEARCH_RESULTS, l1_events: await recheckOriginals() } : DEFAULT_SEARCH_RESULTS;
      if (!controller.signal.aborted) setSnapshot({ phase: 'error', results });
    } finally {
      if (!controller.signal.aborted) {
        pending.current = null;
        controller.abort();
      }
    }
  }, [searchQuery, includeConversation, progressive]);

  return {
    searchQuery, setSearchQuery, searchResults, handleSearch,
    includeConversation, setIncludeConversation, cancelSearch,
    searching: phase === 'searching', searchError: phase === 'error' || phase === 'denied',
    searchAccessDenied: phase === 'denied', searchInterrupted: phase === 'interrupted',
  };
}
