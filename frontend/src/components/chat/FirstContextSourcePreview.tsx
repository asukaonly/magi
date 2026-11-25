import { useEffect, useMemo, useState } from 'react';
import { RefreshCw, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { memoryApi, type L1Event } from '@/api/modules/memory';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { Button } from '@/components/ui/button';
import { APP_EVENTS } from '@/constants/events';
import type { FirstChatSourceHandoff } from '@/domain/chat/first-context';
import { useAppNavigate } from '@/hooks/useAppNavigate';

const MAX_TRACE_ITEMS = 3;
const MAX_EXCERPT_CHARS = 110;
const MAX_CHIP_EXCERPT_CHARS = 28;

function compactText(raw: string, maxChars: number): string {
  const cleaned = raw.replace(/\s+/g, ' ').trim();
  if (cleaned.length <= maxChars) {
    return cleaned;
  }
  return `${cleaned.slice(0, maxChars - 1).trimEnd()}…`;
}

export interface FirstContextSourcePreviewProps {
  handoff: FirstChatSourceHandoff;
  onAsk: (question: string) => void;
  onDismiss: () => void;
}

export function FirstContextSourcePreview({
  handoff,
  onAsk,
  onDismiss,
}: FirstContextSourcePreviewProps) {
  const { t } = useTranslation('app');
  const navigate = useAppNavigate();
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [items, setItems] = useState<L1Event[]>([]);

  const sourceNamesKey = useMemo(
    () =>
      Array.from(
        new Set(
          handoff.sources
            .map((source) => source.sourceName?.trim() || '')
            .filter(Boolean),
        ),
      )
        .slice(0, 3)
        .join('|'),
    [handoff.sources],
  );

  useEffect(() => {
    let active = true;
    let blocked = false;
    let revision = 0;

    const load = async () => {
      if (!active || blocked) {
        return;
      }
      const owner = ++revision;
      setStatus('loading');
      try {
        const sourceNames = sourceNamesKey ? sourceNamesKey.split('|') : [];
        const requests: Promise<{ items: L1Event[] }>[] = sourceNames.map((source) =>
          memoryApi.getL1Events({ source, limit: MAX_TRACE_ITEMS }),
        );
        if (handoff.historyPreparedCount > 0 || sourceNames.length === 0) {
          requests.push(memoryApi.getL1Events({ limit: 8 }));
        }
        const pages = await Promise.all(requests);
        if (!active || owner !== revision) {
          return;
        }
        const byId = new Map<string, L1Event>();
        for (const page of pages) {
          for (const event of page.items ?? []) {
            if (!event?.event_id || event.source === 'chat' || !event.content?.trim()) {
              continue;
            }
            if (!byId.has(event.event_id)) {
              byId.set(event.event_id, event);
            }
          }
        }
        const merged = [...byId.values()]
          .sort((left, right) => (right.timestamp ?? 0) - (left.timestamp ?? 0))
          .slice(0, MAX_TRACE_ITEMS);
        setItems(merged);
        setStatus('ready');
      } catch {
        if (active && owner === revision) {
          setStatus('error');
        }
      }
    };

    const invalidate = () => {
      blocked = true;
      revision += 1;
      setItems([]);
    };
    const handleMaintenance = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'status' in detail && detail.status === 'idle') {
        blocked = false;
        void load();
      } else {
        invalidate();
      }
    };
    const handleCenterChanged = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'resource' in detail && detail.resource !== 'memory') {
        return;
      }
      void load();
    };

    void load();
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_MAINTENANCE, handleMaintenance);
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, handleCenterChanged);
    return () => {
      active = false;
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_MAINTENANCE, handleMaintenance);
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, handleCenterChanged);
    };
  }, [sourceNamesKey, handoff.historyPreparedCount, attempt]);

  const starterQuestions = useMemo(() => {
    const questions: string[] = [];
    const topItem = items[0];
    if (topItem) {
      questions.push(
        t('chat.firstContextSource.starterWithTrace', {
          excerpt: compactText(topItem.content, MAX_CHIP_EXCERPT_CHARS),
        }),
      );
    } else {
      questions.push(t('chat.firstContextSource.starterImpression'));
    }
    questions.push(t('chat.firstContextSource.starterRecentFocus'));
    questions.push(t('chat.firstContextSource.starterCheckMemory'));
    return questions;
  }, [items, t]);

  return (
    <section
      data-testid="first-context-source-preview"
      className="mb-3 rounded-xl border border-border bg-muted/20 p-4"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm font-medium text-foreground">
            {handoff.kind === 'history'
              ? t('chat.firstContextSource.titleHistory')
              : t('chat.firstContextSource.titleSources')}
          </p>
          <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
            {t('chat.firstContextSource.transparencyHint')}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-xs text-muted-foreground"
            onClick={() => setAttempt((value) => value + 1)}
            disabled={status === 'loading'}
            aria-label={t('chat.firstContextSource.refresh')}
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${status === 'loading' ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-7 gap-1 px-2 text-xs text-muted-foreground"
            onClick={onDismiss}
            aria-label={t('chat.firstContextSource.dismiss')}
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t('chat.firstContextSource.dismiss')}</span>
          </Button>
        </div>
      </div>

      {status === 'loading' ? (
        <p role="status" className="mt-3 text-xs text-muted-foreground">
          {t('chat.firstContextSource.loading')}
        </p>
      ) : status === 'error' ? (
        <div role="alert" className="mt-3 flex items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>{t('chat.firstContextSource.error')}</span>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => setAttempt((value) => value + 1)}
          >
            {t('chat.firstContextSource.refresh')}
          </Button>
        </div>
      ) : items.length === 0 ? (
        <p className="mt-3 text-xs leading-5 text-muted-foreground">
          {t('chat.firstContextSource.syncing')}
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-border/50">
          {items.map((item) => {
            const excerpt = compactText(item.content, MAX_EXCERPT_CHARS);
            return (
              <li key={item.event_id} className="flex items-start justify-between gap-2 py-2 first:pt-0 last:pb-0">
                <div className="min-w-0 space-y-0.5">
                  {item.source ? (
                    <span className="inline-block rounded bg-background/80 px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground">
                      {item.source}
                    </span>
                  ) : null}
                  <p className="text-xs leading-5 text-foreground/90">{excerpt}</p>
                </div>
                <div className="shrink-0">
                  <MemoryEvidenceButton
                    target={{
                      title: excerpt,
                      recordRef: { kind: 'event', id: item.event_id },
                      eventIds: [item.event_id],
                      source: item.source,
                      occurredAt: item.timestamp,
                    }}
                    onChanged={() => setAttempt((value) => value + 1)}
                  />
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        {starterQuestions.map((question) => (
          <Button
            key={question}
            type="button"
            size="sm"
            variant="outline"
            className="h-auto whitespace-normal py-1 text-left text-xs font-normal"
            onClick={() => onAsk(question)}
          >
            {question}
          </Button>
        ))}
      </div>

      <div className="mt-2.5 flex items-center justify-end">
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="h-auto px-0 py-0.5 text-xs text-muted-foreground hover:text-foreground"
          onClick={() => navigate('/memory/sources')}
        >
          {t('chat.firstContextSource.manageSources')}
        </Button>
      </div>
    </section>
  );
}

export default FirstContextSourcePreview;
