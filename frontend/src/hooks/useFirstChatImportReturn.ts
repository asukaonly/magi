import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router';
import type { HistoryImportJob } from '@/api/modules/historyImports';
import { APP_EVENTS } from '@/constants/events';
import {
  clearFirstChatSourceHandoff,
  latestFirstContextReply,
  loadFirstChatSourceHandoff,
  saveFirstChatSourceHandoff,
  saveFirstContextContinuationSelection,
} from '@/domain/chat/first-context';
import { centerStorageKey } from '@/runtime/center-storage';
import { useConversationStore } from '@/stores/conversation-store';
import { useAppNavigate } from './useAppNavigate';

/** Only the identity of the completed first turn travels to Sources. */
export function firstChatImportOrigin(): string | null {
  const { currentSessionId, messagesBySession } = useConversationStore.getState();
  if (!currentSessionId) return null;
  const messages = messagesBySession[currentSessionId] ?? [];
  if (messages.filter(message => message.role === 'user').length !== 1) return null;
  const reply = latestFirstContextReply(messages, false);
  return reply ? centerStorageKey(JSON.stringify([currentSessionId, reply.messageId])) : null;
}

/** Consume a one-visit return intent. Background job-list polling cannot initiate a handoff. */
export function useFirstChatImportReturn() {
  const navigate = useAppNavigate();
  const location = useLocation();
  const state: unknown = location.state;
  const [origin, setOrigin] = useState(() => (
    state && typeof state === 'object' && 'firstChatImport' in state &&
    typeof state.firstChatImport === 'string' && state.firstChatImport === firstChatImportOrigin()
      ? state.firstChatImport : null
  ));
  const active = useRef(Boolean(origin));
  const editorJobId = useRef<string | null>(null);
  const [ready, setReady] = useState<string | null>(null);

  useEffect(() => {
    if (!origin) return;
    active.current = true;
    const invalidate = () => {
      if (editorJobId.current && loadFirstChatSourceHandoff()?.historyJobId === editorJobId.current) {
        clearFirstChatSourceHandoff();
      }
      active.current = false;
      setOrigin(null);
      editorJobId.current = null;
      setReady(null);
    };
    const onMaintenance = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'status' in detail && detail.status === 'idle') return;
      invalidate();
    };
    const unsubscribe = useConversationStore.subscribe((next, previous) => {
      if (next.currentSessionId !== previous.currentSessionId || next.messagesBySession !== previous.messagesBySession) {
        if (origin !== firstChatImportOrigin()) invalidate();
      }
    });
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_MAINTENANCE, onMaintenance);
    return () => {
      active.current = false;
      unsubscribe();
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_MAINTENANCE, onMaintenance);
    };
  }, [origin]);

  useEffect(() => {
    if (origin && state) navigate(location.pathname, { replace: true, state: null });
  }, [location.pathname, navigate, origin, state]);

  const onRemoved = (jobId: string) => {
    if (loadFirstChatSourceHandoff()?.historyJobId === jobId) clearFirstChatSourceHandoff();
    if (editorJobId.current === jobId) editorJobId.current = null;
    if (ready === jobId) setReady(null);
  };

  const onEditorChange = (job: HistoryImportJob | null) => {
    if (ready || !active.current || !origin || origin !== firstChatImportOrigin()) return;
    if (!job) {
      editorJobId.current = null;
      return;
    }
    if (job.status === 'preview_ready') {
      editorJobId.current = job.job_id;
      return;
    }
    if (editorJobId.current !== job.job_id || !job.quick_ready || job.imported_count <= 0) return;
    const sessionId = useConversationStore.getState().currentSessionId;
    if (!sessionId || job.status === 'deleted') return;
    saveFirstChatSourceHandoff({
      sessionId, kind: 'history', historyJobId: job.job_id, historyPreparedCount: job.imported_count,
      sources: [], createdAt: Date.now(),
    });
    saveFirstContextContinuationSelection(sessionId, { mode: 'dismissed' });
    setReady(job.job_id);
  };

  return {
    anticipateRecall: Boolean(origin && !ready),
    onEditorChange: origin ? onEditorChange : undefined,
    onRemoved,
    returnToChat: ready ? () => {
      if (active.current && origin === firstChatImportOrigin()) navigate('/chat');
    } : null,
  };
}
