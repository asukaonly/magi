import { useEffect } from 'react';
import { useLocation } from 'react-router';
import { useChatShellStore, useConversationStore } from '@/stores';
import { isMacPlatform } from '@/lib/platform';
import { cn } from '@/lib/utils';
import { ChevronLeft, ChevronRight, PanelRight, Search } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { panelByPathname } from '@/domain/chat/shell-routing';
import { ChatWorkspacePicker } from './ChatWorkspacePicker';
import { getActiveModuleLabelKey, ModuleNavigation } from './ModuleNavigation';
import { SidebarToggle, titleBarSelectionClass } from './TitleBarElements';
import { DesktopTitleBar } from './DesktopTitleBar';
import { NotificationBell } from './NotificationBell';
import { Calendar } from '@/components/ui/calendar';
import { TimelinePrivacyButton } from '@/components/timeline/TimelinePrivacy';
import { SealedRecords } from '@/components/timeline/album/SealedRecords';
import { OverlaySurfaceProvider } from '@/components/ui/overlay-surface';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';

const SCALE_OPTIONS = ['day', 'week', 'month'] as const;

function TimelineHourControls() {
  const { t } = useTranslation('app');
  const panel = useChatShellStore(state => state.timelinePanel);
  const selected = new Date(panel.viewportStart * 1000);
  const number = (value: number) => String(value).padStart(2, '0');
  const selectHour = (date: Date, hour: number) => {
    const day = `${date.getFullYear()}-${number(date.getMonth() + 1)}-${number(date.getDate())}`;
    panel.onSelectFromDateInput?.(`${day}T${number(hour)}:00`);
  };

  return (
    <div className="flex w-max items-center gap-1">
      <button type="button" onClick={() => panel.onPrevious?.()} aria-label={t('timeline.nav.previous')}
        className={cn('rounded-md p-1.5', titleBarSelectionClass(false))}>
        <ChevronLeft size={16}/>
      </button>
      <Popover>
        <PopoverTrigger asChild>
          <button type="button" id="timeline-review-date"
            className={cn('h-7 rounded-md px-2', titleBarSelectionClass(false))}>
            {panel.dateLabel}
          </button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-auto p-0" onMouseDown={event => event.stopPropagation()}>
          <Calendar mode="single" selected={selected} initialFocus
            onSelect={date => { if (date) selectHour(date, selected.getHours()); }} />
          <div className="border-t border-border px-3 py-2">
            <div className="mb-1.5 text-xs text-muted-foreground">{t('timeline.titlebar.hour')}</div>
            <div className="grid grid-cols-6 gap-1">
              {Array.from({ length: 24 }, (_, hour) => (
                <button key={hour} type="button" onClick={() => selectHour(selected, hour)}
                  aria-pressed={hour === selected.getHours()}
                  className={cn('rounded px-2 py-1 text-xs', titleBarSelectionClass(hour === selected.getHours()))}>
                  {number(hour)}
                </button>
              ))}
            </div>
          </div>
        </PopoverContent>
      </Popover>
      <button type="button" disabled={!panel.canGoNext} onClick={() => panel.onNext?.()} aria-label={t('timeline.nav.next')}
        className={cn('rounded-md p-1.5 disabled:cursor-not-allowed disabled:opacity-30', titleBarSelectionClass(false))}>
        <ChevronRight size={16}/>
      </button>
    </div>
  );
}

function TimelineTitleBarSlot({
  calendar,
  showModuleNav,
  activeTitle,
}: {
  calendar: boolean;
  showModuleNav: boolean;
  activeTitle: string;
}) {
  const { t } = useTranslation('app');
  const panel = useChatShellStore((s) => s.timelinePanel);
  const masked = useChatShellStore(s => s.timelineDatesOnly);

  return (
    <div className="flex h-full min-w-0 flex-1 items-center gap-2 px-2 text-xs">
      <div className="min-w-0 flex-1 overflow-x-auto">
        {calendar && !masked && panel.scale === 'hour' && <TimelineHourControls />}
      </div>
      {/* Center on the window above the compact layout, independent of platform controls. */}
      <div className="shrink-0 min-[960px]:absolute min-[960px]:left-1/2 min-[960px]:-translate-x-1/2">
        {!masked ? (
          showModuleNav ? (
            <ModuleNavigation section="timeline" />
          ) : activeTitle ? (
            <span
              data-testid="module-titlebar-title"
              className="text-[13px] font-medium text-foreground/75"
            >
              {activeTitle}
            </span>
          ) : null
        ) : null}
      </div>
      <div className="flex min-w-0 items-center gap-2 overflow-x-auto min-[960px]:flex-1">
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <TimelinePrivacyButton calendar={calendar}/>
          {calendar && !masked && <>
            <SealedRecords/>
            <div className="flex shrink-0 gap-0.5">
              {SCALE_OPTIONS.map((s) => (
                <button
                  key={s}
                  type="button"
                  aria-pressed={s === panel.scale}
                  data-active={s === panel.scale ? 'true' : 'false'}
                  onClick={() => panel.onScaleChange?.(s)}
                  onMouseDown={(e) => e.stopPropagation()}
                  aria-label={t(`timeline.scale.${s}`)}
                  className={cn(
                    'h-7 min-w-7 rounded-md px-2.5 text-center font-medium',
                    titleBarSelectionClass(s === panel.scale),
                  )}
                >
                  {t(`timeline.scaleShort.${s}`, {
                    defaultValue: t(`timeline.scale.${s}`),
                  })}
                </button>
              ))}
            </div>
            <button type="button" aria-label={t('timeline.find.title')} onMouseDown={event => event.stopPropagation()}
              onClick={() => panel.onOpenHistory?.()} className={cn('shrink-0 rounded-md p-2', titleBarSelectionClass(false))}><Search className="h-4 w-4" /></button>
          </>}
        </div>
      </div>
    </div>
  );
}

