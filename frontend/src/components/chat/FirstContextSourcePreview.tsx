import { RefreshCw, Search, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { FirstTraceText, formatExcerpt } from '@/components/memory/FirstTraceText';
import { Button } from '@/components/ui/button';
import type { FirstChatSourceHandoff } from '@/domain/chat/first-context';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { firstTraceScope, useFirstTracePreview } from '@/hooks/useFirstTracePreview';

export interface FirstContextSourcePreviewProps {
  handoff: FirstChatSourceHandoff;
  onAsk: (question: string) => void;
  onDismiss: () => void;
}

export function FirstContextSourcePreview(props: FirstContextSourcePreviewProps) {
  const { sources, historyPreparedCount, historyJobId } = props.handoff;
  const scope = firstTraceScope(sources, historyPreparedCount, historyJobId);
  return <Preview key={JSON.stringify(scope)} scope={scope} {...props} />;
}

function Preview({ scope, handoff, onAsk, onDismiss }: FirstContextSourcePreviewProps & {
  scope: ReturnType<typeof firstTraceScope>;
}) {
  const { t } = useTranslation('app');
  const navigate = useAppNavigate();
  const { items, status, refresh } = useFirstTracePreview(scope);
  if (status === 'blocked') return null;
  const ready = status === 'ready' || status === 'partial';
  const first = ready ? items[0] : undefined;
  if (ready && !first && handoff.kind === 'history') return null;

  return (
    <section data-testid="first-context-source-preview"
      className="mb-2 flex max-h-[min(38dvh,22rem)] flex-col gap-1.5 border-b border-border/70 pb-2">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-medium text-foreground">
            {t(handoff.kind === 'history' ? 'chat.firstContextSource.titleHistory' : 'chat.firstContextSource.titleSources')}
          </p>
          {first && <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
            {t('chat.firstContextSource.transparencyHint')}
          </p>}
        </div>
        <div className="flex shrink-0 items-center">
          <Button type="button" size="sm" variant="ghost" className="h-7 px-2"
            onClick={refresh} disabled={status === 'loading'} aria-label={t('chat.firstContextSource.refresh')}>
            <RefreshCw className={status === 'loading' ? 'size-3.5 animate-spin' : 'size-3.5'} aria-hidden />
          </Button>
          <Button type="button" size="sm" variant="ghost" className="h-7 px-2"
            onClick={onDismiss} aria-label={t('chat.firstContextSource.dismiss')}>
            <X className="size-3.5" aria-hidden />
          </Button>
        </div>
      </div>
      {status === 'loading' && <p role="status" className="text-xs text-muted-foreground">{t('chat.firstContextSource.loading')}</p>}
      {status === 'error' && <p role="alert" className="text-xs text-muted-foreground">{t('chat.firstContextSource.error')}</p>}
      {status === 'partial' && <p role="status" className="text-xs text-muted-foreground">{t('chat.firstContextSource.partial')}</p>}
      {ready && !first && <p className="text-xs text-muted-foreground">{t('chat.firstContextSource.empty')}</p>}
      {first && (
        <ul className="min-h-0 divide-y divide-border/50 overflow-y-auto overscroll-contain">
          {items.map(item => (
            <li key={item.event_id} className="flex flex-wrap items-center gap-2 py-1.5 first:pt-0 last:pb-0">
              <div className="min-w-[min(100%,13rem)] flex-1"><FirstTraceText item={item} /></div>
              <div className="flex shrink-0 items-center gap-1">
                <MemoryEvidenceButton target={{
                  title: formatExcerpt(item.content), recordRef: { kind: 'event', id: item.event_id },
                  eventIds: [item.event_id], source: item.source, occurredAt: item.timestamp,
                }} onChanged={refresh} />
                <Button type="button" variant="outline" size="sm" className="h-7 gap-1 px-2 text-xs"
                  onClick={() => navigate('/memory/recall', { state: { recallEventId: item.event_id } })}>
                  <Search className="size-3.5" aria-hidden />{t('chat.firstContextSource.find')}
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
        {first && <Button type="button" size="sm" variant="ghost" className="mr-auto h-auto whitespace-normal px-1 py-1 text-left text-xs"
          onClick={() => onAsk(t('chat.firstContextSource.starterWithTrace', { excerpt: formatExcerpt(first.content, 28) }))}>
          {t('chat.firstContextSource.draft')}
        </Button>}
        <Button type="button" size="sm" variant="ghost" className="h-auto px-1 py-1 text-xs text-muted-foreground"
          onClick={() => navigate('/memory/sources')}>
          {t('chat.firstContextSource.manageSources')}
        </Button>
      </div>
    </section>
  );
}

export default FirstContextSourcePreview;
