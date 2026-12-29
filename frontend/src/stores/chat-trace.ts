import { create } from 'zustand';

export type TraceSelection = Readonly<{ sessionId: string; turnId: string }>;

interface ChatTraceState {
  selection: TraceSelection | null;
  openDrawer: (selection: TraceSelection) => void;
  closeDrawer: (owner?: TraceSelection) => void;
  reset: () => void;
}

export const useChatTraceStore = create<ChatTraceState>((set) => ({
  selection: null,
  openDrawer: ({ sessionId, turnId }) => set({ selection: { sessionId, turnId } }),
  closeDrawer: (owner) => set((state) =>
    owner && owner !== state.selection ? state : { selection: null }),
  reset: () => set({ selection: null }),
}));
