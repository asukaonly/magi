import type { ReactNode } from 'react';
import type { DemoClient } from '@/runtime/demo/client';
import type { DemoState } from '@/runtime/demo/contracts';

import type { ReadingPosition } from './useReadingPosition';
import type { DemoGuide, MarkRead } from './useGuideProgress';

export interface ReaderProps {
  guide?: DemoGuide;
  markRead?: MarkRead;
  position?: ReadingPosition;
  client: DemoClient;
  state: DemoState;
  busy: boolean;
  continueFriday?: boolean;
  ask: (id: string) => void;
  decide: (id: string, action: string) => void;
  openEvidence: (ids: string[], title?: string) => void;
  openThread: (id: string, recordId?: string) => void;
  goDay: (day: string, recordId?: string) => void;
  goExperience: (id?: string) => void;
  goFriday: () => void;
  goStory: (id: string, answerId?: string) => void;
}

export type Destination = 'welcome' | 'location';
export interface DemoVisitProps {
  onExit: (target: Destination) => void;
  onOpened?: () => void;
  returnToSetup?: boolean;
  skipOpening?: boolean;
  openingScreen?: (status: ReactNode) => ReactNode;
}
