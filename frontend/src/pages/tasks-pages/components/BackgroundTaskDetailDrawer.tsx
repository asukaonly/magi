import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { asEventHandler } from '@/utils/as-event-handler';
import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import {
  backgroundTasksApi,
  type BackgroundTaskDTO,
  type BackgroundTaskEventDTO,
  type BackgroundTaskStatus,
} from '@/api';
import { Button } from '@/components/ui/button';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import { MarkdownBlock } from '@/components/ui/markdown-block';
import { TaskDetailSheet } from './TaskDetailSheet';
import { SheetBody, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { isTaskAllowedAfterClear, useBackgroundTaskStore } from '@/stores/background-tasks';
import { cn } from '@/lib/utils';
import { formatUnixSeconds } from '../utils/scheduleFormatters';
import { statusToneClass } from './BackgroundTaskRow';

const ACTIVE_STATUSES: ReadonlyArray<BackgroundTaskStatus> = [
  'pending',
  'running',
  'cancelling',
  'suspended_waiting_user',
];

const isActiveStatus = (status: BackgroundTaskStatus): boolean =>
  ACTIVE_STATUSES.includes(status);

const isTerminalStatus = (status: BackgroundTaskStatus): boolean =>
  status === 'succeeded' || status === 'partial' || status === 'failed' || status === 'cancelled';

export interface BackgroundTaskDetailDrawerProps {
  taskId: string | null;
  onClose: () => void;
  onMutated: () => void;
}

export function BackgroundTaskDetailDrawer(props: BackgroundTaskDetailDrawerProps) {
  return props.taskId ? <BackgroundDetail key={props.taskId} {...props} taskId={props.taskId} /> : null;
}

const BackgroundDetail: React.FC<BackgroundTaskDetailDrawerProps & { taskId: string }> = ({
  taskId,
  onClose,
  onMutated,
}) => {
  const { t } = useTranslation('app');
  const [detail, setDetail] = useState<BackgroundTaskDTO | null>(null);
  const task = useBackgroundTaskStore((state) => {
    const listed = state.tasksById[taskId];
    if (!detail || !isTaskAllowedAfterClear(state, detail)) return listed;
    return listed && listed.updated_at > detail.updated_at ? listed : detail;
  });
  const removeTask = useBackgroundTaskStore((state) => state.remove);
  const applyMutation = useBackgroundTaskStore((state) => state.applyMutation);
  const [events, setEvents] = useState<BackgroundTaskEventDTO[]>([]);
  const [loading, setLoading] = useState(false);
  const [actionPending, setActionPending] = useState<
    'cancel' | 'retry' | 'dismiss' | null
  >(null);

  const beginRead = useRequestOwner(taskId);
  const load = useCallback(async (silent = false) => {
    const isCurrent = beginRead('detail');
    if (!silent) setLoading(true);
    try {
      const response = await backgroundTasksApi.get(taskId);
      if (!isCurrent()) return;
      setDetail((previous) => previous && previous.updated_at > response.task.updated_at ? previous : response.task);
      setEvents(response.events);
    } catch {
      if (isCurrent() && !silent) toast.error(t('tasks.feedback.loadFailed'));
    } finally { if (isCurrent()) setLoading(false); }
  }, [taskId, t, beginRead]);
  useEffect(() => { setEvents([]); void load(); }, [load]);
  useCenterRefresh(() => load(true), ['tasks', 'background-tasks']);

  const handleCancel = useCallback(async () => {
    const current = beginRead('mutation');
    setActionPending('cancel');
    try {
      const response = await backgroundTasksApi.cancel(taskId);
      if (!current()) return;
      if (response.task && applyMutation(response.task)) setDetail(response.task);
      toast.success(t('tasks.feedback.cancelSuccess'));
      onMutated();
    } catch {
      if (current()) toast.error(t('tasks.feedback.cancelFailed'));
    } finally {
      if (current()) setActionPending(null);
    }
  }, [taskId, t, applyMutation, onMutated, beginRead]);

  const handleRetry = useCallback(async () => {
    const current = beginRead('mutation');
    setActionPending('retry');
    try {
      const response = await backgroundTasksApi.retry(taskId);
      if (!current()) return;
      if (applyMutation(response.task)) setDetail(response.task);
      toast.success(t('tasks.feedback.retrySuccess'));
      onMutated();
    } catch {
      if (current()) toast.error(t('tasks.feedback.retryFailed'));
    } finally {
      if (current()) setActionPending(null);
    }
  }, [taskId, t, applyMutation, onMutated, beginRead]);

  const handleDismiss = useCallback(async () => {
    const current = beginRead('mutation');
    setActionPending('dismiss');
    try {
      await backgroundTasksApi.dismiss(taskId);
      if (!current()) return;
      removeTask(taskId);
      toast.success(t('tasks.feedback.dismissSuccess'));
      onClose();
      onMutated();
    } catch {
      if (current()) toast.error(t('tasks.feedback.dismissFailed'));
    } finally {
      if (current()) setActionPending(null);
    }
  }, [taskId, t, removeTask, onClose, onMutated, beginRead]);

  return (
    <TaskDetailSheet size="lg" onClose={onClose} described={false}>
      <SheetHeader>
        <SheetTitle className="leading-snug">
          {task ? task.spec.title || task.spec.goal : t('tasks.page.title')}
        </SheetTitle>
      </SheetHeader>

      {task ? (
        <SheetBody>
          <div className="space-y-5 pb-2 text-sm">
            <section className="rounded-lg border border-border/60 bg-background/80 p-5 shadow-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={cn(
                    'rounded-full px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide',
                    statusToneClass(task.status),
                  )}
                >
                  {t(`tasks.status.${task.status}`)}
                </span>
                <span className="text-xs text-muted-foreground">
                  {t('tasks.fields.attempt')}: {task.attempt_index + 1}
                </span>
              </div>
              <dl className="mt-5 grid gap-4 sm:grid-cols-2">
                {task.spec.goal ? (
                  <div className="sm:col-span-2">
                    <dt className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                      {t('tasks.fields.goal')}
                    </dt>
                    <dd className="mt-2 whitespace-pre-wrap leading-6 text-foreground">{task.spec.goal}</dd>
                  </div>
                ) : null}
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                    {t('tasks.fields.created')}
                  </dt>
                  <dd className="mt-1 text-foreground">{formatUnixSeconds(task.created_at)}</dd>
                </div>
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                    {t('tasks.fields.started')}
                  </dt>
                  <dd className="mt-1 text-foreground">{formatUnixSeconds(task.started_at)}</dd>
                </div>
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                    {t('tasks.fields.finished')}
                  </dt>
                  <dd className="mt-1 text-foreground">{formatUnixSeconds(task.finished_at)}</dd>
                </div>
                <div className="min-w-0">
                  <dt className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                    {t('tasks.fields.session')}
                  </dt>
                  <dd className="mt-1 truncate font-mono text-xs text-foreground">{task.spec.session_id}</dd>
                </div>
              </dl>
            </section>

            {task.spec.selected_tools.length > 0 ? (
              <section className="rounded-lg border border-border/60 bg-background/70 p-5">
                <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                  {t('tasks.fields.tools')}
                </h3>
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {task.spec.selected_tools.map((tool) => (
                    <span
                      key={tool}
                      className="rounded-md border border-border/60 bg-muted/45 px-2 py-1 font-mono text-[11px] text-muted-foreground"
                    >
                      {tool}
                    </span>
                  ))}
                </div>
              </section>
            ) : null}

            {task.summary ? (
              <section className="rounded-lg border border-border/60 bg-background/70 p-5">
                <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                  {t('tasks.fields.finalOutput')}
                </h3>
                <MarkdownBlock className="mt-3 text-foreground">{task.summary}</MarkdownBlock>
              </section>
            ) : null}

            {task.execution ? (
              <section className="rounded-lg border border-border/60 bg-background/70 p-5">
                <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                  {t('tasks.fields.executionResult')}
                </h3>
                {task.execution.stop_reason ? (
                  <p className="mt-2 text-sm">{t('tasks.stops.' + task.execution.stop_reason)}</p>
                ) : null}
                <dl className="mt-3 flex flex-wrap gap-6 text-sm">
                  {task.execution.call_usage ? (
                    <div>
                      <dt className="text-muted-foreground">{t('tasks.fields.callUsage')}</dt>
                      <dd>{task.execution.call_usage.charged} / {task.execution.call_usage.limit}</dd>
                    </div>
                  ) : null}
                  {task.execution.iterations !== null ? (
                    <div>
                      <dt className="text-muted-foreground">{t('tasks.fields.iterations')}</dt>
                      <dd>{task.execution.iterations}</dd>
                    </div>
                  ) : null}
                  {task.execution.effects?.applied ? (
                    <div>
                      <dt className="text-muted-foreground">{t('tasks.fields.applied')}</dt>
                      <dd>{task.execution.effects.applied}</dd>
                    </div>
                  ) : null}
                  {task.execution.effects?.failed_no_effect ? (
                    <div>
                      <dt className="text-muted-foreground">{t('tasks.fields.noEffect')}</dt>
                      <dd>{task.execution.effects.failed_no_effect}</dd>
                    </div>
                  ) : null}
                  {task.execution.effects?.uncertain ? (
                    <div className="font-medium text-destructive">
                      <dt>{t('tasks.fields.uncertain')}</dt>
                      <dd>{task.execution.effects.uncertain}</dd>
                    </div>
                  ) : null}
                  <div>
                    <dt className="text-muted-foreground">{t('tasks.fields.toolFailures')}</dt>
                    <dd>{task.execution.tool_failures}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">{t('tasks.fields.attachments')}</dt>
                    <dd>{task.execution.attachments}</dd>
                  </div>
                </dl>
              </section>
            ) : null}

            {task.error ? (
              <section className="rounded-lg border border-destructive/25 bg-destructive/5 p-5">
                <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-destructive">
                  {t('tasks.fields.error')}
                </h3>
                <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-destructive">{t('tasks.problems.' + task.error)}</p>
              </section>
            ) : null}

            {task.cancel_reason ? (
              <section className="rounded-lg border border-border/60 bg-background/70 p-5">
                <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                  {t('tasks.fields.cancelReason')}
                </h3>
                <p className="mt-2 text-sm text-foreground">{t('tasks.problems.' + task.cancel_reason)}</p>
              </section>
            ) : null}

            <section className="rounded-lg border border-border/60 bg-background/70 p-5">
              <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                {t('tasks.fields.events')}
              </h3>
              <ol className="mt-3 space-y-2">
                {loading ? (
                  <li className="flex items-center gap-2 text-xs text-muted-foreground">
                    <LoadingSpinner className="h-3 w-3" />
                    <span>{t('tasks.page.refreshing')}</span>
                  </li>
                ) : events.length === 0 ? (
                  <li className="text-xs text-muted-foreground">—</li>
                ) : (
                  events.map((event) => (
                    <li
                      key={event.event_id}
                      className="rounded-md border border-border/60 bg-background/60 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between gap-3">
                        <span className="font-medium text-foreground">{event.to_status ? t('tasks.status.' + event.to_status) : t('tasks.fields.progress')}</span>
                        <span className="shrink-0 text-muted-foreground">
                          {formatUnixSeconds(event.created_at)}
                        </span>
                      </div>
                      {event.message ? (
                        <p className="mt-1 text-muted-foreground">{event.message}</p>
                      ) : null}
                    </li>
                  ))
                )}
              </ol>
            </section>
          </div>
        </SheetBody>
      ) : (
        <SheetBody className="flex items-center justify-center">
          <LoadingSpinner className="h-5 w-5" />
        </SheetBody>
      )}

      {task ? (
        <SheetFooter className="flex-wrap">
            {isActiveStatus(task.status) ? (
              <Button
                variant="secondary"
                size="sm"
                disabled={actionPending !== null || task.status === 'cancelling'}
                onClick={asEventHandler(handleCancel)}
              >
                {t('tasks.actions.cancel')}
              </Button>
            ) : null}
            {task.can_retry ? (
              <Button
                variant="default"
                size="sm"
                disabled={actionPending !== null}
                onClick={asEventHandler(handleRetry)}
              >
                {t('tasks.actions.retry')}
              </Button>
            ) : null}
            {isTerminalStatus(task.status) ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={actionPending !== null}
                onClick={asEventHandler(handleDismiss)}
              >
                {t('tasks.actions.dismiss')}
              </Button>
            ) : null}
        </SheetFooter>
      ) : null}
    </TaskDetailSheet>
  );
};
