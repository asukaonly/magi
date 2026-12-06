import { useTranslation } from 'react-i18next';
import { MessageCircle, NotebookPen } from 'lucide-react';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import { PluginIcon } from '@/components/plugins/PluginIcon';
import { cn } from '@/lib/utils';
import { MEMORY_EMPTY_PANEL_CLASS } from '../MemoryPageFrame';
import type { SourceCoverageRow } from '../overview/overviewModel';
import { normalizeSourceKey } from './sourceLedger';

const CONVERSATION_SOURCE_KEYS = new Set([
  'chat',
  'chat_projector',
  'conversation',
]);

const MANUAL_ENTRY_SOURCE_KEYS = new Set([
  'manual_entry',
  'manual_journal',
]);

export function SourceIcon({
  row,
  className,
  iconClassName,
}: {
  row: Pick<SourceCoverageRow, 'key' | 'icon'>;
  className?: string;
  iconClassName?: string;
}) {
  const iconClasses = cn('h-6 w-6 text-[hsl(var(--memory-body))]', iconClassName);
  const normalizedKey = normalizeSourceKey(row.key);
  const isConversationSource = CONVERSATION_SOURCE_KEYS.has(normalizedKey);
  const isManualEntrySource = MANUAL_ENTRY_SOURCE_KEYS.has(normalizedKey);

  return (
    <span className={cn(
      'flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-[hsl(var(--memory-panel-subtle)/0.72)]',
      className
    )}>
      {isConversationSource ? (
        <MessageCircle
          data-testid="memory-source-conversation-icon"
          className={iconClasses}
          aria-hidden="true"
        />
      ) : isManualEntrySource ? (
        <NotebookPen
          data-testid="memory-source-manual-icon"
          className={iconClasses}
          aria-hidden="true"
        />
      ) : (
        <PluginIcon
          iconId={row.icon}
          className={iconClasses}
        />
      )}
    </span>
  );
}

export function MemorySourcesLoading() {
  const { t } = useTranslation('app');
  return (
    <section className={MEMORY_EMPTY_PANEL_CLASS}>
      <div className="flex items-center gap-2">
        <LoadingSpinner className="h-4 w-4" />
        <span>{t('memory.sourcesPage.loading')}</span>
      </div>
    </section>
  );
}
