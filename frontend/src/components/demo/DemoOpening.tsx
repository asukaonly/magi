import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { PanelStatus } from '@/components/ui/panel-status';
import type { DemoVisitProps } from './visit';

export function DemoOpening({ onCancel, openingScreen }: Pick<DemoVisitProps, 'openingScreen'> & { onCancel: () => void }) {
  const { t } = useTranslation('onboarding');
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), 3000);
    return () => window.clearTimeout(timer);
  }, []);
  const status = <>
    <PanelStatus loading className="py-2" message={t('welcome.opening')} />
    {slow && <Button variant="ghost" onClick={onCancel}>{t('app:common.cancel')}</Button>}
  </>;
  return openingScreen?.(status) ?? (
    <main className="absolute inset-0 flex items-center justify-center gap-3 bg-[hsl(var(--chat-surface))]">{status}</main>
  );
}
