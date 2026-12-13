import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { experienceApi, type Suggestion } from '@/api/modules/timelineExperiences';
import { Button } from '@/components/ui/button';
import { formatMemoryTimeRange } from '@/utils/memory-time';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useStartDraft } from './useStartDraft';
import { EvidenceLine, PageFooter } from './Common';
import { usePages } from './usePages';
import type { CalendarReturn } from './navigation';

export function Suggestions({dismissed = false, range, calendar, onCount}: {
  dismissed?: boolean; range?: {start: number; end: number}; calendar?: CalendarReturn; onCount?: (n: number) => void;
}) {
  const { t, i18n } = useTranslation('app');
  const [pending, setPending] = useState(false);
  const scope = JSON.stringify([dismissed, range]);
  const begin = useRequestOwner(scope);
  const draft = useStartDraft(scope);
  const page = usePages(scope, cursor => experienceApi.suggestions(dismissed, range, cursor));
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
  const disabled = pending || draft.busy;
  const items = dismissed ? page.items : page.items.slice(0, 3);
  useEffect(() => {onCount?.(items.length);}, [onCount, items.length]);
  if (range && !items.length && !page.failed) return null;
  return <section className="space-y-2">
    {range && <h2 className="text-sm font-medium text-muted-foreground">{t('timeline.period.highlights')}</h2>}
    {items.map(item => <details key={JSON.stringify([item.input_fingerprint, item.feedback_kind])} className="group border-b py-3">
      <summary className="cursor-pointer text-sm font-medium">
        <span className="wrap-anywhere">{item.title}</span>
        <span className="ml-3 text-xs font-normal text-muted-foreground">{formatMemoryTimeRange(item.time_start, item.time_end, i18n.language)}</span>
        <span className="mt-1 block text-xs font-normal text-muted-foreground">
          {dismissed ? t(`timeline.curate.feedback.${item.feedback_kind}`) : t(`timeline.curate.reason.${item.reason}`, {count: item.event_ids.length})}
        </span>
      </summary>
      <div className="divide-y">{item.evidence.map(record => <EvidenceLine key={record.event_id} item={record}/>)}</div>
      <div className="flex flex-wrap gap-2 pt-2">
        {dismissed ? <Button size="sm" disabled={disabled} onClick={() => void respond(item, 'undo')}>{t('timeline.curate.undo')}</Button> : <>
          <Button size="sm" disabled={disabled} onClick={() => void draft.start({
            suggestion_id: item.suggestion_id, input_fingerprint: item.input_fingerprint,
            target_experience_id: item.target_experience_id, event_ids: item.event_ids,
            time_start:range?.start, time_end:range?.end,
          }, calendar)}>{t(item.target_experience_id ? 'timeline.curate.continue' : 'timeline.curate.review')}</Button>
          {range && <Button variant="ghost" size="sm" disabled={disabled} onClick={() => void respond(item, 'less')}>
            {t('timeline.curate.less')}
          </Button>}
          <Button variant="ghost" size="sm" disabled={disabled} onClick={() => void respond(item, 'dismiss')}>
            {t('timeline.curate.dismiss')}
          </Button>
        </>}
      </div>
    </details>)}
    {!items.length && !page.loading && !page.failed && <p className="py-6 text-sm text-muted-foreground">{t('timeline.curate.noSuggestions')}</p>}
    <PageFooter page={page}/>
  </section>;
}
