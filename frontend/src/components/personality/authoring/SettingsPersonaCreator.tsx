import { useReducedMotion } from 'framer-motion';
import { useTranslation } from 'react-i18next';
import type { LanguageCode } from '@/api/modules/config';
import { PersonaCreationPanel } from './PersonaCreationPanel';
import { PersonaReferenceSummary } from './PersonaReferenceSummary';
import { usePersonaGenerationController } from './usePersonaGenerationController';
import { authoredGenerationInput } from './settingsPersonaDraft';
import type { SettingsPersonaCreation } from './useSettingsPersonaDraft';

export function SettingsPersonaCreator({ session, locale, disabled }: {
  session: SettingsPersonaCreation;
  locale: LanguageCode;
  disabled: boolean;
}) {
  const { t } = useTranslation('onboarding');
  const { draft, onCreationDraftChange, onGenerated, clearDescription } = session;
  const { creation, config, origin } = draft;
  const controller = usePersonaGenerationController({
    disabled,
    locale: creation.authoringLocale ?? locale,
    currentConfig: authoredGenerationInput(draft),
    initialCreationDraft: creation,
    onCreationDraftChange,
    onGenerated,
  });
  const pending = Boolean(creation.description.trim());
  const reduceMotion = useReducedMotion() ?? false;
  return (
    <fieldset disabled={disabled} className="min-w-0 space-y-3">
      {!pending && origin?.intent?.reference && (
        <PersonaReferenceSummary
          draft={origin}
          onEdit={(refresh) => controller.editCustomReference({
            ...origin, personaId: creation.personaId, authoringLocale: creation.authoringLocale,
            name: config.name, description: config.description, config, revision: creation.revision - 1,
          }, refresh)}
        />
      )}
      {!pending && origin?.originalDescription && !origin.intent?.reference && (
        <button type="button" className="flex w-full items-center justify-between gap-3 rounded-md bg-muted/30 px-3 py-2 text-sm"
          onClick={() => controller.editDescription(origin.originalDescription || '')}>
          <span className="truncate">{origin.originalDescription}</span>
          <span className="shrink-0 text-xs text-primary">{t('personaPreview.reference.edit')}</span>
        </button>
      )}
      <PersonaCreationPanel
        controller={controller}
        shouldReduceMotion={reduceMotion}
        onCancel={pending ? clearDescription : undefined}
        embedded
      />
    </fieldset>
  );
}
