import { ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';

interface MemoryDisclosureProps {
  count: number;
  detailId: string;
  expanded: boolean;
  onToggle: () => void;
}

export function MemoryDisclosure({ count, detailId, expanded, onToggle }: MemoryDisclosureProps) {
  const { t } = useTranslation('app');
  return (
    <button
      type="button"
      aria-controls={detailId}
      aria-expanded={expanded}
      onClick={onToggle}
      className={cn(
        "relative -ml-1.5 inline-flex w-fit items-center gap-1 rounded-md px-1.5 py-1 text-left text-muted-foreground after:absolute after:inset-x-0 after:-inset-y-1.5 after:rounded-md after:content-['']",
        'transition-colors hover:bg-muted/35 hover:text-foreground',
        'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1',
      )}
    >
      <ChevronRight
        className={cn('h-3.5 w-3.5 shrink-0 transition-transform', expanded && 'rotate-90')}
        aria-hidden="true"
      />
      <span>{t('chat.recalledMemories.summary', { count, defaultValue: '{{count}} 条记忆引用' })}</span>
    </button>
  );
}
