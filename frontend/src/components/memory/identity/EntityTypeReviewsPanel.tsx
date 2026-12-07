import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { toApiClientError } from '@/api/client';
import { entityIdentityApi, type EntityTypeReview, type EntityTypeReviewGroup, type IdentityWire } from '@/api/modules/entityIdentity';
import { Button } from '@/components/ui/button';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { asEventHandler } from '@/utils/as-event-handler';
import { EntityTypeReviewCards } from './EntityTypeReviewCards';

const PAGE_SIZE = 25;

export function EntityTypeReviewsPanel({ onInspect, onChanged }: {
  onInspect: (review: EntityTypeReview) => void;
  onChanged?: () => void;
}) {
  const { t } = useTranslation('app');
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<IdentityWire<'EntityTypeReviewGroups'> | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const writing = useRef(false);
  const own = useRequestOwner('entity-type-reviews');

  const load = useCallback(async () => {
    const current = own('page');
    setLoading(true);
    setError(false);
    try {
      const page = await entityIdentityApi.reviews(offset);
      if (!current()) return;
      const lastOffset = Math.floor(Math.max(0, page.total - 1) / PAGE_SIZE) * PAGE_SIZE;
      if (offset > lastOffset) {
        setData(null);
        setOffset(lastOffset);
      } else {
        setData(page);
      }
    } catch {
      if (current()) { setError(true); setData(null); }
    } finally {
      if (current()) setLoading(false);
    }
  }, [offset, own]);

  useEffect(() => { void load(); }, [load]);

  const keep = async (group?: EntityTypeReviewGroup) => {
    if (writing.current || loading || !data?.items.length) return;
    const current = own('decision');
    writing.current = true;
    setBusy(true);
    try {
      if (group) {
        await entityIdentityApi.keep(group);
      } else {
        const result = await entityIdentityApi.keepBatch(data.items);
        if (current()) toast.success(t('memory.identity.keepAllSucceeded', { count: result.kept_entity_count }));
      }
      if (current()) {
        onChanged?.();
        await load();
      }
    } catch (cause) {
      if (current()) {
        toast.error(t(group ? 'memory.identity.rejectFailed' : 'memory.identity.keepAllFailed'));
        if (toApiClientError(cause).status === 409 || !group) await load();
      }
    } finally {
      writing.current = false;
      if (current()) setBusy(false);
    }
  };

  const disabled = loading || busy;
  return data?.items.length ? (
    <div className="space-y-2.5">
      <EntityTypeReviewCards reviews={data.items} totalCount={data.total} description={t('memory.identity.reviewHelp')}
        busy={disabled} onInspect={onInspect} onReject={keep} onKeepAll={() => keep()} />
      {data.total > PAGE_SIZE && (
        <div className="flex gap-2">
          <Button variant="outline" size="sm" disabled={disabled || offset === 0} onClick={() => setOffset(offset - PAGE_SIZE)}>{t('memory.identity.previous')}</Button>
          <Button variant="outline" size="sm" disabled={disabled || offset + PAGE_SIZE >= data.total} onClick={() => setOffset(offset + PAGE_SIZE)}>{t('memory.identity.next')}</Button>
        </div>
      )}
    </div>
  ) : (
    <section aria-label={t('memory.identity.reviewTitle')} className="space-y-2 rounded-xl border p-4">
      <h2 className="text-sm font-semibold">{t('memory.identity.reviewTitle')}</h2>
      {error ? (
        <div role="alert" className="flex items-center gap-2 text-sm">
          {t('memory.identity.searchFailed')}
          <Button variant="outline" size="sm" onClick={asEventHandler(load)}>{t('common.retry')}</Button>
        </div>
      ) : <p role="status" className="text-xs text-muted-foreground">{t(loading ? 'common.loading' : 'memory.identity.reviewEmpty')}</p>}
    </section>
  );
}
