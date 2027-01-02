import { getRuntimeConfig } from '@/runtime/config';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { cachedChatSessions, invalidateChatReadCache, pageCanLoadMore, refreshChatSessions } from '@/runtime/chat-read-cache';
import { useAppNavigate as useNavigate } from '@/hooks/useAppNavigate';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BookOpen, CalendarDays, CircleCheck, MessageSquare, Settings,
} from 'lucide-react';
import { useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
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
import { DropdownMenuItem } from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { PointMenu, type PointMenuAnchor } from '@/components/ui/point-menu';
import { useDialogReturnFocus } from '@/components/ui/useDialogReturnFocus';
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
import {
  formatSessionTooltipTime,
  groupChatSessionsByRecency,
} from '@/domain/chat/session-groups';
import { panelByPathname } from '@/domain/chat/shell-routing';
import { ModuleNavigation } from './ModuleNavigation';
import { PersonaHeader } from './PersonaHeader';
import {
  RecentSessionRow,
  RecentSessions,
  SidebarButton,
  SidebarColumn,
  SidebarNavigation,
  SidebarRail,
} from './SidebarElements';

const USER_ID = DEFAULT_USER_ID;
const persistSessionId = (sessionId: string | null) => {
  const key = CHAT_SESSION_KEY(USER_ID);
  try {
    if (sessionId) window.localStorage.setItem(key, sessionId);
    else window.localStorage.removeItem(key);
  } catch {
    // Keep the in-memory selection authoritative when persistence fails.
  }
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
  const timelineMasked = useChatShellStore((state) => state.timelineDatesOnly);
  const pendingMemoryCount = usePendingMemoryCountStore((state) => state.totalCount);
  const refreshPendingMemoryCount = usePendingMemoryCountStore((state) => state.refresh);

  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const loadingMoreRef = useRef(false);
  const [sessionReadState, setSessionReadState] = useState<{ stale: boolean; hasMore: boolean } | null>(null);
  const activeSection = panelByPathname(location.pathname);
  const isConversationRoute = activeSection === 'conversation';
  const isTimelineRoute = activeSection === 'timeline';
  const isMemoryRoute = activeSection === 'memory';
  const isTasksRoute = activeSection === 'tasks';
  useEffect(() => {
    void refreshPendingMemoryCount();
  }, [refreshPendingMemoryCount]);
  useCenterRefresh(refreshPendingMemoryCount, ['memory', 'notifications', 'profile']);
  const [sessionMenu, setSessionMenu] = useState<{
    sessionId: string;
    anchor: PointMenuAnchor;
  } | null>(null);
  const [renameTargetSession, setRenameTargetSession] = useState<ChatSessionListItem | null>(null);
  const [deleteTargetSession, setDeleteTargetSession] = useState<ChatSessionListItem | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [actionPending, setActionPending] = useState(false);
  const createChatRef = useRef<HTMLButtonElement>(null);
  const recentSessionsRef = useRef<HTMLDivElement>(null);
  const deletedRowIndex = useRef<number | null>(null);
  const sessionDialogFocus = useDialogReturnFocus((event) => {
    const index = deletedRowIndex.current;
    if (index === null) return;
    deletedRowIndex.current = null;
    event.preventDefault();
    if (document.activeElement !== document.body) return;
    // The opener was removed. Prefer its successor, then the previous row, then New chat.
    const rows = recentSessionsRef.current?.querySelectorAll<HTMLButtonElement>('[data-recent-session]');
    const next = rows?.[index] ?? rows?.[rows.length - 1] ?? createChatRef.current;
    next?.focus();
  });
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
        persistSessionId(result.session_id);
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

    const selection = useConversationStore.getState();
    const index = selection.orderedSessionIds.indexOf(targetSessionId);
    deletedRowIndex.current = index;
    completeChatSessionDeletion(targetSessionId);
    if (selection.currentSessionId === targetSessionId) {
      // Give the composer a draft owner before reopening input. A background
      // refresh must still honor any later selection the user makes.
      const remaining = useConversationStore.getState().orderedSessionIds;
      const next = remaining[index] ?? remaining[remaining.length - 1] ?? null;
      setCurrentSessionId(next);
      persistSessionId(next);
    }
    if (cleanupPending) {
      toast.warning(t('shell.deleteSessionCleanupPending'));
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
  const groupedSessions = useMemo(
    () => groupChatSessionsByRecency(sessionRows),
    [sessionRows],
  );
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

  const openConversation = () => {
    setActivePanel('conversation');
    navigate('/chat');
  };

  const renderConversationPanel = () => (
    <RecentSessions
      title={t('shell.recentChats')}
      hideTitle
      listRef={recentSessionsRef}
      status={sessionReadState?.stale && <p role="status" className="px-2.5 pb-2 text-xs text-muted-foreground">{t('shell.cachedSessions')}</p>}
    >
      {sessionRows.length === 0 ? (
        <div className="rounded-md bg-[hsl(var(--sidebar-tool))] px-3 py-2.5 text-xs leading-5 text-[hsl(var(--sidebar-muted))]">
          {loading ? t('shell.loadingSessions') : t('shell.emptySessions')}
        </div>
      ) : (
        <div className="space-y-3">
          {groupedSessions.map((group, groupIndex) => (
            <section key={group.bucket} aria-label={t(`shell.sessionGroups.${group.bucket}`)} className="space-y-0.5">
              <div className={`px-2.5 pb-0.5 text-[11px] font-medium text-muted-foreground/75${groupIndex > 0 ? ' pt-1' : ''}`}>
                {t(`shell.sessionGroups.${group.bucket}`)}
              </div>
              {group.sessions.map((session) => (
                <RecentSessionRow
                  key={session.session_id}
                  active={isConversationRoute && currentSessionId === session.session_id}
                  displayLabel={getSessionDisplayLabel(session, t('shell.newChatTitle'))}
                  timeLabel={formatSessionTooltipTime(session.last_timestamp, group.bucket, i18n.language)}
                  unreadCount={unreadBySession[session.session_id] || 0}
                  menuOpen={sessionMenu?.sessionId === session.session_id}
                  actionsLabel={t('shell.sessionActions')}
                  onSelect={() => {
                    persistSessionId(session.session_id);
                    setCurrentSessionId(session.session_id);
                    openConversation();
                  }}
                  onOpenMenu={(anchor) => setSessionMenu({ sessionId: session.session_id, anchor })}
                />
              ))}
            </section>
          ))}
          {sessionReadState?.hasMore && (
            <Button variant="ghost" size="sm" className="w-full" disabled={loadingMore || loading}
              onClick={() => { void loadMoreSessions(); }}>
              {t(loadingMore ? 'shell.loadingMoreSessions' : 'shell.loadMoreSessions')}
            </Button>
          )}
        </div>
      )}
    </RecentSessions>
  );

  const renderContextualRail = () => {
    if (isConversationRoute) {
      return renderConversationPanel();
    }
    if (isTimelineRoute) {
      if (timelineMasked) {
        return <div className="flex-1" />;
      }
      return (
        <SidebarRail title={t('shell.timeline')} hideTitle testId="sidebar-timeline-rail">
          <ModuleNavigation section="timeline" layout="sidebar" />
        </SidebarRail>
      );
    }
    if (isMemoryRoute) {
      return (
        <SidebarRail title={t('shell.memory')} hideTitle testId="sidebar-memory-rail">
          <ModuleNavigation section="memory" layout="sidebar" />
        </SidebarRail>
      );
    }
    return (
      <SidebarRail title={t('shell.tasks.label')} hideTitle testId="sidebar-tasks-rail">
        <ModuleNavigation section="tasks" layout="sidebar" />
      </SidebarRail>
    );
  };

  const conversationHasActiveSession = isConversationRoute
    && sessionRows.some((session) => session.session_id === currentSessionId);

  return (
    <SidebarColumn id="desktop-sidebar">
      {sessionMenu && sessionMenuSession ? (
        <PointMenu
          key={sessionMenu.sessionId}
          anchor={sessionMenu.anchor}
          label={t('shell.sessionActions')}
          onClose={() => setSessionMenu(null)}
        >
          <DropdownMenuItem onSelect={() => {
            sessionMenu.anchor.trigger.focus({ preventScroll: true });
            setRenameTargetSession(sessionMenuSession);
            setRenameValue(getSessionDisplayLabel(sessionMenuSession, t('shell.newChatTitle')));
          }}>
            {t('shell.renameSession')}
          </DropdownMenuItem>
          <DropdownMenuItem destructive onSelect={() => {
            sessionMenu.anchor.trigger.focus({ preventScroll: true });
            setDeleteTargetSession(sessionMenuSession);
          }}>
            {t('shell.deleteSession')}
          </DropdownMenuItem>
        </PointMenu>
      ) : null}
      <PersonaHeader createChatRef={createChatRef} onCreateChat={() => { void handleCreateSession(); }} />
      <SidebarNavigation>
        <SidebarButton
          label={t('shell.conversation')}
          icon={<MessageSquare size={16} strokeWidth={1.75} />}
          active={isConversationRoute}
          quietActive={conversationHasActiveSession}
          onClick={openConversation}
          count={totalConversationUnread}
        />
        <SidebarButton
          label={t('shell.timeline')}
          icon={<CalendarDays size={16} strokeWidth={1.75} />}
          active={isTimelineRoute}
          quietActive={!timelineMasked}
          onClick={() => openModule('timeline', '/timeline')}
        />
        <SidebarButton
          label={t('shell.memory')}
          icon={<BookOpen size={16} strokeWidth={1.75} />}
          active={isMemoryRoute}
          quietActive
          onClick={() => openModule('memory', '/memory/overview')}
          count={pendingMemoryCount ?? 0}
        />
        <SidebarButton
          label={t('shell.tasks.label')}
          icon={<CircleCheck size={16} strokeWidth={1.75} />}
          active={isTasksRoute}
          quietActive
          onClick={() => openModule('tasks', '/tasks/personal')}
          count={tasksActiveCount + runningSchedulesCount}
        />
      </SidebarNavigation>
      {renderContextualRail()}
      <div className="mx-3 mt-2 border-t border-border/50 pt-2">
        <SidebarButton
          label={t('shell.settings')}
          icon={<Settings size={16} strokeWidth={1.75} />}
          active={activePanel === 'settings'}
          onClick={() => {
            clearSettingsNavigationIntent();
            setActivePanel('settings');
          }}
        />
      </div>

      <Dialog
        open={Boolean(renameTargetSession)}
        onOpenChange={(open) => {
          if (!open && !actionPending) {
            setRenameTargetSession(null);
          }
        }}
      >
        <DialogContent className="max-w-md" dismissLocked={actionPending} {...sessionDialogFocus}>
          <DialogHeader>
            <DialogTitle>{t('shell.renameSessionTitle')}</DialogTitle>
            <DialogDescription>{t('shell.renameSessionDescription')}</DialogDescription>
          </DialogHeader>
          <div className="px-6 pb-2">
            <Input
              aria-label={t('shell.renameSessionTitle')}
              density="comfortable"
              disabled={actionPending}
              type="text"
              value={renameValue}
              onChange={(event) => setRenameValue(event.target.value)}
              placeholder={t('shell.renameSessionPlaceholder')}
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
        <DialogContent className="max-w-md" dismissLocked={actionPending} {...sessionDialogFocus}>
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
    </SidebarColumn>
  );
}
