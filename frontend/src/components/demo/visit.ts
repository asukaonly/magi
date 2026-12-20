import type { DemoClient } from '@/runtime/demo/client';
import type { DemoState } from '@/runtime/demo/contracts';

export interface ReaderProps {
  client: DemoClient;
  state: DemoState;
  busy: boolean;
  continueFriday?: boolean;
  decide: (id: string, action: string) => void;
  openEvidence: (ids: string[]) => void;
  openThread: (id: string, recordId?: string) => void;
  goDay: (day: string, recordId?: string) => void;
  goExperience: (id?: string) => void;
  goFriday: () => void;
  goStory: (id: string) => void;
}

export type Destination = 'welcome' | 'location';
export interface DemoVisitProps {
  onExit: (target: Destination) => void;
}
