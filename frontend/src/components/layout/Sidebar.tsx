import { getRuntimeConfig } from '@/runtime/config';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { cachedChatSessions, invalidateChatReadCache, pageCanLoadMore, refreshChatSessions } from '@/runtime/chat-read-cache';
import { useAppNavigate as useNavigate } from '@/hooks/useAppNavigate';
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  Activity, Brain, ListChecks, MessageCircle, Settings,
} from 'lucide-react';
import { useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import {
  captureBrowserContentGeneration,
  isBrowserContentGenerationCurrent,
} from '@/lib/browserContentGeneration';
import { messagesApi, backgroundTasksApi, type ChatSessionListItem } from '@/api';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { CHAT_SESSION_KEY, DEFAULT_USER_ID } from '@/constants';
import { completeChatSessionDeletion } from '@/hooks/chatRetryLifecycle';
import {
  activateRealtimeChatSession,
  activateRealtimeChatSessions,
} from '@/realtime/chat-projection-retirement';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { useChatShellStore, useConversationStore } from '@/stores';
import { useBackgroundTaskStore } from '@/stores/background-tasks';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';
import { useSchedulesStore } from '@/stores/schedules';
import { formatChatClockTime } from '@/domain/chat/timestamps';
import { PersonaHeader } from './PersonaHeader';

const USER_ID = DEFAULT_USER_ID;
const formatSessionTime = (timestamp: number, locale: string): string => {
  return formatChatClockTime(timestamp, locale);
};

const getSessionDisplayLabel = (
  session: ChatSessionListItem,
  fallbackTitle: string,
) => {
  if (session.title_overridden && session.title) {
    return session.title;
  }
  return session.last_user_message_preview || session.title || fallbackTitle;
};

export default function Sidebar() {
  const { t, i18n } = useTranslation('app');
  const collapsed = useChatShellStore((state) => state.sidebarCollapsed);
  const navigate = useNavigate();
  const location = useLocation();
  const currentSessionId = useConversationStore((state) => state.currentSessionId);
  const setCurrentSessionId = useConversationStore((state) => state.setCurrentSessionId);
  const orderedSessionIds = useConversationStore((state) => state.orderedSessionIds);
  const sessionsById = useConversationStore((state) => state.sessionsById);
  const hydrateSessions = useConversationStore((state) => state.hydrateSessions);
  const unreadBySession = useConversationStore((state) => state.unreadBySession);
  const activePanel = useChatShellStore((state) => state.activePanel);
  const setActivePanel = useChatShellStore((state) => state.setActivePanel);
  const clearSettingsNavigationIntent = useChatShellStore((state) => state.clearSettingsNavigationIntent);
  const pendingMemoryCount = usePendingMemoryCountStore((state) => state.totalCount);
  const refreshPendingMemoryCount = usePendingMemoryCountStore((state) => state.refresh);

  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const loadingMoreRef = useRef(false);
  const [sessionReadState, setSessionReadState] = useState<{ stale: boolean; hasMore: boolean } | null>(null);
  const isConversationRoute = location.pathname === '/' || location.pathname === '/chat';
  const isMemoryRoute = location.pathname === '/events' || location.pathname.startsWith('/memory');
  useEffect(() => {
    void refreshPendingMemoryCount();
  }, [refreshPendingMemoryCount]);
  useCenterRefresh(refreshPendingMemoryCount, ['memory', 'notifications', 'profile']);
  const [sessionMenu, setSessionMenu] = useState<{
    sessionId: string;
    x: number;
    y: number;
  } | null>(null);
  const [renameTargetSession, setRenameTargetSession] = useState<ChatSessionListItem | null>(null);
  const [deleteTargetSession, setDeleteTargetSession] = useState<ChatSessionListItem | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [actionPending, setActionPending] = useState(false);
  const sessionMenuRef = useRef<HTMLDivElement>(null);
  const refreshRequestIdRef = useRef(0);
  const sessionCreationPromiseRef = useRef<Promise<string | null> | null>(null);

  const conversationRoute = useRef(isConversationRoute);
  conversationRoute.current = isConversationRoute;
  const refreshSessions = useCallback(async (preferredSessionId?: string | null, initialize = false, allowInitialCreation = false) => {
    const contentGeneration = captureBrowserContentGeneration();
    const requestId = refreshRequestIdRef.current + 1;
    refreshRequestIdRef.current = requestId;
    const requestIsCurrent = () => (
      refreshRequestIdRef.current === requestId
      && isBrowserContentGenerationCurrent(contentGeneration)
    );
    const sessionStorageKey = CHAT_SESSION_KEY(USER_ID);
    const readPersistedSessionId = () => {
      try {
        return window.localStorage.getItem(sessionStorageKey);
      } catch {
        return null;
      }
    };
    const persistSessionId = (sessionId: string | null) => {
      try {
        if (sessionId) {
          window.localStorage.setItem(sessionStorageKey, sessionId);
        } else {
          window.localStorage.removeItem(sessionStorageKey);
        }
      } catch {
        // ignore persistence failures and keep the in-memory selection
      }
    };

    if (initialize) {
      setLoading(true);
      const cached = cachedChatSessions();
      if (cached) {
        setSessionReadState({ stale: cached.stale, hasMore: pageCanLoadMore(cached.data) });
        if (useConversationStore.getState().orderedSessionIds.length === 0) {
          const selectedId = preferredSessionId ?? readPersistedSessionId();
          hydrateSessions(cached.data.sessions, selectedId);
          if (selectedId && cached.data.has_more) setCurrentSessionId(selectedId);
        }
      }
    }
    try {
      const loadSessions = async (
        allowCreate: boolean,
        requestedSessionId: string | null = preferredSessionId ?? null,
      ): Promise<void> => {
        const snapshot = await refreshChatSessions();
        const response = snapshot.data;
        if (!requestIsCurrent()) {
          return;
        }
        setSessionReadState({ stale: false, hasMore: pageCanLoadMore(response) });
        const sessions = [...response.sessions];
        const contentEpoch = getRuntimeConfig().contentEpoch;
        if (sessions.length === 0 && allowCreate && conversationRoute.current && contentEpoch) {
          if (!sessionCreationPromiseRef.current) {
            const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(contentEpoch));
            if (!requestIsCurrent()) return;
            const key = `initial_${Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')}`;
            sessionCreationPromiseRef.current = messagesApi.createNewSession(USER_ID, key)
              .then((created) => String(created.session_id || '').trim() || null)
              .finally(() => {
                sessionCreationPromiseRef.current = null;
              });
          }
          const createdSessionId = await sessionCreationPromiseRef.current;
          if (!requestIsCurrent()) {
            return;
          }
          if (createdSessionId) {
            invalidateChatReadCache(createdSessionId);
            activateRealtimeChatSession(createdSessionId);
            persistSessionId(createdSessionId);
            await loadSessions(false, createdSessionId);
            return;
          }
        }
        if (!requestIsCurrent()) {
          return;
        }
        const latestSessionId = useConversationStore.getState().currentSessionId;
        const persistedSessionId = readPersistedSessionId();
        const selectedId = requestedSessionId || latestSessionId || persistedSessionId;
        // A partial page cannot prove that the selected conversation was deleted.
        if (selectedId && response.has_more && !sessions.some((session) => session.session_id === selectedId)) {
          try {
            const selected = await messagesApi.getSession(USER_ID, selectedId);
            if (!requestIsCurrent()) return;
            sessions.push(selected);
          } catch (error) {
            if (!requestIsCurrent()) return;
            if (!(typeof error === 'object' && error !== null && 'status' in error && error.status === 404)) throw error;
          }
        }
        if (!requestIsCurrent()) return;
        const sessionIds = sessions.map((session) => session.session_id);
        activateRealtimeChatSessions(sessionIds);
        // Selection may have changed while the exact read was in flight.
        const currentSelection = useConversationStore.getState().currentSessionId;
        if (!requestedSessionId && currentSelection && currentSelection !== latestSessionId && !sessionIds.includes(currentSelection)) return;
        const nextSessionId = (
          (requestedSessionId && sessionIds.includes(requestedSessionId) ? requestedSessionId : null)
          || (currentSelection && sessionIds.includes(currentSelection) ? currentSelection : null)
          || (persistedSessionId && sessionIds.includes(persistedSessionId) ? persistedSessionId : null)
          || sessionIds[0]
          || null
        );
        hydrateSessions(sessions, nextSessionId);
        setCurrentSessionId(nextSessionId);
        persistSessionId(nextSessionId);
      };

      await loadSessions(allowInitialCreation);
    } catch {
      // A failed read must not erase the last confirmed session list.
      if (requestIsCurrent()) setSessionReadState((current) => current ? { ...current, stale: true } : current);
    } finally {
      if (refreshRequestIdRef.current === requestId) {
        setLoading(false);
      }
    }
  }, [hydrateSessions, setCurrentSessionId]);

  const loadMoreSessions = useCallback(async () => {
    if (loadingMoreRef.current) return;
    loadingMoreRef.current = true;
    setLoadingMore(true);
    const contentGeneration = captureBrowserContentGeneration();
    const requestId = ++refreshRequestIdRef.current;
    const isCurrent = () => requestId === refreshRequestIdRef.current
      && isBrowserContentGenerationCurrent(contentGeneration);
    try {
      const snapshot = await refreshChatSessions(true);
      if (!isCurrent()) return;
      activateRealtimeChatSessions(snapshot.data.sessions.map((session) => session.session_id));
      const state = useConversationStore.getState();
      const selected = state.currentSessionId ? state.sessionsById[state.currentSessionId] : undefined;
      const items = selected && !snapshot.data.sessions.some((session) => session.session_id === selected.session_id)
        ? [...snapshot.data.sessions, selected] : snapshot.data.sessions;
      hydrateSessions(items, state.currentSessionId);
      setSessionReadState({ stale: false, hasMore: pageCanLoadMore(snapshot.data) });
    } catch {
      if (isCurrent()) toast.error(t('shell.loadSessionsFailed'));
    } finally { loadingMoreRef.current = false; setLoadingMore(false); }
  }, [hydrateSessions, t]);

  useCenterRefresh(() => refreshSessions(), ["messages","sessions","chat"]);

  useEffect(() => {
    void refreshSessions(undefined, true, true);
    return () => { refreshRequestIdRef.current += 1; };
  }, [refreshSessions]);

  const previousRoute = useRef(isConversationRoute);
  useEffect(() => {
    const enteredChat = isConversationRoute && !previousRoute.current;
    previousRoute.current = isConversationRoute;
    if (enteredChat && !useConversationStore.getState().orderedSessionIds.length) {
      void refreshSessions(undefined, true, true);
    }
  }, [refreshSessions, isConversationRoute]);

  useEffect(() => {
    if (!sessionMenu) {
      return undefined;
    }
    const handlePointerDown = (event: MouseEvent) => {
      if (!sessionMenuRef.current?.contains(event.target as Node)) {
        setSessionMenu(null);
      }
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setSessionMenu(null);
      }
    };
    const handleScroll = () => {
      setSessionMenu(null);
    };
    window.addEventListener('mousedown', handlePointerDown);
    window.addEventListener('keydown', handleEscape);
    window.addEventListener('scroll', handleScroll, true);
    return () => {
      window.removeEventListener('mousedown', handlePointerDown);
      window.removeEventListener('keydown', handleEscape);
      window.removeEventListener('scroll', handleScroll, true);
    };
  }, [sessionMenu]);

  const handleCreateSession = async () => {
    const contentGeneration = captureBrowserContentGeneration();
    const operationIsCurrent = () => (
      isBrowserContentGenerationCurrent(contentGeneration)
    );
    try {
      const result = await messagesApi.createNewSession(USER_ID);
      if (!operationIsCurrent()) {
        return;
      }
      if (result.session_id) {
        invalidateChatReadCache(result.session_id);
        activateRealtimeChatSession(result.session_id);
        window.localStorage.setItem(CHAT_SESSION_KEY(USER_ID), result.session_id);
        await refreshSessions(result.session_id);
        if (!operationIsCurrent()) {
          return;
        }
        setActivePanel('conversation');
        navigate('/chat');
      }
    } catch {
      if (operationIsCurrent()) toast.error(t('chat.createSessionFailed'));
    }
  };

  const openSessionMenu = useCallback(
    (sessionId: string, anchorX: number, anchorY: number) => {
      setSessionMenu({
        sessionId,
        x: Math.max(16, anchorX),
        y: Math.max(16, anchorY),
      });
    },
    [],
  );

  const handleRenameSession = useCallback(async () => {
    if (!renameTargetSession) {
      return;
    }
    const nextTitle = renameValue.trim();
    if (!nextTitle) {
      return;
    }
    const contentGeneration = captureBrowserContentGeneration();
    const operationIsCurrent = () => (
      isBrowserContentGenerationCurrent(contentGeneration)
    );
    setActionPending(true);
    try {
      await messagesApi.renameSession(USER_ID, renameTargetSession.session_id, nextTitle);
      if (!operationIsCurrent()) {
        return;
      }
      invalidateChatReadCache(renameTargetSession.session_id);
      await refreshSessions();
      if (!operationIsCurrent()) {
        return;
      }
      setRenameTargetSession(null);
    } finally {
      setActionPending(false);
    }
  }, [refreshSessions, renameTargetSession, renameValue]);

  const handleDeleteSession = useCallback(async () => {
    if (!deleteTargetSession) {
      return;
    }
    const targetSessionId = deleteTargetSession.session_id;
    const contentGeneration = captureBrowserContentGeneration();
    const operationIsCurrent = () => (
      isBrowserContentGenerationCurrent(contentGeneration)
    );
    setActionPending(true);
    let deleteConfirmed = false;
    let cleanupPending = false;
    try {
      const result = await messagesApi.deleteSession(USER_ID, targetSessionId);
      if (!operationIsCurrent()) {
        setActionPending(false);
        return;
      }
      if (
        !result.success
        || String(result.deleted_session_id || '').trim() !== targetSessionId
      ) {
        throw new Error('Session delete request was not completed');
      }
      deleteConfirmed = true;
      cleanupPending = result.cleanup_pending;
    } catch {
      if (operationIsCurrent()) {
        toast.error(t('shell.deleteSessionFailed'));
      }
    }
    if (!operationIsCurrent()) {
      setActionPending(false);
      return;
    }
    if (!deleteConfirmed) {
      setActionPending(false);
      return;
    }

    const wasCurrentSession = (
      useConversationStore.getState().currentSessionId === targetSessionId
    );
    completeChatSessionDeletion(targetSessionId);
    if (cleanupPending) {
      toast.warning(t('shell.deleteSessionCleanupPending'));
    }
    if (wasCurrentSession) {
      setCurrentSessionId(null);
      try {
        window.localStorage.removeItem(CHAT_SESSION_KEY(USER_ID));
      } catch {
        // Keep the in-memory selection authoritative when persistence fails.
      }
    }
    setDeleteTargetSession(null);
    try {
      await refreshSessions();
    } catch {
      // The deletion is already committed locally; the next sync can refresh
      // the remaining session list without misreporting the delete as failed.
    } finally {
      setActionPending(false);
    }
  }, [deleteTargetSession, refreshSessions, setCurrentSessionId, t]);

  const sessionRows = useMemo(() => {
    if (orderedSessionIds.length > 0) {
      return orderedSessionIds
        .map((sessionId) => sessionsById[sessionId])
        .filter(Boolean) as ChatSessionListItem[];
    }
    if (currentSessionId) {
      return [
        {
          session_id: currentSessionId,
          title: t('shell.newChatTitle'),
          last_message_preview: '',
          last_timestamp: 0,
          message_count: 0,
        },
      ];
    }
    return [];
  }, [currentSessionId, orderedSessionIds, sessionsById, t]);
  const totalConversationUnread = useMemo(
    () => Object.values(unreadBySession).reduce((total, count) => total + Math.max(0, Number(count) || 0), 0),
    [unreadBySession],
  );

  const tasksActiveCount = useBackgroundTaskStore((state) => state.activeCount);
  const beginTaskCountRead = useRequestOwner();
  const refreshTaskCount = useCallback(async () => {
    const isCurrent = beginTaskCountRead('active-count');
    const version = useBackgroundTaskStore.getState().mutationVersion;
    try {
      const snapshot = await backgroundTasksApi.list({ userId: USER_ID, limit: 1 });
      if (isCurrent()) useBackgroundTaskStore.getState().receiveActiveCount(snapshot.active_count, version);
    } catch { /* Keep the last count while the center is unavailable. */ }
  }, [beginTaskCountRead]);
  useCenterRefresh(refreshTaskCount, ['background-tasks']);
  useEffect(() => { void refreshTaskCount(); }, [refreshTaskCount]);
  const runningSchedulesCount = useSchedulesStore((state) => state.runningCount);

  if (collapsed) {
    return null;
  }

  const sessionMenuSession = sessionMenu ? sessionsById[sessionMenu.sessionId] : null;
  const openModule = (panel: 'timeline' | 'memory' | 'tasks', path: string) => {
    setActivePanel(panel);
    navigate(path);
  };

  const navButton = (label: string, icon: ReactNode, active: boolean, onClick: () => void, count = 0) => (
    <button type="button" onClick={onClick} aria-label={label} aria-current={active ? 'page' : undefined}
      className={cn(
        'flex h-9 w-full items-center gap-3 rounded-lg px-3 text-left text-[13px] font-medium hover:bg-[hsl(var(--sidebar-hover)/0.56)] focus-visible:ring-2 focus-visible:ring-ring',
        active && 'bg-[hsl(var(--sidebar-active)/0.68)] text-[hsl(var(--sidebar-active-foreground))] dark:bg-[hsl(var(--sidebar-active)/0.74)] dark:font-semibold dark:hover:bg-[hsl(var(--sidebar-active))]',
      )}>
      {icon}<span className="flex-1">{label}</span>
      {count > 0 && <span className="text-xs tabular-nums text-muted-foreground">{Math.min(count, 99)}</span>}
    </button>
  );

  const openConversation = () => {
    setActivePanel('conversation');
    navigate('/chat');
  };

  const renderConversationPanel = () => (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="sidebar-conversation-rail">
      <h2 className="mx-3 px-2 py-1 text-xs font-medium text-muted-foreground">
        {t('shell.recentChats')}
      </h2>

      <div className="flex min-h-0 flex-1 flex-col px-3 py-1">
        {sessionReadState?.stale && <p role="status" className="px-3 pb-2 text-xs text-muted-foreground">{t('shell.cachedSessions')}</p>}
        <div className="min-h-0 flex-1 overflow-y-auto pr-1 scrollbar-thin scrollbar-thumb-border scrollbar-track-transparent">
          {sessionRows.length === 0 ? (
            <div className="rounded-md bg-[hsl(var(--sidebar-tool))] px-3 py-2.5 text-xs leading-5 text-[hsl(var(--sidebar-muted))]">
              {loading ? t('shell.loadingSessions') : t('shell.emptySessions')}
            </div>
          ) : (
            <div className="space-y-0.5">
              {sessionRows.map((session) => {
                const active = isConversationRoute && currentSessionId === session.session_id;
                const unreadCount = unreadBySession[session.session_id] || 0;
                const displayLabel = getSessionDisplayLabel(session, t('shell.newChatTitle'));
                return (
                  <div
                    key={session.session_id}
                    className={cn(
                      'group/session relative flex h-9 items-center rounded-lg transition-colors duration-150 ease-out',
                      active
                        ? 'bg-[hsl(var(--sidebar-active)/0.62)] text-[hsl(var(--sidebar-active-foreground))] dark:bg-[hsl(var(--sidebar-subactive)/0.84)] dark:text-foreground'
                        : 'text-[hsl(var(--sidebar-foreground)/0.88)] hover:bg-[hsl(var(--sidebar-hover)/0.52)] hover:text-[hsl(var(--sidebar-active-foreground))] dark:hover:text-foreground'
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        window.localStorage.setItem(CHAT_SESSION_KEY(USER_ID), session.session_id);
                        setCurrentSessionId(session.session_id);
                        openConversation();
                      }}
                      onContextMenu={(event) => {
                        event.preventDefault();
                        openSessionMenu(session.session_id, event.clientX, event.clientY);
                      }}
                      aria-label={displayLabel}
                      aria-current={active ? 'page' : undefined}
                      className="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2.5 text-left text-[13px] transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--sidebar-ring)/0.18)] dark:focus-visible:ring-inset dark:focus-visible:ring-ring"
                      title={displayLabel}
                    >
                      <span className={cn('min-w-0 flex-1 truncate', active ? 'font-semibold' : 'font-normal')}>
                        {displayLabel}
                      </span>
                      {unreadCount > 0 ? (
                        <span className="inline-flex min-w-5 items-center justify-center rounded-full bg-[hsl(var(--sidebar-badge))] px-1.5 py-0.5 text-[10px] font-medium text-[hsl(var(--sidebar-badge-foreground))]">
                          {Math.min(unreadCount, 99)}
                        </span>
                      ) : null}
                      <span className="shrink-0 text-[11px] tabular-nums text-[hsl(var(--sidebar-muted))] opacity-0 transition-opacity duration-150 group-hover/session:opacity-100 group-focus-within/session:opacity-100">
                        {formatSessionTime(session.last_timestamp, i18n.language)}
                      </span>
                    </button>
                  </div>
                );
              })}
              {sessionReadState?.hasMore && (
                <Button variant="ghost" size="sm" className="w-full" disabled={loadingMore || loading}
                  onClick={() => { void loadMoreSessions(); }}>
                  {t(loadingMore ? 'shell.loadingMoreSessions' : 'shell.loadMoreSessions')}
                </Button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );

  return (
    <aside id="desktop-sidebar" className="relative flex h-full min-h-0 w-[232px] flex-col overflow-hidden bg-[hsl(var(--app-chrome-surface))] pb-2">
      {sessionMenu && sessionMenuSession ? (
        <div
          ref={sessionMenuRef}
          className="fixed z-90 min-w-[160px] rounded-lg bg-[hsl(var(--sidebar-menu))] p-1.5 shadow-[0_14px_36px_hsl(var(--sidebar-shadow)/0.16)]"
          style={{ left: sessionMenu.x, top: sessionMenu.y }}
        >
          <button
            type="button"
            onClick={() => {
              setRenameTargetSession(sessionMenuSession);
              setRenameValue(getSessionDisplayLabel(sessionMenuSession, t('shell.newChatTitle')));
              setSessionMenu(null);
            }}
            className="flex w-full items-center rounded-md px-3 py-2 text-left text-sm text-[hsl(var(--sidebar-active-foreground))] transition-colors hover:bg-[hsl(var(--sidebar-hover))] dark:text-foreground"
          >
            {t('shell.renameSession')}
          </button>
          <button
            type="button"
            onClick={() => {
              setDeleteTargetSession(sessionMenuSession);
              setSessionMenu(null);
            }}
            className="flex w-full items-center rounded-md px-3 py-2 text-left text-sm text-destructive transition-colors hover:bg-destructive/10"
          >
            {t('shell.deleteSession')}
          </button>
        </div>
      ) : null}
      <PersonaHeader onCreateChat={() => { void handleCreateSession(); }} />
      <nav className="mx-3 mb-4 mt-2 space-y-0.5 border-b border-border/50 pb-3">
        {navButton(t('shell.conversation'), <MessageCircle size={16} />, isConversationRoute, openConversation, totalConversationUnread)}
        {navButton(t('shell.timeline'), <Activity size={16} />, location.pathname === '/timeline' || location.pathname.startsWith('/timeline/'), () => openModule('timeline', '/timeline'))}
        {navButton(t('shell.memory'), <Brain size={16} />, isMemoryRoute, () => openModule('memory', '/memory/overview'), pendingMemoryCount ?? 0)}
        {navButton(t('shell.tasks.label'), <ListChecks size={16} />, location.pathname.startsWith('/tasks'), () => openModule('tasks', '/tasks/personal'), tasksActiveCount + runningSchedulesCount)}
      </nav>
      {renderConversationPanel()}
      <div className="mx-3 mt-2 border-t border-border/50 pt-2">
        {navButton(t('shell.settings'), <Settings size={16} />, activePanel === 'settings', () => {
          clearSettingsNavigationIntent();
          setActivePanel('settings');
        })}
      </div>

      <Dialog
        open={Boolean(renameTargetSession)}
        onOpenChange={(open) => {
          if (!open && !actionPending) {
            setRenameTargetSession(null);
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('shell.renameSessionTitle')}</DialogTitle>
            <DialogDescription>{t('shell.renameSessionDescription')}</DialogDescription>
          </DialogHeader>
          <div className="px-6 pb-2">
            <input
              type="text"
              value={renameValue}
              onChange={(event) => setRenameValue(event.target.value)}
              placeholder={t('shell.renameSessionPlaceholder')}
              className="h-11 w-full rounded-lg border border-border/55 bg-background px-3 text-sm outline-hidden transition-colors focus:border-primary/40"
            />
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setRenameTargetSession(null)}
              disabled={actionPending}
            >
              {t('shell.cancel')}
            </Button>
            <Button
              type="button"
              onClick={() => {
                void handleRenameSession();
              }}
              disabled={actionPending || !renameValue.trim()}
            >
              {t('shell.saveRename')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={Boolean(deleteTargetSession)}
        onOpenChange={(open) => {
          if (!open && !actionPending) {
            setDeleteTargetSession(null);
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('shell.deleteSessionTitle')}</DialogTitle>
            <DialogDescription>{t('shell.deleteSessionDescription')}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setDeleteTargetSession(null)}
              disabled={actionPending}
            >
              {t('shell.cancel')}
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => {
                void handleDeleteSession();
              }}
              disabled={actionPending}
            >
              {t('shell.confirmDeleteSession')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </aside>
  );
}