/**
 * App-wide title bar. Sits as the first row of MainLayout and spans the
 * full window width so OS chrome (macOS traffic lights, Windows min/max/
 * close) has its own dedicated stripe instead of overlapping content.
 *
 * Native decorations are disabled on Windows/Linux during Tauri setup so
 * only AppWindowControls are shown. macOS keeps titleBarStyle: Overlay.
 *
 * The sidebar toggle and notifications are global. The current route owns
 * the middle slot for module navigation or workspace controls.
 */

export const AppTitleBar = () => {
  const { t } = useTranslation('app');
  const location = useLocation();
  const isMac = isMacPlatform();

  const portraitRailOpen = useChatShellStore((s) => s.portraitRailOpen);
  const setPortraitRailOpen = useChatShellStore((s) => s.setPortraitRailOpen);
  const currentSessionId = useConversationStore((s) => s.currentSessionId);
  const currentSession = useConversationStore((s) => (
    s.currentSessionId ? s.sessionsById[s.currentSessionId] : undefined
  ));
  const section = panelByPathname(location.pathname);
  const chatChromeVisible = section === 'conversation' && Boolean(currentSessionId);
  const chatSessionTitle = currentSession
    ? (currentSession.title_overridden && currentSession.title
      ? currentSession.title
      : currentSession.last_user_message_preview || currentSession.title || '').trim()
    : '';

  const sidebarCollapsed = useChatShellStore((state) => state.sidebarCollapsed);
  const toggleSidebar = useChatShellStore((state) => state.toggleSidebar);
  const activeModuleTitle = section === 'timeline' || section === 'memory' || section === 'tasks'
    ? (() => {
      const labelKey = getActiveModuleLabelKey(section, location.pathname);
      return labelKey ? t(labelKey) : '';
    })()
    : '';
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.isComposing || (event.key !== '\\' && event.code !== 'Backslash')
          || !(isMac ? event.metaKey : event.ctrlKey) || event.shiftKey || event.altKey
          || document.querySelector('[role="dialog"][data-state="open"]')) return;
      event.preventDefault();
      toggleSidebar();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isMac, toggleSidebar]);

  return (
    <DesktopTitleBar>
      <SidebarToggle collapsed={sidebarCollapsed} onToggle={toggleSidebar} />
      {section === 'timeline' ? (
        <OverlaySurfaceProvider value="timeline-reading-surface">
          <TimelineTitleBarSlot
            calendar={location.pathname.replace(/\/$/, '') === '/timeline'}
            showModuleNav={sidebarCollapsed}
            activeTitle={activeModuleTitle}
          />
        </OverlaySurfaceProvider>
      ) : section === 'memory' || section === 'tasks' ? (
        sidebarCollapsed ? (
          <ModuleNavigation section={section} />
        ) : (
          <div className="flex min-w-0 flex-1 items-center justify-center px-3">
            {activeModuleTitle ? (
              <span
                data-testid="module-titlebar-title"
                className="max-w-[min(42vw,26rem)] truncate text-[13px] font-medium text-foreground/75"
              >
                {activeModuleTitle}
              </span>
            ) : null}
          </div>
        )
      ) : (
        <>
          <div className="flex min-w-0 flex-1 items-center justify-center px-3">
            {chatChromeVisible && chatSessionTitle ? (
              <span
                data-testid="chat-titlebar-session-title"
                title={chatSessionTitle}
                className="max-w-[min(42vw,26rem)] truncate text-[13px] font-medium text-foreground/75"
              >
                {chatSessionTitle}
              </span>
            ) : null}
          </div>

          {/* Interactive actions are excluded from dragging by DesktopTitleBar. */}
          <div className="flex shrink-0 items-center gap-1 pr-1.5">
            {chatChromeVisible ? (
              <>
                <ChatWorkspacePicker />
                <button
                  type="button"
                  onClick={() => setPortraitRailOpen(!portraitRailOpen)}
                  aria-label={t('chat.portrait.toggleAria')}
                  aria-pressed={portraitRailOpen}
                  title={t('chat.portrait.toggleAria')}
                  data-testid="chat-portrait-toggle"
                  className={cn(
                    'flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors',
                    'hover:bg-[hsl(var(--sidebar-hover)/0.62)] hover:text-foreground',
                    portraitRailOpen && 'bg-[hsl(var(--sidebar-active)/0.58)] text-foreground',
                  )}
                >
                  <PanelRight className="h-4 w-4" />
                </button>
              </>
            ) : null}
          </div>
        </>
      )}

      {/* Keep the notification badge clear of the window controls. */}
      <div data-testid="tour-target-bell" className={cn('flex shrink-0 items-center', isMac ? 'pr-3.5' : 'pr-2')}>
        <NotificationBell />
      </div>
    </DesktopTitleBar>
  );
};
