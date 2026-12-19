import React from 'react';
import { useTranslation } from 'react-i18next';
import { TaskDetailSheet } from './TaskDetailSheet';
import {
  SheetBody,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { cn } from '@/lib/utils';
import type { ScheduleActivityDTO, ScheduleDTO } from '@/api';
import { getActivityTitle, getScheduleTargetLabelFallback, getScheduleTargetLabelKey } from '../utils/scheduleHelpers';
import { formatDuration, formatUnixSeconds } from '../utils/scheduleFormatters';

export interface ActivityDetailDrawerProps {
  activity: ScheduleActivityDTO | null;
  schedulesById: Record<string, ScheduleDTO>;
  onClose: () => void;
}

const labelClass = 'text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground';
const sectionClass = 'rounded-lg bg-muted/20 p-5';

const renderJsonPreview = (data: unknown): string => {
  if (!data || (typeof data === 'object' && Object.keys(data as object).length === 0)) {
    return '';
  }
  try {
    return JSON.stringify(data, null, 2);
  } catch {
    return String(data);
  }
};

const statusToneClass = (status: string): string => {
  switch (status) {
    case 'running': return 'bg-emerald-500/15 text-emerald-500';
    case 'queued':
    case 'upcoming': return 'bg-amber-500/15 text-amber-500';
    case 'succeeded': return 'bg-primary/15 text-primary';
    case 'failed': return 'bg-destructive/15 text-destructive';
    case 'cancelled': return 'bg-muted text-muted-foreground';
    default: return 'bg-muted text-muted-foreground';
  }
};

export const ActivityDetailDrawer: React.FC<ActivityDetailDrawerProps> = ({
  activity,
  schedulesById,
  onClose,
}) => {
  const { t, i18n } = useTranslation('app');
  const locale = i18n?.language;
  if (!activity) return null;
  const linkedSchedule = schedulesById[activity.schedule_id];
  const typeLabel = linkedSchedule
    ? t(getScheduleTargetLabelKey(linkedSchedule), { defaultValue: getScheduleTargetLabelFallback(linkedSchedule) })
    : t(`tasks.scheduled.targetTypes.${activity.target_type}`, { defaultValue: activity.target_type });
  const statsPreview = renderJsonPreview(activity.stats);

  return (
    <TaskDetailSheet key={activity.activity_id} size="lg" onClose={onClose}>
      <SheetHeader>
        <SheetTitle className="leading-snug">
          {getActivityTitle(activity, schedulesById)}
        </SheetTitle>
        <SheetDescription className="sr-only">
          {typeLabel} · {t(`tasks.scheduled.activityStatus.${activity.status}`, { defaultValue: String(activity.status) })}
        </SheetDescription>
      </SheetHeader>

      <SheetBody>
        <div className="space-y-5 pb-2 text-sm">
          <section className={sectionClass}>
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={cn(
                  'rounded-full px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide',
                  statusToneClass(String(activity.status)),
                )}
              >
                {t(`tasks.scheduled.activityStatus.${activity.status}`, { defaultValue: String(activity.status) })}
              </span>
              {activity.manual ? (
                <span className="rounded-full bg-muted text-muted-foreground px-2 py-0.5 text-[10px] uppercase tracking-wide">
                  {t('tasks.scheduled.activity.manual', { defaultValue: 'Manual' })}
                </span>
              ) : null}
            </div>
            <dl className="mt-4 grid gap-4 sm:grid-cols-2">
              <div>
                <dt className={labelClass}>{t('tasks.scheduled.columns.type')}</dt>
                <dd className="mt-1 text-foreground">{typeLabel}</dd>
              </div>
              <div>
                <dt className={labelClass}>{t('tasks.scheduled.columns.duration')}</dt>
                <dd className="mt-1 text-foreground">{formatDuration(activity.duration_ms, t)}</dd>
              </div>
              <div>
                <dt className={labelClass}>{t('tasks.scheduled.columns.startedAt')}</dt>
                <dd className="mt-1 text-foreground">{formatUnixSeconds(activity.started_at, locale)}</dd>
              </div>
              <div>
                <dt className={labelClass}>{t('tasks.scheduled.activity.finishedAt', { defaultValue: 'Finished' })}</dt>
                <dd className="mt-1 text-foreground">{formatUnixSeconds(activity.finished_at, locale)}</dd>
              </div>
              <div className="sm:col-span-2 min-w-0">
                <dt className={labelClass}>{t('tasks.scheduled.fields.scheduleId')}</dt>
                <dd className="mt-1 truncate font-mono text-xs text-foreground">{activity.schedule_id}</dd>
              </div>
              {activity.activity_id.startsWith('execution:') ? (
                <div className="sm:col-span-2 min-w-0">
                  <dt className={labelClass}>{t('tasks.scheduled.fields.executionId')}</dt>
                  <dd className="mt-1 truncate font-mono text-xs text-foreground">
                    {activity.activity_id.slice('execution:'.length)}
                  </dd>
                </div>
              ) : null}
            </dl>
          </section>

          {activity.result_message ? (
            <section className={sectionClass}>
              <h3 className={labelClass}>
                {t('tasks.scheduled.activity.resultMessage', { defaultValue: 'Result message' })}
              </h3>
              <p className="mt-2 whitespace-pre-wrap leading-6 text-foreground">{activity.result_message}</p>
            </section>
          ) : null}

          {activity.error ? (
            <section className="rounded-lg bg-destructive/5 p-5">
              <h3 className={cn(labelClass, 'text-destructive')}>
                {t('tasks.fields.error')}
              </h3>
              <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-destructive">{activity.error}</p>
            </section>
          ) : null}

          {statsPreview ? (
            <section className={sectionClass}>
              <h3 className={labelClass}>
                {t('tasks.scheduled.activity.stats', { defaultValue: 'Stats' })}
              </h3>
              <pre className="mt-3 max-h-64 overflow-auto rounded-md bg-background/70 p-3 font-mono text-xs leading-5 text-muted-foreground">
                {statsPreview}
              </pre>
            </section>
          ) : null}
        </div>
      </SheetBody>
    </TaskDetailSheet>
  );
};
