import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';

interface MemoriesModeTabsProps {
  active: 'stories' | 'episodes';
}

const ITEMS: Array<{
  id: 'stories' | 'episodes';
  to: string;
  labelKey: string;
}> = [
  { id: 'stories', to: '/memory/stories', labelKey: 'memory.memoriesTabs.stories' },
  { id: 'episodes', to: '/memory/episodes', labelKey: 'memory.memoriesTabs.episodes' },
];

export function MemoriesModeTabs({ active }: MemoriesModeTabsProps) {
  const { t } = useTranslation('app');

  return (
    <nav
      aria-label={t('memory.nav.memories')}
      data-testid="memories-mode-tabs"
      className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-[hsl(var(--memory-panel-subtle)/0.7)] p-1"
    >
      {ITEMS.map((item) => {
        const isCurrent = active === item.id;
        return (
          <Link
            key={item.id}
            to={item.to}
            aria-current={isCurrent ? 'page' : undefined}
            className={cn(
              'inline-flex h-8 items-center rounded-md px-3.5 text-sm transition-colors',
              isCurrent
                ? 'bg-[hsl(var(--memory-panel-elevated))] font-semibold text-[hsl(var(--memory-title))] shadow-xs'
                : 'font-medium text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))]'
            )}
          >
            {t(item.labelKey)}
          </Link>
        );
      })}
    </nav>
  );
}
