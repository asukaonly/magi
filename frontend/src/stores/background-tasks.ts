import { create } from 'zustand';
import type { BackgroundTaskDTO, BackgroundTaskStatus } from '@/api';

/** Current page and server-wide count for the Tasks page and sidebar badge. */
interface BackgroundTaskState {
  /** The current page indexed by task ID. */
  tasksById: Record<string, BackgroundTaskDTO>;
  /** Task IDs in the order provided by the list endpoint. */
  orderedIds: string[];
  /** ``active_count`` reported by the last list-refresh; includes tasks outside this page. */
  activeCount: number;
  /** Timestamp of the last successful refresh; ``0`` means never loaded. */
  lastRefreshedAt: number;
  clearBoundaryAt: number | null;
  retiredTaskIds: Record<string, true>;
  mutationVersion: number;

  /** Replace the entire cache with a fresh snapshot from the list endpoint. */
  hydrate: (tasks: BackgroundTaskDTO[], activeCount: number, expectedMutationVersion: number) => boolean;
  receiveActiveCount: (activeCount: number, expectedMutationVersion: number) => void;
  /** Apply a mutation to a listed task without inserting an off-page detail. */
  applyMutation: (task: BackgroundTaskDTO) => boolean;
  /** Drop a task after a successful dismiss. */
  remove: (taskId: string) => void;
  /** Reset to an empty state (used on sign-out / session change). */
  reset: () => void;
  /** Clear content and permanently reject events belonging to the old boundary. */
  retireForMemoryClear: (clearBoundaryAt: number) => void;
}

const ACTIVE_STATUSES: ReadonlyArray<BackgroundTaskStatus> = [
  'pending',
  'running',
  'cancelling',
  'suspended_waiting_user',
];

export const isTaskAllowedAfterClear = (
  state: Pick<BackgroundTaskState, 'clearBoundaryAt' | 'retiredTaskIds'>,
  task: BackgroundTaskDTO,
): boolean => {
  if (state.retiredTaskIds[task.task_id]) return false;
  if (state.clearBoundaryAt === null) {
    return true;
  }
  const createdAt = Number(task.created_at);
  return Number.isFinite(createdAt) && createdAt > state.clearBoundaryAt;
};

export const useBackgroundTaskStore = create<BackgroundTaskState>((set) => ({
  tasksById: {},
  orderedIds: [],
  activeCount: 0,
  lastRefreshedAt: 0,
  clearBoundaryAt: null,
  retiredTaskIds: {},
  mutationVersion: 0,

  receiveActiveCount: (activeCount, expectedMutationVersion) => set((state) => (
    state.mutationVersion === expectedMutationVersion ? { activeCount } : state
  )),

  hydrate: (tasks, activeCount, expectedMutationVersion) => {
    let accepted = false;
    set((state) => {
      if (state.mutationVersion !== expectedMutationVersion) return state;
      accepted = true;
      const tasksById: Record<string, BackgroundTaskDTO> = {};
      const orderedIds: string[] = [];
      let activeAdjustment = 0;
      for (const task of tasks) {
        if (!isTaskAllowedAfterClear(state, task)) {
          activeAdjustment -= Number(ACTIVE_STATUSES.includes(task.status));
          continue;
        }
        const previous = state.tasksById[task.task_id];
        const latest = previous && previous.updated_at > task.updated_at ? previous : task;
        tasksById[task.task_id] = latest;
        activeAdjustment += Number(ACTIVE_STATUSES.includes(latest.status)) - Number(ACTIVE_STATUSES.includes(task.status));
        orderedIds.push(task.task_id);
      }
      return {
        tasksById,
        orderedIds,
        activeCount: Math.max(0, activeCount + activeAdjustment),
        lastRefreshedAt: Date.now(),
      };
    });
    return accepted;
  },

  applyMutation: (task) => {
    let accepted = false;
    set((state) => {
      if (!isTaskAllowedAfterClear(state, task)) {
        return state;
      }
      const previous = state.tasksById[task.task_id];
      if (previous && task.updated_at < previous.updated_at) return state;
      accepted = true;
      const mutationVersion = state.mutationVersion + 1;
      if (!previous) return { mutationVersion };
      const delta = Number(ACTIVE_STATUSES.includes(task.status)) - Number(ACTIVE_STATUSES.includes(previous.status));
      return {
        tasksById: { ...state.tasksById, [task.task_id]: task },
        activeCount: Math.max(0, state.activeCount + delta),
        mutationVersion,
      };
    });
    return accepted;
  },

  remove: (taskId) =>
    set((state) => {
      const existing = state.tasksById[taskId];
      const { [taskId]: _removed, ...rest } = state.tasksById;
      return {
        tasksById: rest,
        orderedIds: state.orderedIds.filter((id) => id !== taskId),
        activeCount: existing && ACTIVE_STATUSES.includes(existing.status)
          ? Math.max(0, state.activeCount - 1)
          : state.activeCount,
        retiredTaskIds: { ...state.retiredTaskIds, [taskId]: true },
        mutationVersion: state.mutationVersion + 1,
      };
    }),

  reset: () => set((state) => ({
    tasksById: {},
    orderedIds: [],
    activeCount: 0,
    lastRefreshedAt: 0,
    clearBoundaryAt: null,
    retiredTaskIds: {},
    mutationVersion: state.mutationVersion + 1,
  })),

  retireForMemoryClear: (clearBoundaryAt) => set((state) => {
    const normalizedBoundary = Number.isFinite(clearBoundaryAt)
      ? Math.max(0, clearBoundaryAt)
      : Date.now() / 1000;
    const retiredTaskIds = { ...state.retiredTaskIds };
    for (const taskId of state.orderedIds) {
      retiredTaskIds[taskId] = true;
    }
    return {
      mutationVersion: state.mutationVersion + 1,
      tasksById: {},
      orderedIds: [],
      activeCount: 0,
      lastRefreshedAt: 0,
      clearBoundaryAt: normalizedBoundary,
      retiredTaskIds,
    };
  }),
}));

/** Returns all tasks in the current newest-first order. */
export const selectOrderedBackgroundTasks = (state: BackgroundTaskState): BackgroundTaskDTO[] => {
  return state.orderedIds
    .map((id) => state.tasksById[id])
    .filter((task): task is BackgroundTaskDTO => Boolean(task));
};
