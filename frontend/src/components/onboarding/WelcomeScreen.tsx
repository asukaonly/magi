import React from 'react';
import { useTranslation } from 'react-i18next';
import { motion, useReducedMotion } from 'framer-motion';
import { ArrowRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import magiMark from '@/assets/magi-mark.svg';
import { ONBOARDING_PRIMARY_ACTION_CLASS } from './onboardingStyles';
import { OnboardingLanguageSelector } from './OnboardingLanguageSelector';

type LanguageCode = 'zh' | 'en';

interface WelcomeScreenProps {
  language: LanguageCode;
  onLanguageChange: (lang: LanguageCode) => void;
  onContinue: () => void;
  onTry?: () => void;
  sampleStatus?: React.ReactNode;
}

export const WelcomeScreen: React.FC<WelcomeScreenProps> = ({
  language,
  onLanguageChange,
  onContinue,
  onTry,
  sampleStatus,
}) => {
  const { t } = useTranslation('onboarding');
  const shouldReduceMotion = useReducedMotion();

  return (
    <div className="absolute inset-0 z-50 flex flex-col items-center justify-center overflow-hidden bg-[hsl(var(--chat-surface))]">
      <motion.div
        className="relative z-10 flex max-w-4xl flex-col items-center px-6 text-center"
        initial={shouldReduceMotion || sampleStatus ? false : { opacity: 0, y: 24 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: shouldReduceMotion ? 0 : 0.5, ease: 'easeOut' }}
      >
        {/* Logo / Brand */}
        <div className="mb-8 inline-flex items-center gap-4">
          <img
            src={magiMark}
            alt=""
            className="h-18 w-18 shrink-0"
            aria-hidden="true"
          />
          <div className="font-editorial text-[2.4rem] font-semibold leading-none text-primary sm:text-[3.25rem]">
            {t('welcome.brand')}
          </div>
        </div>

        {/* Title */}
        <h1 className="font-editorial text-[2.3rem] font-bold leading-tight tracking-normal text-foreground sm:text-[2.85rem]">
          {t('welcome.title')}
        </h1>

        <div className="mt-10 flex min-h-12 flex-wrap items-center justify-center gap-3">
          {sampleStatus ?? <>
            <motion.button
              type="button"
              onClick={onTry ?? onContinue}
              className={cn(
                'group inline-flex items-center justify-center gap-2.5',
                ONBOARDING_PRIMARY_ACTION_CLASS,
                'h-12 min-w-38 px-6',
              )}
              whileHover={shouldReduceMotion ? undefined : { y: -1 }}
              whileTap={shouldReduceMotion ? undefined : { scale: 0.98 }}
              transition={{ duration: shouldReduceMotion ? 0 : 0.15, ease: 'easeOut' }}
            >
              {t(onTry ? 'welcome.trySample' : 'welcome.getStarted')}
              <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
            </motion.button>
            {onTry && <Button variant="outline" className="h-12 rounded-lg px-6" onClick={onContinue}>{t('welcome.getStarted')}</Button>}
          </>}
        </div>
        {onTry && <p className="mt-4 text-xs leading-5 text-muted-foreground">{t('welcome.sampleHint')}</p>}
      </motion.div>

      {/* Language toggle - bottom left */}
      <div className="absolute bottom-6 left-6 z-10">
        <OnboardingLanguageSelector language={language} onChange={onLanguageChange} />
      </div>
    </div>
  );
};

export default WelcomeScreen;
