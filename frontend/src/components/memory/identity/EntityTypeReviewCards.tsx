import { useState } from 'react';
import { ArrowRight, ChevronDown } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { EntityTypeReview, EntityTypeReviewGroup } from '@/api/modules/entityIdentity';
import { Button } from '@/components/ui/button';
import { getEntityTypeLabel } from '@/utils/entity-types';
import { asEventHandler } from '@/utils/as-event-handler';
import { EntityEvidence } from './EntityEvidence';

interface Props {
  reviews: EntityTypeReviewGroup[];
  totalCount?: number;
  hideHeader?: boolean;
  description?: string;
  onKeepAll?: () => Promise<void>;
  busy: boolean;
  onInspect: (review: EntityTypeReview) => void;
  onReject: (group: EntityTypeReviewGroup) => Promise<void>;
}

export function EntityTypeReviewCards({ reviews, totalCount, hideHeader, description, onKeepAll, ...actions }: Props) {
  const { t } = useTranslation('app');
  if (!reviews.length) return null;
  return <section aria-label={t('memory.identity.reviewTitle')} className="space-y-2.5">
    {!hideHeader ? (
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-[14px] font-semibold text-[hsl(var(--memory-title))]">{t('memory.identity.reviewTitle')}</h2>
            <span className="rounded-full bg-[hsl(var(--memory-panel-subtle))] px-2 py-0.5 text-xs tabular-nums text-[hsl(var(--memory-muted))]">{totalCount ?? reviews.length}</span>
          </div>
          {description && <p className="mt-0.5 text-xs text-[hsl(var(--memory-muted))]">{description}</p>}
        </div>
        {onKeepAll && reviews.length > 1 && (
          <Button type="button" variant="outline" size="sm" className="h-7 px-2.5 text-xs" disabled={actions.busy} onClick={asEventHandler(onKeepAll)}>
            {t('memory.identity.keepAllOnPage', { count: reviews.length })}
          </Button>
        )}
      </header>
    ) : null}
    <div className="divide-y divide-[hsl(var(--memory-divider)/0.55)] overflow-hidden rounded-xl border border-[hsl(var(--memory-border)/0.65)] bg-[hsl(var(--memory-panel))]">
      {reviews.map((group) => <EntityReviewRow key={group.entity.entity_id} group={group}
        namesake={reviews.filter((item) => item.entity.canonical_name === group.entity.canonical_name).length > 1}
        {...actions} />)}
    </div>
  </section>;
}

function EntityReviewRow({ group, namesake, busy, onInspect, onReject }: Pick<Props, 'busy' | 'onInspect' | 'onReject'> & { group: EntityTypeReviewGroup; namesake: boolean }) {
  const { t } = useTranslation('app');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const selected = group.proposals.find((proposal) => proposal.review_id === selectedId)
    ?? (group.proposals.length === 1 ? group.proposals[0] : undefined);
  const eventIds = [...new Set(group.proposals.flatMap((proposal) => proposal.evidence_event_ids))];
  const currentType = getEntityTypeLabel(group.entity.entity_type, t);
  const currentLabel = t('memory.identity.currentType', { type: currentType });
  return <article className="px-4 py-3 transition-colors hover:bg-[hsl(var(--memory-panel-subtle)/0.38)]">
    <div className="grid gap-2.5 md:grid-cols-[minmax(0,1fr)_auto] md:items-center md:gap-4">
      <div className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <h3 className="wrap-break-word text-[14px] font-medium leading-snug text-[hsl(var(--memory-title))]">{group.entity.canonical_name}</h3>
          {namesake && <span className="rounded bg-[hsl(var(--memory-panel-subtle))] px-1.5 py-0.5 text-[11px] text-muted-foreground">{t('memory.identity.namesake')}</span>}
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-xs">
          {group.proposals.length === 1 ? (
            <span className="inline-flex items-center gap-1.5 rounded-md bg-[hsl(var(--memory-panel-subtle)/0.75)] px-2 py-0.5">
              <span className="text-muted-foreground">{currentLabel}</span>
              <ArrowRight className="size-3 text-muted-foreground" aria-hidden="true" />
              <span className="font-medium">{t('memory.identity.suggestedType', { type: getEntityTypeLabel(group.proposals[0].proposed_type, t) })}</span>
            </span>
          ) : (
            <fieldset className="inline-flex min-w-0 flex-wrap items-center gap-1.5">
              <legend className="sr-only">{t('memory.identity.chooseType')}</legend>
              <span className="text-muted-foreground">{currentLabel}</span>
              <ArrowRight className="size-3 text-muted-foreground" aria-hidden="true" />
              {group.proposals.map((proposal) => (
                <label key={proposal.review_id} className="inline-flex cursor-pointer items-center gap-1 rounded-md bg-[hsl(var(--memory-panel-subtle)/0.7)] px-2 py-0.5">
                  <input type="radio" name={`type-${group.entity.entity_id}`} checked={selected?.review_id === proposal.review_id}
                    disabled={busy} onChange={() => setSelectedId(proposal.review_id)} className="accent-[hsl(var(--memory-accent))]" />
                  {getEntityTypeLabel(proposal.proposed_type, t)}
                </label>
              ))}
            </fieldset>
          )}
          <span aria-hidden="true" className="text-[hsl(var(--memory-muted)/0.6)]">·</span>
          <button type="button" className="inline-flex items-center gap-1.5 rounded text-xs text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))] focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-ring"
            aria-expanded={evidenceOpen} onClick={() => setEvidenceOpen(!evidenceOpen)}>
            {t('memory.identity.evidence', { count: eventIds.length })}
            <ChevronDown className={`h-3.5 w-3.5 transition-transform ${evidenceOpen ? 'rotate-180' : ''}`} aria-hidden="true" />
          </button>
        </div>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 md:justify-end">
        <Button type="button" variant="ghost" size="sm" className="h-7 px-2.5 text-xs" disabled={busy} onClick={asEventHandler(() => onReject(group))}>{t('memory.identity.keepNamedType', { type: currentType })}</Button>
        <Button type="button" variant="outline" size="sm" className="h-7 px-2.5 text-xs" disabled={busy || !selected} onClick={() => { if (selected) onInspect(selected); }}>
          {selected ? t('memory.identity.acceptNamedType', { type: getEntityTypeLabel(selected.proposed_type, t) }) : t('memory.identity.chooseType')}
        </Button>
      </div>
    </div>
    {evidenceOpen && <div className="mt-2.5 rounded-lg bg-[hsl(var(--memory-panel-subtle)/0.55)] px-3.5 py-3"><EntityEvidence eventIds={eventIds} /></div>}
  </article>;
}
