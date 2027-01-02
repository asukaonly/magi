import { Link, useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import { useDeveloperMode } from '@/hooks/useDeveloperMode';
import { memoryTabs } from './memoryTabs';
import { ModuleCount, ModuleTabs, moduleLinkClass } from './TitleBarElements';
import { useBackgroundTaskStore } from '@/stores/background-tasks';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';
import { useChatShellStore } from '@/stores/chat-shell';
import { useSchedulesStore } from '@/stores/schedules';

export type ModuleSection = 'memory' | 'tasks' | 'timeline';

interface Destination {
  label: string;
  path: string;
  related?: readonly string[];
  operator?: boolean;
}

const memoryLinks: Destination[] = [
  ...memoryTabs.map(({ id, label }) => ({
    label, path: `/memory/${id}`, related: id === 'overview' ? ['/memory'] : undefined,
  })),
  { label: 'memory.nav.governance', path: '/memory/governance', operator: true, related: ['/memory/events', '/memory/knowledge', '/memory/skills'] },
];

const timelineLinks: Destination[] = [
  { label: 'timeline.curate.calendar', path: '/timeline' },
  { label: 'timeline.curate.title', path: '/timeline/experiences' },
];

const taskLinks: Destination[] = [
  { label: 'shell.tasks.personal', path: '/tasks/personal', related: ['/tasks'] },
  { label: 'shell.tasks.watches', path: '/tasks/watches' },
  { label: 'shell.tasks.background', path: '/tasks/background', operator: true },
  { label: 'shell.tasks.schedules', path: '/tasks/schedules', operator: true },
  { label: 'shell.tasks.activity', path: '/tasks/schedules/activity', operator: true },
];

function linksForSection(section: ModuleSection): Destination[] {
  return section === 'memory' ? memoryLinks : section === 'timeline' ? timelineLinks : taskLinks;
}

function isLinkActive(link: Destination, path: string): boolean {
  return path === link.path
    || Boolean(link.related?.includes(path))
    || (link.path === '/memory/sources' && path.startsWith('/memory/sources/'))
    || (link.path === '/timeline/experiences' && (path.startsWith('/timeline/experiences/') || path.startsWith('/timeline/drafts/')));
}

export function getActiveModuleLabelKey(section: ModuleSection, pathname: string): string | null {
  const path = pathname.replace(/\/$/, '');
  const matched = linksForSection(section).find((link) => isLinkActive(link, path));
  return matched?.label ?? null;
}

export function ModuleNavigation({
  section,
  layout = 'titlebar',
}: {
  section: ModuleSection;
  layout?: 'titlebar' | 'sidebar';
}) {
  const { t } = useTranslation('app');
  const { pathname } = useLocation();
  const path = pathname.replace(/\/$/, '');
  const developer = useDeveloperMode();
  const resume = useChatShellStore(state => section === 'timeline' ? state.timelinePanel.resume : undefined);
  const pending = usePendingMemoryCountStore((state) => state.totalCount);
  const background = useBackgroundTaskStore((state) => state.activeCount);
  const running = useSchedulesStore((state) => state.runningCount);
  const counts: Record<string, number | null> = {
    '/memory/pending': pending, '/tasks/background': background, '/tasks/schedules/activity': running,
  };
  const visibleLinks = linksForSection(section).filter((link) => !link.operator || developer);
  const navLabel = t(section === 'memory' ? 'shell.memory' : section === 'timeline' ? 'shell.timeline' : 'shell.tasks.label');

  if (layout === 'sidebar') {
    const standardLinks = visibleLinks.filter((link) => !link.operator);
    const operatorLinks = visibleLinks.filter((link) => link.operator);
    const renderSidebarLink = (link: Destination) => {
      const active = isLinkActive(link, path);
      const count = counts[link.path] ?? 0;
      return (
        <Link
          key={link.path}
          to={link.path}
          state={!active && link.path === '/timeline' && resume ? { calendar: resume } : undefined}
          onClick={path === '/timeline' && link.path === '/timeline/experiences'
            ? () => useChatShellStore.getState().timelinePanel.rememberPosition?.() : undefined}
          aria-current={active ? 'page' : undefined}
          aria-label={t(link.label)}
          className={cn(
            'flex h-8.5 items-center justify-between gap-2 rounded-lg px-2.5 text-[13px] transition-colors duration-150 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
            active
              ? 'bg-[hsl(var(--sidebar-active)/0.78)] font-semibold text-[hsl(var(--sidebar-active-foreground))]'
              : 'font-normal text-[hsl(var(--sidebar-foreground)/0.84)] hover:bg-[hsl(var(--sidebar-hover)/0.56)] hover:text-[hsl(var(--sidebar-active-foreground))] dark:hover:text-foreground',
          )}
        >
          <span className="min-w-0 flex-1 truncate">{t(link.label)}</span>
          {count > 0 ? (
            <span className="shrink-0 text-xs tabular-nums text-primary">{Math.min(count, 99)}</span>
          ) : null}
        </Link>
      );
    };

    return (
      <nav aria-label={navLabel} className="space-y-0.5">
        {standardLinks.map(renderSidebarLink)}
        {operatorLinks.length > 0 ? (
          <div className="mt-2 space-y-0.5 border-t border-border/45 pt-2">
            {operatorLinks.map(renderSidebarLink)}
          </div>
        ) : null}
      </nav>
    );
  }

  return (
    <ModuleTabs label={navLabel}>
      {visibleLinks.map((link) => {
        const active = isLinkActive(link, path);
        const count = counts[link.path] ?? 0;
        return (
          <Link key={link.path} to={link.path}
            state={!active && link.path === '/timeline' && resume ? {calendar:resume} : undefined}
            onClick={path === '/timeline' && link.path === '/timeline/experiences'
              ? () => useChatShellStore.getState().timelinePanel.rememberPosition?.() : undefined}
            aria-current={active ? 'page' : undefined} aria-label={t(link.label)}
            className={moduleLinkClass(active)}>
            {t(link.label)}
            <ModuleCount count={count} />
          </Link>
        );
      })}
    </ModuleTabs>
  );
}
