import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUpRight, BellDot, CircleCheck, Hourglass } from 'lucide-react';
import { personalTasksApi, type PersonalReview } from '@/api/modules/personalTasks';
import { Button } from '@/components/ui/button';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { useAppNavigate } from '@/hooks/useAppNavigate';

type Props = {
  disabled: boolean;
  onSelect: (id: string) => void;
  onView: (view: string) => void;
  onRetry: () => void;
};

export function PersonalTaskReview({disabled, onSelect, onView, onRetry}: Props) {
  const {t} = useTranslation('app');
  const navigate = useAppNavigate();
  const [review, setReview] = useState<PersonalReview | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void personalTasksApi.review(controller.signal).then(result => {
      if (!controller.signal.aborted) setReview(result);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, []);

  if (failed) return <InlineLoadError message={t('personalTasks.brief.failed')} onRetry={onRetry} />;
  if (!review) return <p role="status" className="text-sm text-muted-foreground">{t('personalTasks.loading')}</p>;

  const groups = [
    {view: 'next', icon: CircleCheck, label: 'mine', items: review.my_turn},
    {view: 'waiting', icon: Hourglass, label: 'waiting', items: review.waiting},
    {view: 'watches', icon: BellDot, label: 'changed', items: review.changes},
  ] as const;
  return (
    <dl className="divide-y divide-border/60 rounded-xl border border-border/70 px-4 text-sm">
      {groups.map(({view, icon: Icon, label, items}) => (
        <div key={view} className="grid gap-2 py-3 sm:grid-cols-[9rem_minmax(0,1fr)]">
          <dt className="flex items-center gap-2 self-start font-medium sm:py-1">
            <Icon aria-hidden className="size-4 shrink-0 text-muted-foreground" />
            {t(`personalTasks.brief.${label}`)}
          </dt>
          <dd className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1">
            {items.map(item => (
              <button type="button" key={item.id} disabled={disabled}
                className="group flex min-w-0 max-w-full items-center gap-1 rounded-sm py-1 text-left text-primary hover:underline focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                onClick={() => view === 'watches' ? navigate(`/tasks/watches?watch=${encodeURIComponent(item.id)}`) : onSelect(item.id)}>
                <span className="line-clamp-2 text-pretty break-words">
                  {item.title}{'summary' in item && typeof item.summary === 'string' && item.title !== item.summary &&
                    <span className="ml-2 text-foreground">{item.summary}</span>}
                </span>
                <ArrowUpRight className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
              </button>
            ))}
            {items.length === 0 && !review.more.includes(view) &&
              <span className="text-muted-foreground">{t(view === 'watches' ? 'personalTasks.brief.unconfirmed' : 'personalTasks.brief.empty')}</span>}
            {review.more.includes(view) &&
              <Button type="button" variant="ghost" size="sm" disabled={disabled}
                aria-label={t('personalTasks.brief.moreLabel', {group: t(`personalTasks.brief.${label}`)})}
                onClick={() => view === 'watches' ? navigate('/tasks/watches') : onView(view)}>
                {t('personalTasks.brief.more')}
              </Button>}
          </dd>
        </div>
      ))}
    </dl>
  );
}
