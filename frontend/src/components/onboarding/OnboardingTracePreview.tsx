import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { RefreshCw, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { memoryApi, type L1Event } from '@/api/modules/memory';
import { Button } from '@/components/ui/button';
import type { FirstChatHandoffSource } from '@/domain/chat/first-context';
import { asEventHandler } from '@/utils/as-event-handler';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';

export interface OnboardingTracePreviewProps {
  connectedSources: (FirstChatHandoffSource & { connectionId?: string | null })[];
  historyPreparedCount: number;
}

const MAX_PREVIEW_ITEMS = 3;
const SOURCE_BATCH_SIZE = 3;
const MAX_EXCERPT_CHARS = 140;

function formatExcerpt(raw: string): string {
  const collapsed = raw.replace(/\s+/g, ' ').trim();
  if (collapsed.length <= MAX_EXCERPT_CHARS) {
    return collapsed;
  }
  return `${collapsed.slice(0, MAX_EXCERPT_CHARS - 1).trimEnd()}…`;
}

function formatTraceTime(timestamp: number, locale: string): string {
  if (!Number.isFinite(timestamp) || timestamp <= 0) {
    return '';
  }
  const ms = timestamp > 1e12 ? timestamp : timestamp * 1000;
  try {
    return new Intl.DateTimeFormat(locale || undefined, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }).format(new Date(ms));
  } catch {
    return '';
  }
}

interface PreviewQuery {
  source: string;
  connections: string[];
}

async function fetchPreview({ source, connections }: PreviewQuery): Promise<L1Event[]> {
  const page = await memoryApi.getL1Events({ source, limit: MAX_PREVIEW_ITEMS });
  return page.items.filter((event) => {
    if (!event?.event_id || event.source !== source || !event.content?.trim()) return false;
    const connection = event.metadata_json?.source_connection_id;
    return connections.length === 0 || (typeof connection === 'string' && connections.includes(connection));
  });
}

export const OnboardingTracePreview: React.FC<OnboardingTracePreviewProps> = ({
  connectedSources,
  historyPreparedCount,
}) => {
  const { t } = useTranslation('onboarding');
  const bySource = new Map<string, Set<string>>();
  for (const { sourceName, connectionId } of connectedSources) {
    const name = sourceName?.trim();
    if (!name || name === 'chat') continue;
    const connections = bySource.get(name) ?? new Set<string>();
    if (connectionId) connections.add(connectionId);
    bySource.set(name, connections);
  }
  if (historyPreparedCount > 0) bySource.set('history_import', new Set());
  const queries = [...bySource].map(([source, ids]) => ({ source, connections: [...ids] }));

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

function PreviewRecords({ queries, summaryText }: { queries: PreviewQuery[]; summaryText: string }) {
  const { t, i18n } = useTranslation('onboarding');
  const { t: appT } = useTranslation('app');
  // The parent keys this reader by its scope, not by the identity of each render's array.
  const [scope] = useState(queries);
  const [items, setItems] = useState<L1Event[]>([]);
  const [status, setStatus] = useState<'loading' | 'ready' | 'partial' | 'error'>('loading');
  const [deletingIds, setDeletingIds] = useState<Set<string>>(() => new Set());
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setStatus('loading');

    const load = async () => {
      const byId = new Map<string, L1Event>();
      let failed = false;
      for (let offset = 0; offset < scope.length; offset += SOURCE_BATCH_SIZE) {
        const batch = scope.slice(offset, offset + SOURCE_BATCH_SIZE);
        const results = await Promise.allSettled(batch.map(fetchPreview));
        if (cancelled) return;
        for (const result of results) {
          if (result.status === 'rejected') {
            failed = true;
            continue;
          }
          for (const event of result.value) byId.set(event.event_id, event);
        }
      }
      const merged = [...byId.values()]
        .sort((left, right) => right.timestamp - left.timestamp)
        .slice(0, MAX_PREVIEW_ITEMS);
      setItems(merged);
      setStatus(failed ? (merged.length ? 'partial' : 'error') : 'ready');
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [scope, refreshKey]);

  const handleRemove = useCallback(
    async (eventId: string) => {
      setDeletingIds((prev) => new Set(prev).add(eventId));
      try {
        await memoryApi.deleteL1Event(eventId);
        setItems((prev) => prev.filter((item) => item.event_id !== eventId));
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
    [t],
  );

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
          onClick={() => setRefreshKey((value) => value + 1)}
          disabled={status === 'loading'}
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
            onClick={() => setRefreshKey((value) => value + 1)}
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
            const timeLabel = formatTraceTime(item.timestamp, i18n.language);
            return (
              <li
                key={item.event_id}
                className="flex items-start justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                    {item.source ? (
                      <span className="rounded bg-background/80 px-1.5 py-0.5 font-medium text-foreground/80">
                        {getMemorySourceLabel(appT, item.source)}
                      </span>
                    ) : null}
                    {timeLabel ? <span>{timeLabel}</span> : null}
                  </div>
                  <p className="break-words text-xs leading-5 text-foreground/90">
                    {formatExcerpt(item.content)}
                  </p>
                </div>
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
