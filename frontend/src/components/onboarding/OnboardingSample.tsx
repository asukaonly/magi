import { lazy, Suspense } from 'react';
import { DemoOpening } from '@/components/demo/DemoOpening';
import type { DemoVisitProps } from '@/components/demo/visit';
import { useSampleSetup } from './SampleSetup';

const DemoVisit = lazy(() => import('@/components/demo/DemoVisit'));

export function OnboardingSample(props: Omit<DemoVisitProps, 'onOpened'>) {
  const scope = useSampleSetup();
  const cancel = () => props.onExit(props.returnToSetup ? 'location' : 'welcome');
  return <Suspense fallback={<DemoOpening openingScreen={props.openingScreen} onCancel={cancel} />}>
    <DemoVisit {...props} onOpened={scope?.markSeen} />
  </Suspense>;
}
