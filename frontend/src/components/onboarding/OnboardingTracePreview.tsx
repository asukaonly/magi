import React, { useCallback, useMemo, useState } from 'react';
import { RefreshCw, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { memoryApi } from '@/api/modules/memory';
import { firstTraceScope, useFirstTracePreview } from '@/hooks/useFirstTracePreview';
import { FirstTraceText } from '@/components/memory/FirstTraceText';
import { Button } from '@/components/ui/button';
import type { FirstChatHandoffSource } from '@/domain/chat/first-context';
import { asEventHandler } from '@/utils/as-event-handler';

export interface OnboardingTracePreviewProps {
  connectedSources: FirstChatHandoffSource[];
  historyPreparedCount: number;
}

export const OnboardingTracePreview: React.FC<OnboardingTracePreviewProps> = ({
  connectedSources,
  historyPreparedCount,
}) => {
  const { t } = useTranslation('onboarding');
  const queries = firstTraceScope(connectedSources, historyPreparedCount);
  const summaryText = useMemo(() => {
    const knownSourceTotal = connectedSources.reduce(
      (sum, source) => sum + (typeof source.syncedCount === 'number' ? source.syncedCount : 0),
      0,
    );
    const hasPendingSource = connectedSources.some((source) => source.syncedCount === null);
    const totalPrepared = knownSourceTotal + historyPreparedCount;

    if (connectedSources.length > 0 && historyPreparedCount > 0) {
      return t('completionPreview.summaryMixed', {
        sources: connectedSources.length,
        count: totalPrepared,
      });
    }
    if (connectedSources.length > 0) {
      if (knownSourceTotal > 0) {
        return t('completionPreview.summarySourcesWithCount', {
          sources: connectedSources.length,
          count: knownSourceTotal,
        });
      }
      return hasPendingSource
        ? t('completionPreview.summarySourcesSyncing', {
            sources: connectedSources.length,
          })
        : t('completionPreview.summarySourcesZero', {
            sources: connectedSources.length,
          });
    }
    return t('completionPreview.summaryHistory', { count: historyPreparedCount });
  }, [connectedSources, historyPreparedCount, t]);

  if (!queries.length) return null;
  return <PreviewRecords key={JSON.stringify(queries)} queries={queries} summaryText={summaryText} />;
};

function PreviewRecords({ queries, summaryText }: { queries: ReturnType<typeof firstTraceScope>; summaryText: string }) {
  const { t } = useTranslation('onboarding');
  const { items, status, refresh, remove } = useFirstTracePreview(queries);
  const [deletingIds, setDeletingIds] = useState<Set<string>>(() => new Set());

  const handleRemove = useCallback(
    async (eventId: string) => {
      setDeletingIds((prev) => new Set(prev).add(eventId));
      try {
        await memoryApi.deleteL1Event(eventId);
        remove(eventId);
      } catch {
        toast.error(t('completionPreview.removeFailed'));
      } finally {
        setDeletingIds((prev) => {
          const next = new Set(prev);
          next.delete(eventId);
          return next;
        });
      }
    },
    [remove, t],
  );

  if (status === 'blocked') return null;
  return (
    <section
      data-testid="onboarding-trace-preview"
      className="mt-5 rounded-xl border border-border/60 bg-muted/25 p-4"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 space-y-0.5">
          <h2 className="text-sm font-medium text-foreground">
            {t('completionPreview.title')}
          </h2>
          <p className="text-xs leading-5 text-muted-foreground">
            {summaryText}
          </p>
        </div>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="h-8 shrink-0 gap-1.5 px-2 text-xs text-muted-foreground"
          onClick={refresh}
          disabled={status === 'loading' || deletingIds.size > 0}
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${status === 'loading' ? 'animate-spin' : ''}`}
            aria-hidden="true"
          />
          {t('completionPreview.refresh')}
        </Button>
      </div>

      {status === 'partial' && (
        <p role="status" className="mt-3 text-xs text-muted-foreground">{t('completionPreview.partial')}</p>
      )}
      {status === 'loading' ? (
        <p role="status" className="mt-3 text-xs text-muted-foreground">
          {t('completionPreview.loading')}
        </p>
      ) : status === 'error' ? (
        <div role="alert" className="mt-3 flex items-center justify-between gap-3 text-xs text-muted-foreground">
          <span>{t('completionPreview.loadFailed')}</span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={refresh}
          >
            {t('emptyState.retry')}
          </Button>
        </div>
      ) : items.length === 0 ? (
        <p className="mt-3 text-xs leading-5 text-muted-foreground">
          {t('completionPreview.empty')}
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-border/50">
          {items.map((item) => {
            const removing = deletingIds.has(item.event_id);
            return (
              <li
                key={item.event_id}
                className="flex items-start justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
              >
                <FirstTraceText item={item} />
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="h-7 shrink-0 gap-1 px-2 text-xs text-muted-foreground hover:text-destructive"
                  disabled={removing}
                  onClick={asEventHandler(() => handleRemove(item.event_id))}
                  aria-label={t('completionPreview.removeItem')}
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t('completionPreview.removeItem')}</span>
                </Button>
              </li>
            );
          })}
        </ul>
      )}
      {(status === 'ready' || status === 'partial') && items.length > 0 && (
        <p className="mt-3 text-xs leading-5 text-muted-foreground">
          {t('completionPreview.trySearch')}
        </p>
      )}
    </section>
  );
}

export default OnboardingTracePreview;
