import { useState } from 'react';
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
  const [editing, setEditing] = useState(Boolean(creation.description));
  const reduceMotion = useReducedMotion() ?? false;
  const description = origin?.originalDescription;
  if (origin && description && !editing && !pending) {
    return (
      <fieldset disabled={disabled} className="min-w-0 space-y-2">
        {origin.intent?.reference ? (
          <PersonaReferenceSummary
            draft={origin}
            onEdit={(refresh) => controller.editCustomReference({
              ...origin, personaId: creation.personaId, authoringLocale: creation.authoringLocale,
              name: config.name, description: config.description, config, revision: creation.revision - 1,
            }, refresh)}
          />
        ) : (
          <button
            type="button"
            className="flex w-full items-center justify-between gap-3 rounded-md bg-muted/30 px-3 py-2 text-sm"
            onClick={() => {
              setEditing(true);
              controller.editDescription(description);
            }}
          >
            <span className="truncate">{description}</span>
            <span className="shrink-0 text-xs text-primary">{t('personaPreview.reference.edit')}</span>
          </button>
        )}
        <p className="text-xs text-muted-foreground" data-testid="persona-authoring-language">
          {t(`personaPreview.authoringLanguage.${controller.authoringLocale}`)}
        </p>
      </fieldset>
    );
  }
  return (
    <fieldset disabled={disabled} className="min-w-0 space-y-3">
      <PersonaCreationPanel
        controller={controller}
        shouldReduceMotion={reduceMotion}
        onCancel={origin || pending ? clearDescription : undefined}
        cancelLabel={t(origin ? 'personaPreview.cancelDescriptionEdit' : 'personaPreview.clearDescription')}
        embedded
      />
    </fieldset>
  );
}
