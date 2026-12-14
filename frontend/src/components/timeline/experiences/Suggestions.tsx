import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { experienceApi, type Suggestion } from '@/api/modules/timelineExperiences';
import { Button } from '@/components/ui/button';
import { formatMemoryTimeRange } from '@/utils/memory-time';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useStartDraft } from './useStartDraft';
import { deferSuggestionRefresh, useSuggestionRevision } from './suggestionRefresh';
import { EvidenceLine, PageFooter } from './Common';
import { usePages } from './usePages';
import type { CalendarReturn } from './navigation';

const CHUNK_SIZE = 12;

function SuggestionRecords({item}: {item: Suggestion}) {
  const {t} = useTranslation('app');
  const [limit, setLimit] = useState(CHUNK_SIZE);
  return <div className="divide-y">
    {item.evidence.slice(0, limit).map(record => <EvidenceLine key={record.event_id} item={record}/>)}
    {limit < item.evidence.length && <Button size="sm" variant="ghost"
      onClick={() => setLimit(current => current + CHUNK_SIZE)}>{t('timeline.find.more')}</Button>}
  </div>;
}

export function Suggestions({dismissed = false, preview = false, range, calendar, targetExperienceId, children}: {
  dismissed?: boolean;
  preview?: boolean;
  range?: {start: number; end: number; timezone?: string};
  calendar?: CalendarReturn;
  targetExperienceId?: string;
  children?: (match: Suggestion | undefined) => ReactNode;
}) {
  const { t } = useTranslation('app');
  const [pending, setPending] = useState(false);
  const scope = JSON.stringify([dismissed, range, targetExperienceId]);
  const begin = useRequestOwner(scope);
  const draft = useStartDraft(scope);
  const revision = useSuggestionRevision();
  const page = usePages(`${scope}:${revision}`,
    cursor => experienceApi.suggestions(dismissed, range, cursor, targetExperienceId), 1, deferSuggestionRefresh);
  useEffect(() => {setPending(false);}, [scope]);
  const respond = async (item: Suggestion, action: 'dismiss' | 'undo' | 'less') => {
    const current = begin(JSON.stringify([item.input_fingerprint, action === 'undo' ? item.feedback_kind : action]));
    setPending(true);
    try {
      await experienceApi.feedback(item, action);
      if (!current()) return;
      page.reload();
      if (action !== 'undo') toast(t(`timeline.curate.feedback.${action}`), {action: {
        label: t('timeline.curate.undo'), onClick: () => {if (current()) void respond({...item, feedback_kind: action}, 'undo');},
      }});
    } catch {
      if (current()) toast.error(t('timeline.curate.failed'));
    } finally { if (current()) setPending(false); }
  };
  const open = (item: Suggestion, includeRelated = false) => {
    void draft.start({
      suggestion_id: item.suggestion_id, input_fingerprint: item.input_fingerprint,
      target_experience_id: item.target_experience_id, event_ids: item.event_ids,
      time_start:range?.start, time_end:range?.end,
      ...(includeRelated ? {include_related: true} : {}),
    }, calendar, targetExperienceId);
  };
  const disabled = pending || draft.busy;
  const items = dismissed ? page.items : page.items.slice(0, preview ? 1 : 3);
  const reading = children?.(items.find(item => item.comparison));
  const embedded = Boolean(range || targetExperienceId || preview);
  if (embedded && !items.length && !page.failed) return <>{reading}</>;
  return <>{reading}<section className={embedded ? 'mt-8 space-y-2 border-t border-border/60 pt-5' : 'space-y-2'}>
    {embedded && <h2 className="text-sm font-medium text-muted-foreground">
      {t(targetExperienceId ? 'timeline.readPeriod.updates' : 'timeline.curate.filters.suggestions')}
    </h2>}
    {items.map(item => <SuggestionRow key={JSON.stringify([item.input_fingerprint, item.feedback_kind])}
      item={item} showTarget={!targetExperienceId} dismissed={dismissed}>
      <div className="flex flex-wrap gap-2 pt-2">
        {dismissed ? <Button size="sm" disabled={disabled} onClick={() => void respond(item, 'undo')}>{t('timeline.curate.undo')}</Button> : <>
          <Button size="sm" disabled={disabled} onClick={() => open(item)}>
            {t(item.outside_count ? 'timeline.curate.reviewPeriod' : item.target_experience_id ? 'timeline.curate.continue' : 'timeline.curate.review',
              {count:item.event_ids.length})}
          </Button>
          {item.outside_count && <Button size="sm" variant="outline" disabled={disabled} onClick={() => open(item, true)}>
            {t('timeline.curate.includeRelated', {count:item.outside_count})}
          </Button>}
          {item.outside_count && <span className="w-full text-xs text-muted-foreground">{t('timeline.curate.feedbackPeriod')}</span>}
          {range && <Button variant="ghost" size="sm" disabled={disabled} onClick={() => void respond(item, 'less')}>
            {t('timeline.curate.less')}
          </Button>}
          <Button variant="ghost" size="sm" disabled={disabled} onClick={() => void respond(item, 'dismiss')}>
            {t('timeline.curate.dismiss')}
          </Button>
        </>}
      </div>
    </SuggestionRow>)}
    {!items.length && !page.loading && !page.failed && <p className="py-6 text-sm text-muted-foreground">{t('timeline.curate.noSuggestions')}</p>}
    <PageFooter page={page}/>
  </section></>;
}

function SuggestionRow({item, showTarget, dismissed, children}: {
  item: Suggestion; showTarget: boolean; dismissed: boolean; children: ReactNode;
}) {
  const { t, i18n } = useTranslation('app');
  const [open, setOpen] = useState(false);
  return <details className="group border-b py-3" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer text-sm font-medium">
      {item.target_experience_title && showTarget && <span className="mr-2 text-primary wrap-anywhere">{item.target_experience_title}</span>}
      <span className="wrap-anywhere">{item.title}</span>
      <span className="ml-3 text-xs font-normal text-muted-foreground">{formatMemoryTimeRange(item.time_start, item.time_end === item.time_start ? null : item.time_end, i18n.language)}</span>
      <span className="mt-1 block text-xs font-normal text-muted-foreground">
        {dismissed ? t(`timeline.curate.feedback.${item.feedback_kind}`) : item.outside_count
          ? t('timeline.curate.periodCount', {count:item.event_ids.length, other:item.outside_count})
          : t(`timeline.curate.reason.${item.reason}`, {count: item.event_ids.length})}
      </span>
    </summary>
    {open && <SuggestionRecords item={item}/>}
    {children}
  </details>;
}
