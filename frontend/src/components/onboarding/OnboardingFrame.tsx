import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { BookOpen } from 'lucide-react';
import { Button } from '@/components/ui/button';
import GuidedConfigFrame from '@/components/config-forms/GuidedConfigFrame';
import { cn } from '@/lib/utils';
import { OnboardingLanguageSelector } from './OnboardingLanguageSelector';
import { OnboardingSample } from './OnboardingSample';
import StepIndicator from './StepIndicator';

interface OnboardingFrameProps {
  children: ReactNode;
  steps: string[];
  current: number;
  language: 'zh' | 'en';
  onLanguageChange: (language: 'zh' | 'en') => void;
  languageDisabled?: boolean;
  sampleAccess?: 'enabled' | 'disabled';
  scrollable?: boolean;
  column?: 'workspace' | 'models' | 'sources';
  footer: ReactNode;
}

export function OnboardingFrame({ children, steps, current, language, onLanguageChange, languageDisabled = false, sampleAccess, scrollable = false, column = 'workspace', footer }: OnboardingFrameProps) {
  const { t } = useTranslation('onboarding');
  const [visiting, setVisiting] = useState(false);
  const returnFocus = useRef<HTMLButtonElement | null>(null);
  useLayoutEffect(() => {
    if (!visiting) {
      returnFocus.current?.focus({ preventScroll: true });
      returnFocus.current = null;
    }
  }, [visiting]);

  // Keep drafts and form state in their owners, out of the sample's navigation and storage.
  return <>
    <div hidden={visiting} className="absolute inset-0 overflow-hidden bg-[hsl(var(--app-chrome-surface))]">
      <GuidedConfigFrame
        className="h-full"
        layoutClassName="h-full"
        sidebarClassName="[@media(max-height:760px)]:py-2"
        footerClassName="[@media(max-height:760px)]:py-2"
        contentClassName={cn('[@media(max-height:760px)]:py-3', scrollable ? 'overflow-y-auto' : 'overflow-hidden', column === 'sources' && 'px-0 sm:px-0 lg:px-0 xl:px-0 [--onboarding-content-width:44rem]')}
        sidebar={<div className="flex items-center justify-between gap-2 lg:h-full lg:flex-col lg:items-stretch">
          <div className="hidden select-none px-3 pt-1 lg:block" aria-hidden="true"><span className="font-editorial text-2xl font-bold tracking-[0.22em] text-foreground/85">Magi</span></div>
          <div className="min-w-0 max-lg:overflow-x-auto lg:flex lg:min-h-0 lg:flex-1 lg:flex-col lg:justify-center"><StepIndicator steps={steps} current={current} /></div>
          <div className="flex shrink-0 items-center gap-1 px-1 lg:flex-col lg:items-start">
            {sampleAccess && <Button type="button" variant="ghost" size="sm" className="px-2 text-xs text-muted-foreground"
              disabled={sampleAccess === 'disabled'}
              onClick={event => { returnFocus.current = event.currentTarget; setVisiting(true); }}>
              <BookOpen className="size-3.5" aria-hidden="true" />{t('sampleVisit.open')}
            </Button>}
            <OnboardingLanguageSelector language={language} onChange={onLanguageChange} disabled={languageDisabled} />
          </div>
        </div>}
        footer={<div className="mx-auto w-full max-w-6xl">{footer}</div>}
      >
        <div className={cn(
          'mx-auto flex w-full flex-1 flex-col',
          column === 'workspace' && 'max-w-6xl',
          column === 'models' && 'max-w-4xl',
          !scrollable && 'min-h-0',
        )}>
          {children}
        </div>
      </GuidedConfigFrame>
    </div>
    {visiting && <OnboardingSample returnToSetup onExit={() => setVisiting(false)} />}
  </>;
}

export function OnboardingScrollPane({ header, children }: { header: ReactNode; children: ReactNode }) {
  const inset = 'px-4 sm:px-6 lg:px-8 xl:px-10';
  const column = 'mx-auto w-full max-w-(--onboarding-content-width)';
  return <div className="flex min-h-0 flex-1 flex-col">
    <div className={cn('shrink-0 overflow-hidden pb-3 scrollbar-gutter-both', inset)}>
      <div className={column}>{header}</div>
    </div>
    <div data-testid="onboarding-app-scroll" className={cn('min-h-0 flex-1 overflow-y-auto overscroll-contain scrollbar-gutter-both', inset)}>
      <div className={column}>{children}</div>
    </div>
  </div>;
}
