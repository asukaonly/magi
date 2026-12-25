import { lazy, Suspense } from 'react';
import { useTranslation } from 'react-i18next';
import { PanelStatus } from '@/components/ui/panel-status';
import type { DemoVisitProps } from '@/components/demo/visit';

const DemoVisit = lazy(() => import('@/components/demo/DemoVisit'));

export function OnboardingSample(props: DemoVisitProps) {
  const { t } = useTranslation('onboarding');
  return <Suspense fallback={<PanelStatus loading message={t('welcome.opening')} />}>
    <DemoVisit {...props} />
  </Suspense>;
}
