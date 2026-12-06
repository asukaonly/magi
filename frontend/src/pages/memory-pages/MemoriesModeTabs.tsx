import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import { memoryToolbarItemClass } from './MemoryPageFrame';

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
      className="inline-flex shrink-0 items-center gap-1"
    >
      {ITEMS.map((item) => {
        const isCurrent = active === item.id;
        return (
          <Link
            key={item.id}
            to={item.to}
            aria-current={isCurrent ? 'page' : undefined}
            className={memoryToolbarItemClass(isCurrent)}
          >
            {t(item.labelKey)}
          </Link>
        );
      })}
    </nav>
  );
}
