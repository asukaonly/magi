import { Link, useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { useDeveloperMode } from '@/hooks/useDeveloperMode';
import { ModuleTabs, moduleLinkClass } from './TitleBarElements';
import { useBackgroundTaskStore } from '@/stores/background-tasks';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';
import { useChatShellStore } from '@/stores/chat-shell';
import { useSchedulesStore } from '@/stores/schedules';

interface Destination {
  label: string;
  path: string;
  related?: readonly string[];
  operator?: boolean;
}

const memoryLinks: Destination[] = [
  { label: 'memory.nav.overview', path: '/memory/overview', related: ['/memory'] },
  { label: 'memory.nav.portrait', path: '/memory/portrait' },
  { label: 'memory.nav.pending', path: '/memory/pending' },
  { label: 'memory.nav.memories', path: '/memory/stories' },
  { label: 'memory.nav.recall', path: '/memory/recall' },
  { label: 'memory.nav.sources', path: '/memory/sources' },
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

export function ModuleNavigation({ section }: { section: 'memory' | 'tasks' | 'timeline' }) {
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
  const links = section === 'memory' ? memoryLinks : section === 'timeline' ? timelineLinks : taskLinks;
  return (
    <ModuleTabs label={t(section === 'memory' ? 'shell.memory' : section === 'timeline' ? 'shell.timeline' : 'shell.tasks.label')}>
      {links.filter((link) => !link.operator || developer).map((link) => {
        const active = path === link.path || link.related?.includes(path)
          || (link.path === '/memory/sources' && path.startsWith('/memory/sources/'))
          || (link.path === '/timeline/experiences' && (path.startsWith('/timeline/experiences/') || path.startsWith('/timeline/drafts/')));
        const count = counts[link.path] ?? 0;
        return (
          <Link key={link.path} to={link.path}
            state={!active && link.path === '/timeline' && resume ? {calendar:resume} : undefined}
            onClick={path === '/timeline' && link.path === '/timeline/experiences'
              ? () => useChatShellStore.getState().timelinePanel.rememberPosition?.() : undefined}
            aria-current={active ? 'page' : undefined} aria-label={t(link.label)}
            className={moduleLinkClass(active)}>
            {t(link.label)}
            {count > 0 && <span className="text-xs tabular-nums text-primary">{Math.min(count, 99)}</span>}
          </Link>
        );
      })}
    </ModuleTabs>
  );
}
