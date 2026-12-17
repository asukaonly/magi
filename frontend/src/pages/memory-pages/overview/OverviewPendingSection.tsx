import { Link } from 'react-router';
import { Check, ChevronRight, Pencil, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { MEMORY_ACTION_BUTTON_CLASS, MEMORY_SECTION_SURFACE_CLASS } from '../MemoryPageFrame';
import type { PendingOverviewItem } from './overviewModel';

export function OverviewPendingSection({
  items,
  totalPendingCount,
  actionBusyId,
  onAction,
}: {
  items: PendingOverviewItem[];
  totalPendingCount?: number | null;
  actionBusyId: string | null;
  onAction: (item: PendingOverviewItem, action: 'confirmed' | 'rejected' | 'edit') => void;
}) {
  const { t } = useTranslation('app');

  return (
    <section className={MEMORY_SECTION_SURFACE_CLASS}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-lg font-semibold tracking-[-0.015em] text-[hsl(var(--memory-title))]">
          {t('memory.overview.sections.pending')}
        </h2>
        <Link to="/memory/pending" className="inline-flex items-center gap-1 text-xs font-medium text-[hsl(var(--memory-muted))] transition-colors hover:text-[hsl(var(--memory-title))]">
          {totalPendingCount
            ? t('memory.overview.actions.viewAllPending', { count: totalPendingCount })
            : t('memory.overview.actions.openPending')}
          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>
      <div className="mt-2 divide-y divide-border/45">
        {items.map((item) => (
          <div
            key={item.id}
            className="grid gap-3 py-3.5 md:grid-cols-[minmax(0,1fr)_auto] md:items-center"
          >
            <div className="min-w-0">
              <div className="text-sm font-semibold text-[hsl(var(--memory-title))]">{item.title}</div>
              <div className="mt-1 line-clamp-2 text-sm leading-6 text-[hsl(var(--memory-body))]">{item.body}</div>
              <div className="mt-1 text-xs text-[hsl(var(--memory-muted))]">
                {t(`memory.overview.pendingKinds.${item.kind}`)}
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className={MEMORY_ACTION_BUTTON_CLASS}
                aria-label={item.kind === 'assertion'
                  ? t('memory.overview.actions.confirmAssertion')
                  : item.kind === 'review'
                    ? t('memory.overview.actions.confirmReview')
                    : t('memory.overview.actions.confirmStory')}
                disabled={actionBusyId === item.id}
                onClick={() => onAction(item, 'confirmed')}
              >
                <Check className="mr-1 h-3.5 w-3.5" />
                {t('memory.overview.actions.confirm')}
              </Button>
              {item.kind === 'review' ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className={MEMORY_ACTION_BUTTON_CLASS}
                  aria-label={t('memory.overview.actions.editReview')}
                  disabled={actionBusyId === item.id}
                  onClick={() => onAction(item, 'edit')}
                >
                  <Pencil className="mr-1 h-3.5 w-3.5" />
                  {t('memory.overview.actions.edit')}
                </Button>
              ) : null}
              <Button
                type="button"
                variant="outline"
                size="sm"
                className={MEMORY_ACTION_BUTTON_CLASS}
                aria-label={item.kind === 'assertion'
                  ? t('memory.overview.actions.rejectAssertion')
                  : item.kind === 'review'
                    ? t('memory.overview.actions.rejectReview')
                    : t('memory.overview.actions.rejectStory')}
                disabled={actionBusyId === item.id}
                onClick={() => onAction(item, 'rejected')}
              >
                <X className="mr-1 h-3.5 w-3.5" />
                {t('memory.overview.actions.reject')}
              </Button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

export function OverviewPendingCallout({ count }: { count: number }) {
  const { t } = useTranslation('app');
  return (
    <Link to="/memory/pending" data-testid="memory-overview-pending-callout"
      className="group flex items-center justify-between gap-3 rounded-xl border border-[hsl(var(--memory-accent)/0.22)] bg-[hsl(var(--memory-accent-soft)/0.38)] px-4 py-3 text-sm transition-colors hover:bg-[hsl(var(--memory-accent-soft)/0.56)]">
      <span className="text-[hsl(var(--memory-title))]">{t('memory.overview.pendingOverflowCallout', { count })}</span>
      <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[hsl(var(--memory-accent))]">
        {t('memory.overview.actions.reviewPending')}
        <ChevronRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
      </span>
    </Link>
  );
}
