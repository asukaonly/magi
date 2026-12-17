import { useCallback, useEffect, useRef, useState } from 'react';
import {
  chatMemoryChangesApi,
  type ChatMemoryChange,
  type ChatMemoryDecision,
  type ChatMemoryReceipt,
  type ChatMemorySource,
} from '@/api/modules/memory/chatChanges';
import { APP_EVENTS, dispatchCustomAppEvent } from '@/constants/events';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';

const RETRY_DELAYS = [1_500, 4_000, 10_000, 25_000, 50_000];

function announceChange() {
  for (const resource of ['memory', 'profile', 'notifications']) {
    dispatchCustomAppEvent(APP_EVENTS.CENTER_STATE_CHANGED, { resource });
  }
}

function isStale(error: unknown) {
  return !!error && typeof error === 'object' && 'status' in error
    && (error.status === 409 || error.status === 404 || error.status === 410);
}

/** One message per mount. No background lookup of history or portrait candidates. */
export function useChatMemoryReceipt({ sessionId, messageId }: ChatMemorySource, guided: boolean) {
  const own = useRequestOwner();
  const blocked = useRef(false);
  const writing = useRef(false);
  const [receipt, setReceipt] = useState<ChatMemoryReceipt | null>(null);
  const [actionId, setActionId] = useState<string>();
  const [failedId, setFailedId] = useState<string>();
  const [readFailed, setReadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [retry, setRetry] = useState(0);

  const read = useCallback(async () => {
    if (blocked.current || writing.current) return;
    const current = own('receipt');
    try {
      const snapshot = await chatMemoryChangesApi.read({ sessionId, messageId });
      if (!current()) return;
      setReceipt(snapshot);
      setReadFailed(false);
      setAttempt((count) => snapshot.status === 'pending' ? count + 1 : 0);
    } catch {
      if (!current()) return;
      setReceipt(null);
      setReadFailed(true);
    }
  }, [sessionId, messageId, own]);

  useEffect(() => {
    const clear = () => {
      blocked.current = true;
      own('receipt');
      writing.current = false;
      setActionId(undefined);
      setFailedId(undefined);
      setReceipt(null);
      setReadFailed(false);
    };
    const maintenance = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'status' in detail && detail.status === 'idle') {
        blocked.current = false;
        void read();
      } else clear();
    };
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, clear);
    window.addEventListener(APP_EVENTS.CENTER_MAINTENANCE, maintenance);
    void read();
    return () => {
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, clear);
      window.removeEventListener(APP_EVENTS.CENTER_MAINTENANCE, maintenance);
    };
  }, [read, own, retry]);

  const delay = receipt?.status === 'pending' ? RETRY_DELAYS[attempt - 1] : undefined;
  const active = !readFailed && (!receipt || receipt.status === 'ready' || delay !== undefined);
  useCenterRefresh(read, ['memory', 'profile', 'notifications', 'messages'], active);
  useEffect(() => {
    if (!active) return;
    // Retire old actions immediately, including an initial read that has not settled.
    // The shared refresh subscription coalesces replacement reads.
    const invalidate = (event: Event) => {
      if (blocked.current || writing.current) return;
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (!detail || typeof detail !== 'object' || !('resource' in detail)
        || (detail.resource !== 'memory' && detail.resource !== 'profile')) return;
      own('receipt');
      setReceipt(null);
      setFailedId(undefined);
    };
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, invalidate);
    return () => window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, invalidate);
  }, [active, own]);

  useEffect(() => {
    if (delay === undefined) return;
    const timer = window.setTimeout(() => { void read(); }, delay);
    return () => window.clearTimeout(timer);
  }, [delay, read]);

  const refresh = () => {
    setAttempt(0);
    setReceipt(null);
    setReadFailed(false);
    setRetry((value) => value + 1);
  };

  const decide = async (item: ChatMemoryChange, decision: ChatMemoryDecision) => {
    if (blocked.current || writing.current) return;
    writing.current = true;
    const current = own('receipt');
    setActionId(item.change_id);
    setFailedId(undefined);
    try {
      const snapshot = await chatMemoryChangesApi.resolve({ sessionId, messageId }, item, decision);
      announceChange();
      if (!current()) return;
      setReceipt(snapshot);
      setAttempt(snapshot.status === 'pending' ? 1 : 0);
    } catch (error) {
      if (!current()) return;
      if (isStale(error)) refresh();
      else setFailedId(item.change_id);
    } finally {
      if (current()) {
        writing.current = false;
        setActionId(undefined);
      }
    }
  };

  return {
    items: receipt?.items ?? [],
    failed: receipt?.status === 'failed' || (guided && readFailed),
    actionId, failedId, decide, refresh,
  };
}
