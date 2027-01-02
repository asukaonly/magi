/**
 * Realtime event provider — authenticated HTTP event stream.
 *
 * Listens to server-push notifications over SSE from the center and dispatches them to subscribers.  All
 * client→server communication goes through the HTTP API layer.
 */
import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PropsWithChildren,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useConversationStore } from '@/stores/conversation-store';
import { useNotificationStore } from '@/stores/notifications';
import {
  buildInboxNotificationRequests,
  buildUnreadChatNotificationRequest,
  getDesktopNotificationPreferences,
  notifyForInboxNotification,
  notifyForUnreadChatMessage,
  syncUnreadBadgeCount,
} from '@/runtime/desktop-notifications';
import { APP_EVENTS } from '@/constants/events';
import { resetChatReadMemory } from '@/runtime/chat-read-cache';
import { getRuntimeGeneration, requestRuntimeReconnect } from '@/runtime/config';
import { isRealtimeChatContentEvent } from './chat-projection-retirement';
import { applyRealtimeStoreProjection } from './store-projection';
import { createDesktopEventClient } from './desktop-client';

export interface RealtimeMessage {
  type?: string;
  data?: unknown;
  event?: string;
  channel?: string;
  sid?: string;
  message?: string;
  [key: string]: unknown;
}

type RealtimeContextValue = {
  subscribe: (listener: (message: RealtimeMessage) => void) => () => void;
};

export const RealtimeContext = createContext<RealtimeContextValue | null>(null);

function retireMemoryCitations(event: Event): void {
  const detail: unknown = event instanceof CustomEvent ? event.detail : null;
  if (!detail || typeof detail !== 'object' || !('resource' in detail) || detail.resource !== 'memory') return;
  resetChatReadMemory();
  useConversationStore.setState(({ messagesBySession }) => ({
    messagesBySession: Object.fromEntries(Object.entries(messagesBySession).map(([sessionId, messages]) => [
      sessionId,
      messages.map((message) => {
        if (!message.recalledMemories && !message.recalledMemorySummary
          && !message.payload?.recalled_memories && !message.payload?.recalled_memory_summary) return message;
        const payload = message.payload ? { ...message.payload } : message.payload;
        if (payload) {
          delete payload.recalled_memories;
          delete payload.recalled_memory_summary;
        }
        return { ...message, recalledMemories: undefined, recalledMemorySummary: undefined, payload };
      }),
    ])),
  }));
}

class RealtimeDispatcher {
  private listeners = new Set<(message: RealtimeMessage) => void>();

  dispatch(message: RealtimeMessage): void {
    for (const listener of this.listeners) {
      try { listener(message); }
      catch (error) { console.error('Realtime subscriber failed', error); }
    }
  }

  subscribe(listener: (message: RealtimeMessage) => void): () => void {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }
}

export const RealtimeProvider = ({ children }: PropsWithChildren) => {
  const { t } = useTranslation('app');
  const [accessDenied, setAccessDenied] = useState(false);
  const dispatcherRef = useRef<RealtimeDispatcher>();

  if (!dispatcherRef.current) {
    dispatcherRef.current = new RealtimeDispatcher();
  }

  useEffect(() => {
    const dispatcher = dispatcherRef.current!;

    // One center event connection serves all page subscribers.
    const bridge = createDesktopEventClient();
    let cancelled = false;
    let lastRejectedProjectionSyncAt = 0;
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, retireMemoryCitations);
    const unsubscribeBridge = bridge.subscribe((message) => {
      if (message.event === 'state.changed' || message.event === 'resync_required') {
        window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: message.data }));
        if (message.event === 'resync_required') window.dispatchEvent(new Event(APP_EVENTS.SESSION_SYNC));
      }
      const eventName = String(message.event || message.type || '').trim();
      const projectionAccepted = applyRealtimeStoreProjection(message);
      if (isRealtimeChatContentEvent(eventName) && !projectionAccepted) {
        const now = Date.now();
        if (now - lastRejectedProjectionSyncAt >= 1_000) {
          lastRejectedProjectionSyncAt = now;
          window.dispatchEvent(new Event(APP_EVENTS.SESSION_SYNC));
        }
        return;
      }

      if (eventName === 'user_notification_added') {
        const generation = getRuntimeGeneration();
        void useNotificationStore.getState().refresh().then((items) => {
          if (cancelled || generation !== getRuntimeGeneration() || !items) {
            return;
          }
          const preferences = getDesktopNotificationPreferences();
          for (const request of buildInboxNotificationRequests(items)) {
            void notifyForInboxNotification({
              ...request,
              ...preferences,
            });
          }
        });
      }

      const conversationStore = useConversationStore.getState();
      const notificationRequest = buildUnreadChatNotificationRequest(
        message,
        conversationStore.currentSessionId,
      );
      if (notificationRequest) {
        void notifyForUnreadChatMessage({
          ...notificationRequest,
          ...getDesktopNotificationPreferences(),
        });
      }
      dispatcher.dispatch(message);
    });
    setAccessDenied(false);
    let wasConnected = false;
    const unsubscribeStatus = bridge.subscribeStatus((status) => {
      if (cancelled) return;
      setAccessDenied(status.accessDenied);
      if (!status.connected && wasConnected) dispatcher.dispatch({ event: 'connection_interrupted' });
      if (status.connected && !wasConnected) {
        window.dispatchEvent(new Event(APP_EVENTS.SESSION_SYNC));
        window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED));
      }
      wasConnected = status.connected;
    });
    void bridge.connect().catch(() => {
      // The event client owns retries; only authorization failures need a prompt.
    });

    return () => {
      cancelled = true;
      unsubscribeStatus();
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, retireMemoryCitations);
      unsubscribeBridge();
      bridge.disconnect();
    };
  }, []);

  useEffect(() => {
    let lastUnreadCount = -1;
    const syncBadge = (state: ReturnType<typeof useConversationStore.getState>) => {
      const unreadCount = Object.values(state.unreadBySession)
        .reduce((total, count) => total + Math.max(0, Number(count) || 0), 0);
      if (unreadCount === lastUnreadCount) {
        return;
      }
      lastUnreadCount = unreadCount;
      void syncUnreadBadgeCount(unreadCount);
    };
    syncBadge(useConversationStore.getState());
    return useConversationStore.subscribe(syncBadge);
  }, []);

  const value = useMemo<RealtimeContextValue>(() => ({
    subscribe: (listener) => dispatcherRef.current?.subscribe(listener) || (() => undefined),
  }), []);

  return (
    <RealtimeContext.Provider value={value}>
      {accessDenied ? (
        <div role="alert" className="fixed inset-x-4 top-12 z-200 flex items-center justify-between gap-4 rounded-md border border-destructive bg-background px-4 py-3 text-sm text-foreground shadow-lg">
          <span>{t('shell.connectionAccessDenied')}</span>
          <button type="button" className="shrink-0 rounded px-2 py-1 font-medium underline focus-visible:ring-2 focus-visible:ring-primary" onClick={requestRuntimeReconnect}>{t('shell.reconnect')}</button>
        </div>
      ) : null}
      {children}
    </RealtimeContext.Provider>
  );
};

export const useRealtime = (): RealtimeContextValue => {
  const context = useContext(RealtimeContext);
  if (!context) {
    throw new Error('useRealtime must be used within RealtimeProvider');
  }
  return context;
};
