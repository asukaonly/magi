import { lazy, Suspense, useState } from 'react';
import { DemoOpening } from '@/components/demo/DemoOpening';
import type { DemoVisitProps } from '@/components/demo/visit';
import { useSampleSetup } from './SampleSetup';

const DemoVisit = lazy(() => import('@/components/demo/DemoVisit'));

export function OnboardingSample(props: Omit<DemoVisitProps, 'onOpened' | 'skipOpening'>) {
  const scope = useSampleSetup();
  // Snapshot before onOpened marks this same visit as seen.
  const [skipOpening] = useState(() => !!props.returnToSetup && !!scope?.seen);
  const cancel = () => props.onExit(props.returnToSetup ? 'location' : 'welcome');
  return <Suspense fallback={<DemoOpening openingScreen={props.openingScreen} onCancel={cancel} />}>
    <DemoVisit {...props} skipOpening={skipOpening} onOpened={scope?.markSeen} />
  </Suspense>;
}
