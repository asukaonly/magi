import { useId, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { LLMProviderConfig } from '@/api/modules/config';
import { SelectField } from '@/components/config-forms/fields';
import { FieldRow } from '@/components/ui/field-row';
import { Input } from '@/components/ui/input';
import { ChoiceField } from '@/components/ui/select';
import { cn } from '@/lib/utils';
import { updateCommonBaseUrl } from './onboardingProviderConfig';
import { ONBOARDING_FIELD_CLASS } from './onboardingStyles';
import type { useOnboardingProviderSelection } from './useOnboardingProviderSelection';

type ModelFieldsProps = Pick<
  ReturnType<typeof useOnboardingProviderSelection>,
  'currentCoreModel' | 'currentContextModel' | 'activeChatModelOptions' | 'updateActiveProvider'
> & {
  provider: LLMProviderConfig;
  defaultBaseUrl?: string;
  children: ReactNode;
};

const fieldClass = cn('h-10 w-full min-w-0 px-3 text-sm', ONBOARDING_FIELD_CLASS);
const labelClass = 'flex min-w-0 flex-col gap-2 text-sm font-medium';

export function OnboardingModelFields({
  provider,
  defaultBaseUrl,
  currentCoreModel,
  currentContextModel,
  activeChatModelOptions,
  updateActiveProvider,
  children,
}: ModelFieldsProps) {
  const { t } = useTranslation('onboarding');
  const settingsId = useId();
  const [expanded, setExpanded] = useState(true);
  const custom = provider.provider_type === 'custom';
  // Editing one ID can briefly make it equal the other. Only an empty fast field restores inheritance.
  const [inheritFastModel, setInheritFastModel] = useState(
    () => !currentContextModel || currentContextModel === currentCoreModel,
  );
  const addressLabel = t(custom ? 'llmSetup.baseUrlLabel' : 'llmSetup.baseUrlOptionalLabel');
  const address = (
    <FieldRow label={addressLabel} className={cn(!custom && 'md:col-span-2')}>
      {(attrs) => (
        <Input
          {...attrs}
          data-testid="llm-setup-base-url"
          aria-label={addressLabel}
          className={ONBOARDING_FIELD_CLASS}
          value={provider.services.chat.base_url || provider.base_url || ''}
          placeholder={custom ? t('llmSetup.baseUrlPlaceholder') : defaultBaseUrl || t('llmSetup.baseUrlDefaultPlaceholder')}
          onChange={(event) => {
            const url = event.target.value;
            updateActiveProvider((draft) => updateCommonBaseUrl(draft, url));
          }}
        />
      )}
    </FieldRow>
  );

  function modelField(role: 'core' | 'auxiliary') {
    const core = role === 'core';
    const label = t(core ? 'llmSetup.coreModelLabel' : 'llmSetup.fastModelLabel');
    const model = core ? currentCoreModel : currentContextModel;
    const inherited = custom && !core && inheritFastModel;
    const placeholder = core ? t('llmSetup.coreModelPlaceholder') : currentCoreModel || t('llmSetup.fastModelPlaceholder');
    const onChange = (id: string) => {
      if (custom && !core) setInheritFastModel(!id.trim());
      const nextCore = core ? id : currentCoreModel;
      const nextFast = core ? (custom && inheritFastModel ? id : currentContextModel) : id;
      updateActiveProvider(() => undefined, { core: nextCore, auxiliary: nextFast.trim() || nextCore });
    };
    return (
      <label className={labelClass} data-testid={core ? 'llm-setup-core-model' : 'llm-setup-fast-model'}>
        <span className="flex flex-wrap items-baseline gap-x-2">
          {label}
          <span className="text-xs font-normal text-muted-foreground">
            {t(core ? 'llmSetup.coreModelUsage' : 'llmSetup.fastModelUsage')}
          </span>
        </span>
        {custom ? (
          <Input
            data-testid={core ? 'llm-setup-custom-model' : 'llm-setup-custom-fast-model'}
            aria-label={label}
            className={ONBOARDING_FIELD_CLASS}
            value={inherited ? '' : model}
            placeholder={placeholder}
            onChange={(event) => onChange(event.target.value)}
          />
        ) : (
          <SelectField
            className="w-full"
            triggerClassName={cn(fieldClass, '[&>span]:truncate [&>svg]:shrink-0')}
            value={model}
            ariaLabel={label}
            allowEmpty={false}
            placeholder={model || placeholder}
            searchable
            searchThreshold={10}
            searchPlaceholder={t('llm.modelSelection.searchPlaceholder')}
            noResultsText={t('llm.modelSelection.noSearchResults')}
            options={activeChatModelOptions}
            onChange={onChange}
          />
        )}
      </label>
    );
  }

  return (
    <>
      {custom && (
        <div className="grid items-end gap-4 md:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)_minmax(0,0.75fr)]">
          {address}
          {modelField('core')}
          <label className={labelClass}>
            {t('llmSetup.apiFormatLabel')}
            <ChoiceField
              ariaLabel={t('llmSetup.apiFormatLabel')}
              className={fieldClass}
              value={provider.api_format || 'openai'}
              options={[
                { value: 'openai', label: t('llm.apiFormatOptions.openai') },
                { value: 'anthropic', label: t('llm.apiFormatOptions.anthropic') },
              ]}
              onChange={(format) => updateActiveProvider((draft) => { draft.api_format = format; })}
            />
          </label>
        </div>
      )}
      {children}
      <div className="border-t border-border/70 pt-2">
        <button
          type="button"
          data-testid="llm-setup-advanced-toggle"
          aria-expanded={expanded}
          aria-controls={settingsId}
          className="flex min-h-9 w-full items-center justify-between gap-2 rounded-md text-left text-sm font-semibold focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/20"
          onClick={() => setExpanded((visible) => !visible)}
        >
          {t(custom ? 'llmSetup.customModelSettings' : 'llmSetup.modelSettings')}
          <span className="inline-flex shrink-0 items-center gap-1 text-xs font-normal text-muted-foreground">
            {t(expanded ? 'llmSetup.collapse' : 'llmSetup.expand')}
            <ChevronDown className={cn('h-4 w-4 motion-safe:transition-transform', expanded && 'rotate-180')} aria-hidden="true" />
          </span>
        </button>
        <div id={settingsId} hidden={!expanded}>
          <div className="grid items-end gap-4 pt-2 md:grid-cols-2">
            {!custom && modelField('core')}
            {modelField('auxiliary')}
            {custom ? (
              <FieldRow label={t('llmSetup.customNameLabel')}>
                {(attrs) => (
                  <Input
                    {...attrs}
                    data-testid="llm-setup-custom-name"
                    aria-label={t('llmSetup.customNameLabel')}
                    className={ONBOARDING_FIELD_CLASS}
                    value={provider.display_name || ''}
                    onChange={(event) => {
                      const displayName = event.target.value;
                      updateActiveProvider((draft) => { draft.display_name = displayName; });
                    }}
                  />
                )}
              </FieldRow>
            ) : address}
          </div>
        </div>
      </div>
    </>
  );
}
