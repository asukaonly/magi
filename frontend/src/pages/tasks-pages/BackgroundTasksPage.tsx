import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { asEventHandler } from '@/utils/as-event-handler';
import { useAppNavigate as useNavigate } from '@/hooks/useAppNavigate';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';
import { ListChecks } from 'lucide-react';

import {
  backgroundTasksApi,
  type BackgroundTaskDTO,
} from '@/api';
import { useBackgroundTaskStore } from '@/stores/background-tasks';
import { DEFAULT_USER_ID } from '@/constants';
import { APP_EVENTS } from '@/constants/events';
import { TasksPageFrame } from './TasksPageFrame';
import { BackgroundTaskRow } from './components/BackgroundTaskRow';
import { BackgroundTaskDetailDrawer } from './components/BackgroundTaskDetailDrawer';
import { TasksPaginationBar } from './components/TasksPaginationBar';

const BACKGROUND_TASK_PAGE_SIZE = 20;

interface TasksSectionProps {
  title: string;
  tasks: BackgroundTaskDTO[];
  onSelect: (taskId: string) => void;
}
const TasksSection: React.FC<TasksSectionProps> = ({ title, tasks, onSelect }) => {
  if (tasks.length === 0) return null;
  return (
    <section className="space-y-1.5">
      <h2 className="text-xs font-medium text-muted-foreground tabular-nums">
        {title} · {tasks.length}
      </h2>
      <div className="divide-y divide-border/55">
        {tasks.map((task) => (
          <BackgroundTaskRow key={task.task_id} task={task} onSelect={onSelect} />
        ))}
      </div>
    </section>
  );
};

export const BackgroundTasksPage: React.FC = () => {
  const { t } = useTranslation('app');
  const navigate = useNavigate();
  const tasksById = useBackgroundTaskStore((s) => s.tasksById);
  const orderedIds = useBackgroundTaskStore((s) => s.orderedIds);
  const hydrate = useBackgroundTaskStore((s) => s.hydrate);

  const orderedTasks = useMemo(
    () => orderedIds.map((id) => tasksById[id]).filter((task): task is BackgroundTaskDTO => Boolean(task)),
    [orderedIds, tasksById],
  );

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();

  // Legacy ?tab=scheduled redirect — moved to /tasks/schedules
  useEffect(() => {
    if (searchParams.get('tab') === 'scheduled') {
      navigate('/tasks/schedules', { replace: true });
    }
  }, [searchParams, navigate]);

  // Honor incoming ?taskId= deep link
  useEffect(() => {
    const queryTaskId = searchParams.get('taskId');
    if (queryTaskId && queryTaskId !== selectedTaskId) {
      setSelectedTaskId(queryTaskId);
      const next = new URLSearchParams(searchParams);
      next.delete('taskId');
      next.delete('tab');
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, selectedTaskId, setSearchParams]);

  const beginRead = useRequestOwner(String(offset));
  const refresh = useCallback(async (silent = false) => {
    const isCurrent = beginRead('list');
    const snapshotVersion = useBackgroundTaskStore.getState().mutationVersion;
    if (!silent) setLoading(true);
    try {
      const response = await backgroundTasksApi.list({
        userId: DEFAULT_USER_ID,
        limit: BACKGROUND_TASK_PAGE_SIZE,
        offset,
      });
      if (!isCurrent()) return;
      if (response.total > 0 && offset >= response.total) {
        const fallbackOffset = Math.max(
          0,
          (Math.ceil(response.total / BACKGROUND_TASK_PAGE_SIZE) - 1) * BACKGROUND_TASK_PAGE_SIZE,
        );
        if (fallbackOffset !== offset) {
          setOffset(fallbackOffset);
          return;
        }
      }
      if (!hydrate(response.tasks, response.active_count, snapshotVersion)) {
        window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED));
        return;
      }
      setTotal(response.total);
      setLoadError(false);
    } catch {
      if (isCurrent()) setLoadError(true);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [offset, hydrate, beginRead]);

  useEffect(() => { void refresh(); }, [refresh]);
  useCenterRefresh(() => refresh(true), ["tasks","background-tasks"]);

  const { running, queued, finished } = useMemo(() => {
    const r: BackgroundTaskDTO[] = [];
    const q: BackgroundTaskDTO[] = [];
    const f: BackgroundTaskDTO[] = [];
    for (const task of orderedTasks) {
      if (task.status === 'running' || task.status === 'cancelling' || task.status === 'suspended_waiting_user') r.push(task);
      else if (task.status === 'pending') q.push(task);
      else f.push(task);
    }
    return { running: r, queued: q, finished: f };
  }, [orderedTasks]);

  const isEmpty = !loading && !loadError && total === 0 && orderedTasks.length === 0;

  return (
    <TasksPageFrame
      onRefresh={() => void refresh()}
      refreshing={loading}
      loadError={loadError ? t('tasks.feedback.loadFailed') : null}
    >
      <div className="mx-auto flex w-full max-w-4xl flex-col gap-4">
        {isEmpty ? (
          <div className="flex min-h-80 flex-col items-center justify-center rounded-lg border border-dashed border-border/60 px-6 py-16 text-center">
            <ListChecks className="mb-3 h-10 w-10 text-muted-foreground/70" />
            <h2 className="text-sm font-medium text-foreground">{t('tasks.empty.title')}</h2>
            <p className="mt-1 text-xs text-muted-foreground">{t('tasks.empty.description')}</p>
          </div>
        ) : (
          <div className="w-full space-y-6 pb-1">
            <TasksSection title={t('tasks.sections.running')} tasks={running} onSelect={setSelectedTaskId} />
            <TasksSection title={t('tasks.sections.queued')} tasks={queued} onSelect={setSelectedTaskId} />
            <TasksSection title={t('tasks.sections.finished')} tasks={finished} onSelect={setSelectedTaskId} />
          </div>
        )}
        <TasksPaginationBar
          total={total}
          offset={offset}
          limit={BACKGROUND_TASK_PAGE_SIZE}
          loading={loading}
          onPageChange={setOffset}
        />
      </div>
      <BackgroundTaskDetailDrawer
        taskId={selectedTaskId}
        onClose={() => setSelectedTaskId(null)}
        onMutated={asEventHandler(refresh)}
      />
    </TasksPageFrame>
  );
};
