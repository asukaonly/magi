import { demoCast } from '@/runtime/demo/companion';
import enDemo from './locales/en/demo.json';
import enDemoReader from './locales/en/demoReader.json';
import zhDemo from './locales/zh-CN/demo.json';
import zhDemoReader from './locales/zh-CN/demoReader.json';
import zhControls from './locales/zh-CN/controls.json';
import enControls from './locales/en/controls.json';
import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import enTimelineDay from './locales/en/timeline-day.json';
import enTimelinePeriod from './locales/en/timeline-period.json';
import enTimelineExperience from './locales/en/timeline-experience.json';
import enApp from './locales/en/app.json';
import enOnboarding from './locales/en/onboarding.json';
import enControl from './locales/en/control.json';
import zhTimelineDay from './locales/zh-CN/timeline-day.json';
import zhTimelinePeriod from './locales/zh-CN/timeline-period.json';
import zhTimelineExperience from './locales/zh-CN/timeline-experience.json';
import zhApp from './locales/zh-CN/app.json';
import zhOnboarding from './locales/zh-CN/onboarding.json';
import zhControl from './locales/zh-CN/control.json';
import { resolveInitialLanguage, toI18nLanguage } from '@/utils/language';

const defaultLanguage = toI18nLanguage(resolveInitialLanguage());
i18n.on('languageChanged', (language: string) => {
  if (!i18n.isInitialized) return;
  const normalized = language.startsWith('zh') ? 'zh' : 'en';
  localStorage.setItem('magi_language', normalized);
  document.documentElement.lang = toI18nLanguage(normalized);
});

void i18n.use(initReactI18next).init({
  resources: {
    'zh-CN': {
      app: {
        ...zhApp,
        controls: zhControls,
        timeline: {
          ...zhApp.timeline,
          readDay: zhTimelineDay,
          readPeriod: zhTimelinePeriod,
          readExperience: zhTimelineExperience,
        },
      },
      onboarding: zhOnboarding,
      demo: { ...zhDemo, cast: demoCast.zh },
      demoReader: zhDemoReader,
      control: zhControl,
    },
    en: {
      app: {
        ...enApp,
        controls: enControls,
        timeline: {
          ...enApp.timeline,
          readDay: enTimelineDay,
          readPeriod: enTimelinePeriod,
          readExperience: enTimelineExperience,
        },
      },
      onboarding: enOnboarding,
      demo: { ...enDemo, cast: demoCast.en },
      demoReader: enDemoReader,
      control: enControl,
    },
  },
  lng: defaultLanguage,
  fallbackLng: 'zh-CN',
  interpolation: {
    escapeValue: false,
  },
  defaultNS: 'app',
  ns: ['app', 'onboarding', 'control', 'demo', 'demoReader'],
});

document.documentElement.lang = defaultLanguage;

export default i18n;
