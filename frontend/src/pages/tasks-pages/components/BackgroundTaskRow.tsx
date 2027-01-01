import React from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronRight } from 'lucide-react';

import type { BackgroundTaskDTO, BackgroundTaskStatus } from '@/api';
import { cn } from '@/lib/utils';
import { formatUnixSeconds } from '../utils/scheduleFormatters';

export const statusToneClass = (status: BackgroundTaskStatus): string => {
  switch (status) {
    case 'running':
      return 'status-info';
    case 'suspended_waiting_user':
    case 'partial':
    case 'pending':
    case 'cancelling':
      return 'status-warning';
    case 'cancelled':
      return 'bg-muted text-muted-foreground';
    case 'succeeded':
      return 'status-success';
    case 'failed':
      return 'status-error';
    default:
      return 'bg-muted text-muted-foreground';
  }
};

export interface BackgroundTaskRowProps {
  task: BackgroundTaskDTO;
  onSelect: (taskId: string) => void;
}

export const BackgroundTaskRow: React.FC<BackgroundTaskRowProps> = ({ task, onSelect }) => {
  const { t } = useTranslation('app');
  return (
    <button
      type="button"
      onClick={() => onSelect(task.task_id)}
      className="group -mx-3 flex w-[calc(100%+1.5rem)] items-center justify-between gap-4 rounded-lg px-3 py-3 text-left transition-colors hover:bg-muted/50 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
    >
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-sm font-medium text-foreground">
            {task.spec.title || task.spec.goal || task.task_id}
          </span>
          <span
            className={cn(
              'shrink-0 rounded-sm px-1.5 py-0.5 text-[11px] font-medium',
              statusToneClass(task.status),
            )}
          >
            {t(`tasks.status.${task.status}`)}
          </span>
        </div>
        {task.spec.goal ? (
          <p className="mt-1 line-clamp-1 text-xs text-muted-foreground">
            {task.spec.goal}
          </p>
        ) : null}
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] tabular-nums text-muted-foreground">
          <span>{t('tasks.fields.created')}: {formatUnixSeconds(task.created_at)}</span>
          {task.started_at ? (
            <span>{t('tasks.fields.started')}: {formatUnixSeconds(task.started_at)}</span>
          ) : null}
          {task.finished_at ? (
            <span>{t('tasks.fields.finished')}: {formatUnixSeconds(task.finished_at)}</span>
          ) : null}
        </div>
      </div>
      <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground transition group-hover:text-foreground" />
    </button>
  );
};
