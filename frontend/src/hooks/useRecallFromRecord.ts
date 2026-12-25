import { useCallback, useEffect, useRef, useState } from 'react';
import { memoryApi, type L1Event } from '@/api/modules/memory';
import { APP_EVENTS } from '@/constants/events';

export function readRecallEventId(state: unknown) {
  if (!state || typeof state !== 'object' || !('recallEventId' in state)) return null;
  const id = state.recallEventId;
  return typeof id === 'string' && id.trim() && id.length <= 512 ? id : null;
}

const EXCERPT_LIMIT = 28;

interface SelectedRecord extends Pick<L1Event, 'event_id' | 'author_type' | 'event_type' | 'source'> {
  excerpt: string;
  conversationOnly: boolean;
}

type RecordDraft = { status: 'loading' | 'unavailable' | null; selected?: never }
  | { status: 'ready'; selected: SelectedRecord };

function selectionFor(record: L1Event): SelectedRecord | undefined {
  // Repeated journal headings are poor search terms. Keep one contiguous excerpt of the original.
  const text = record.content.trim();
  const lines = text.split(/\r?\n/);
  const body = lines.find(line => line.trim() && !/^\s*#{1,6}\s+/.test(line));
  const line = (body ?? lines[0].replace(/^#{1,6}\s+/, '')).trim();
  const excerpt = Array.from(line.slice(0, EXCERPT_LIMIT * 2)).slice(0, EXCERPT_LIMIT).join('').trim();
  if (!excerpt) return;
  const { event_id, event_type, author_type, source } = record;
  return {
    event_id, event_type, author_type, source, excerpt,
    conversationOnly: record.l1_retrieval_scope === 'conversation_only'
      || (event_type === 'history_import.chat' && author_type === 'assistant'),
  };
}

/** The navigation ID is a hint, never a search result. Read once per keyed visit. */
export function useRecallFromRecord(eventId: string | null, setQuery: (value: string) => void, onReset: () => void) {
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState<RecordDraft>({ status: eventId ? 'loading' : null });
  const release = useCallback(() => setDraft({ status: null }), []);
  const reset = useCallback(() => {
    release();
    onReset();
  }, [onReset, release]);

  useEffect(() => {
    if (!eventId || !draft.status) return;
    let active = true;
    const invalidate = () => {
      active = false;
      reset();
    };
    const onChange = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'resource' in detail && detail.resource !== 'memory') return;
      invalidate();
    };
    if (draft.status === 'loading') {
      void memoryApi.getL1Events({ event_id: eventId, limit: 1 }).then(({ items }) => {
        if (!active) return;
        const record = items.find(row => row.event_id === eventId && row.source !== 'chat');
        const selected = record && selectionFor(record);
        if (!selected) {
          setDraft({ status: 'unavailable' });
          return;
        }
        setQuery(selected.excerpt);
        setDraft({ status: 'ready', selected });
      }).catch(() => { if (active) setDraft({ status: 'unavailable' }); });
    }
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_MAINTENANCE, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, onChange);
    return () => {
      active = false;
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_MAINTENANCE, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, onChange);
    };
  }, [eventId, draft.status, reset, setQuery]);

  useEffect(() => {
    if (draft.status !== 'ready') return;
    input.current?.focus();
    input.current?.select();
  }, [draft.status]);

  return { ...draft, input, reset, release };
}
