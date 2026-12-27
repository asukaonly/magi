import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { manualEntriesApi, type ManualEntry } from '@/api/modules/manualEntries';
import { memoryApi, type L1Event } from '@/api/modules/memory';
import { manualSourceOwner } from '@/components/memory/evidence/manualSourceOwner';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { formatOverviewTimestamp } from '../overview/overviewModel';
import { sourceEventPresentation } from './SourceRecentEvents';

interface Props {
  record: L1Event;
  account?: string;
  onClose: () => void;
  onRemoved: (id: string) => void;
}

/** The source list deliberately omits manual entry IDs. Resolve them from governed evidence. */
export function SourceForgetDialog({ record, account, onClose, onRemoved }: Props) {
  const { t, i18n } = useTranslation('app');
  const id = record.event_id;
  const manual = record.source === 'manual_entry';
  const own = useRequestOwner(id);
  const [pending, setPending] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [owner, setOwner] = useState<ManualEntry | 'loading' | 'failed' | null>('loading');

  useEffect(() => {
    if (!manual) return;
    const current = own('manual');
    const resolve = async () => {
      setOwner('loading');
      try {
        const page = await memoryApi.getL1Events({ event_id: id, limit: 1 });
        if (!current()) return;
        const event = page.items.find(item => item.event_id === id);
        const entry = event ? await manualSourceOwner(event) : null;
        if (current()) setOwner(entry);
      } catch {
        if (current()) setOwner('failed');
      }
    };
    void resolve();
  }, [attempt, id, manual, own]);

  const entry = owner && typeof owner === 'object' ? owner : null;
  const remove = async () => {
    if (pending || (manual && !entry)) return;
    const current = own('remove');
    setPending(true);
    try {
      if (manual) {
        if (entry?.l1_event_id !== id) return;
        await manualEntriesApi.remove(entry.entry_id);
      } else {
        await memoryApi.deleteL1Event(id);
      }
      if (!current()) return;
      onRemoved(id);
      toast.success(t('memory.sourcesPage.feedback.forgetEventSuccess'));
    } catch (err) {
      if (current()) toast.error(t('memory.sourcesPage.feedback.forgetEventFailed', {
        message: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      if (current()) setPending(false);
    }
  };
  const action = manual ? 'memory.governance.destructiveConfirm.confirmManualEntry'
    : record.source === 'chat' ? 'memory.governance.destructiveConfirm.confirmChatEvent'
    : 'memory.sourcesPage.detail.forgetEventConfirmAction';
  return <Dialog open onOpenChange={open => { if (!open && !pending) onClose(); }}>
    <DialogContent>
      <DialogHeader>
        <DialogTitle>{t(manual ? action : 'memory.sourcesPage.detail.forgetEventConfirmTitle')}</DialogTitle>
        <DialogDescription>
          {t(manual ? 'memory.governance.destructiveConfirm.manualEntryDescription'
            : record.source === 'chat' ? 'memory.governance.destructiveConfirm.chatEventDescription'
            : 'memory.sourcesPage.detail.forgetEventConfirmDescription')}
        </DialogDescription>
      </DialogHeader>
      <div className="rounded-md bg-muted/40 px-3 py-2 text-sm text-foreground">
        <p className="mb-1 text-xs wrap-anywhere text-muted-foreground">
          {[account, formatOverviewTimestamp(record.timestamp, i18n.language)].filter(Boolean).join(' · ')}
        </p>
        <p className="max-h-[30vh] overflow-auto whitespace-pre-wrap wrap-anywhere">{entry?.body ?? sourceEventPresentation(record).title}</p>
      </div>
      {manual && (owner === 'failed'
        ? <InlineLoadError message={t('memory.evidence.loadFailed')} onRetry={() => setAttempt(previous => previous + 1)} />
        : owner === 'loading' ? <p role="status">{t('memory.identity.loading')}</p>
        : !entry && <p role="alert">{t('memory.evidence.ownerUnavailable')}</p>)}
      <DialogFooter>
        <Button variant="outline" onClick={onClose} disabled={pending}>{t('memory.sourcesPage.detail.forgetCancel')}</Button>
        <Button variant="destructive" onClick={() => { void remove(); }} disabled={pending || (manual && !entry)}>
          {t(action)}
        </Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
