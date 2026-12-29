import { create } from 'zustand';
import type { NormalizedExecutionTraceSummary } from '@/domain/chat/state';

export type TraceSelection = Readonly<{ sessionId: string; turnId: string }>;

interface ChatTraceState {
  summaries: Record<string, NormalizedExecutionTraceSummary>;
  upsertSummary: (summary: NormalizedExecutionTraceSummary) => void;
  selection: TraceSelection | null;
  openDrawer: (selection: TraceSelection) => void;
  closeDrawer: (owner?: TraceSelection) => void;
  reset: () => void;
}

export const useChatTraceStore = create<ChatTraceState>((set) => ({
  summaries: {},
  upsertSummary: (summary) =>
    set((state) => ({
      summaries: {
        ...state.summaries,
        [summary.turnId]: summary,
      },
    })),
  selection: null,
  openDrawer: ({ sessionId, turnId }) => set({ selection: { sessionId, turnId } }),
  closeDrawer: (owner) => set((state) =>
    owner && owner !== state.selection ? state : { selection: null }),
  reset: () => set({ summaries: {}, selection: null }),
}));
