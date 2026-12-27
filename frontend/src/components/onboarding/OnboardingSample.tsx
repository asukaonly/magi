import { lazy, Suspense } from 'react';
import { DemoOpening } from '@/components/demo/DemoOpening';
import type { DemoVisitProps } from '@/components/demo/visit';

const DemoVisit = lazy(() => import('@/components/demo/DemoVisit'));

export function OnboardingSample(props: DemoVisitProps) {
  const cancel = () => props.onExit(props.returnToSetup ? 'location' : 'welcome');
  return <Suspense fallback={<DemoOpening openingScreen={props.openingScreen} onCancel={cancel} />}>
    <DemoVisit {...props} />
  </Suspense>;
}
