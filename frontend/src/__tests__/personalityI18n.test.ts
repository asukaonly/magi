import { describe, expect, it } from 'vitest';
import enApp from '@/i18n/locales/en/app.json';
import enOnboarding from '@/i18n/locales/en/onboarding.json';
import zhCnApp from '@/i18n/locales/zh-CN/app.json';
import zhCnOnboarding from '@/i18n/locales/zh-CN/onboarding.json';

const REQUIRED_PERSONALITY_KEYS = [
  'personality.sections.identityCore',
  'personality.sections.idiolect',
  'personality.sections.registers',
  'personality.sections.situationalShifts',
  'personality.sections.closenessGrowth',
  'personality.sectionDescriptions.basicProfile',
  'personality.sectionDescriptions.identityCore',
  'personality.sectionDescriptions.registers',
  'personality.sectionDescriptions.situationalShifts',
  'personality.sectionDescriptions.closenessGrowth',
  'personality.fields.identityStatement',
  'personality.fields.freeformPrompt',
  'personality.validationIssues.freeformLength',
  'personality.freeform.mode',
  'personality.freeform.assisted',
  'personality.freeform.structured',
  'personality.freeform.write',
  'personality.freeform.placeholder',
  'personality.freeform.required',
  'personality.freeform.hint',
  'personality.freeform.switchHint',
  'personality.fields.valuesLoved',
  'personality.fields.valuesRejected',
  'personality.fields.attentionBiases',
  'personality.fields.sentenceStyle',
  'personality.fields.vocabAvailable',
  'personality.fields.vocabAvoided',
  'personality.fields.structuralQuirks',
  'personality.fields.chatBehavior',
  'personality.fields.registerDescription',
  'personality.fields.registerBehavior',
  'personality.fields.registerExamples',
  'personality.fields.situationalShiftCard',
  'personality.fields.shiftWhen',
  'personality.fields.shiftBehavior',
  'personality.fields.seriousClamp',
  'personality.fields.closenessFamiliar',
  'personality.fields.closenessClose',
  'personality.fields.closenessTurningPoint',
  'personality.fieldHelp.description',
  'personality.fieldHelp.identityStatement',
  'personality.fieldHelp.registerExamples',
  'personality.fieldHelp.shiftWhen',
  'personality.fieldHelp.shiftBehavior',
  'personality.fieldHelp.seriousClamp',
  'personality.fieldHelp.closenessFamiliar',
  'personality.fieldHelp.closenessClose',
  'personality.fieldHelp.closenessTurningPoint',
  'personality.fieldHelp.appearancePrompt',
  'personality.placeholders.registerExamples',
  'personality.actions.addSituationalShift',
  'personality.actions.removeSituationalShift',
  'personality.actions.viewClosenessTitle',
  'personality.actions.viewClosenessConfirm',
  'personality.actions.viewClosenessReveal',
  'personality.generationStages.base',
  'personality.generationStages.registers',
  'personality.generationStages.dynamics',
  'personality.generationStages.bootstrap',
  'personality.generationStages.appearance',
  'personality.generationStages.integrate',
  'personality.registers.chat',
  'personality.registers.analysis',
  'personality.registers.task',
  'personality.registers.emotional',
  'personality.registers.crisis',
  'personality.validation.ready',
  'personality.validation.missing',
  'personality.validation.expertReady',
  'personality.validation.expertMissing',
  'personality.validationIssues.situationalShiftCount',
  'personality.validationIssues.situationalShiftShape',
  'personality.validationIssues.seriousClampRequired',
  'personality.validationIssues.allRegisters',
  'personality.validationIssues.examplesFormat',
  'personality.validationIssues.bootstrap',
  'personality.relationship.title',
  'personality.relationship.empty',
  'personality.relationship.stats',
  'personality.relationship.stages.initial',
  'personality.relationship.stages.familiar',
  'personality.relationship.stages.close',
  'personality.relationship.categories.style',
  'personality.relationship.categories.boundary',
  'personality.relationship.categories.shared_moment',
] as const;

const REQUIRED_ONBOARDING_PERSONA_KEYS = [
  'personaPreview.generationStages.base',
  'personaPreview.generationStages.registers',
  'personaPreview.generationStages.dynamics',
  'personaPreview.generationStages.bootstrap',
  'personaPreview.generationStages.appearance',
  'personaPreview.generationStages.integrate',
  'personality.sections.situationalShifts',
  'personality.sections.closenessGrowth',
  'personality.fields.seriousClamp',
  'personality.actions.viewClosenessConfirm',
  'personality.actions.viewClosenessReveal',
] as const;

const localeResources = {
  en: enApp,
  'zh-CN': zhCnApp,
} as const;

const onboardingLocaleResources = {
  en: enOnboarding,
  'zh-CN': zhCnOnboarding,
} as const;

const getValue = (resource: unknown, key: string): unknown =>
  key.split('.').reduce<unknown>((current, part) => {
    if (!current || typeof current !== 'object') return undefined;
    return (current as Record<string, unknown>)[part];
  }, resource);

describe('personality i18n', () => {
  it('keeps the persona editor translation keys in every app locale', () => {
    for (const [locale, resource] of Object.entries(localeResources)) {
      const missingKeys = REQUIRED_PERSONALITY_KEYS.filter((key) => {
        const value = getValue(resource, key);
        return typeof value !== 'string' || value.length === 0;
      });

      expect(missingKeys, `${locale} missing keys`).toEqual([]);
    }
  });

  it('keeps onboarding persona generation stages and profile keys translated in every locale', () => {
    for (const [locale, resource] of Object.entries(onboardingLocaleResources)) {
      const missingKeys = REQUIRED_ONBOARDING_PERSONA_KEYS.filter((key) => {
        const value = getValue(resource, key);
        return typeof value !== 'string' || value.length === 0;
      });

      expect(missingKeys, `${locale} missing onboarding keys`).toEqual([]);
    }
  });
});
