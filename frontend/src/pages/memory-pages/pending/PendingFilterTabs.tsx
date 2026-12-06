import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import type { PendingFilter, PendingFilterOption } from './pendingModel';

export function PendingFilterTabs({
  options,
  activeFilter,
  onChange,
}: {
  options: PendingFilterOption[];
  activeFilter: PendingFilter;
  onChange: (filter: PendingFilter) => void;
}) {
  const { t } = useTranslation('app');
  if (options.length === 0) return null;

  return (
    <div
      role="group"
      aria-label={t('memory.nav.pending')}
      data-testid="pending-filter-pills"
      className="flex min-w-0 flex-wrap items-center gap-1.5"
    >
      {options.map((option) => {
        const selected = activeFilter === option.key;
        return (
          <button
            key={option.key}
            type="button"
            aria-pressed={selected}
            className={cn(
              'inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 text-[13px] transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.24)]',
              selected
                ? 'bg-[hsl(var(--memory-accent-soft)/0.65)] font-medium text-[hsl(var(--memory-title))]'
                : 'font-medium text-[hsl(var(--memory-muted))] hover:bg-[hsl(var(--memory-panel-subtle)/0.65)] hover:text-[hsl(var(--memory-title))]'
            )}
            onClick={() => onChange(option.key)}
          >
            <span>{t(option.labelKey)}</span>
            <span className={cn(
              'text-xs tabular-nums',
              selected ? 'text-[hsl(var(--memory-title)/0.75)]' : 'text-[hsl(var(--memory-muted)/0.8)]'
            )}>
              {option.count}
            </span>
          </button>
        );
      })}
    </div>
  );
}
