import { FieldRow } from '@/components/ui/field-row';
import { elevatedField } from '@/components/ui/field-styles';
import { Input } from '@/components/ui/input';
import { selectTriggerClassName } from './providerEditorStyles';
import { useTranslation } from 'react-i18next';

import { SelectField } from '@/components/config-forms/fields';
import { Switch } from '@/components/ui/switch';
import type { LLMModelMetadataOverride, ModelVendor } from '@/api/modules/config';
import type { ProviderWorkbenchModelItem } from '@/components/config-forms/llm-provider-workbench-models';
import { cn } from '@/lib/utils';

interface LLMProviderChatModelFieldsProps {
  model: ProviderWorkbenchModelItem;
  modelOverride?: LLMModelMetadataOverride;
  isSettingsSurface: boolean;
  onModelOverrideChange: (modelId: string, updater: (draft: LLMModelMetadataOverride) => void) => void;
}

const VENDOR_OPTIONS: ReadonlyArray<{ value: ModelVendor; labelKey: string }> = [
  { value: 'generic', labelKey: 'llm.modelFields.vendorOptions.generic' },
  { value: 'openai', labelKey: 'llm.modelFields.vendorOptions.openai' },
  { value: 'deepseek', labelKey: 'llm.modelFields.vendorOptions.deepseek' },
  { value: 'anthropic', labelKey: 'llm.modelFields.vendorOptions.anthropic' },
  { value: 'glm', labelKey: 'llm.modelFields.vendorOptions.glm' },
  { value: 'dashscope', labelKey: 'llm.modelFields.vendorOptions.dashscope' },
  { value: 'grok', labelKey: 'llm.modelFields.vendorOptions.grok' },
  { value: 'gemini', labelKey: 'llm.modelFields.vendorOptions.gemini' },
  { value: 'kimi', labelKey: 'llm.modelFields.vendorOptions.kimi' },
  { value: 'minimax', labelKey: 'llm.modelFields.vendorOptions.minimax' },
  { value: 'xiaomimimo', labelKey: 'llm.modelFields.vendorOptions.xiaomimimo' },

];

export function LLMProviderChatModelFields({
  model,
  modelOverride,
  isSettingsSurface,
  onModelOverrideChange,
}: LLMProviderChatModelFieldsProps) {
  const { t } = useTranslation('onboarding');

  const effectiveVendor: ModelVendor = (modelOverride?.vendor ?? model.vendor ?? 'generic') as ModelVendor;
  const vendorIsOverridden = modelOverride?.vendor != null;

  function tokenLimitField(limit: 'context_window' | 'max_output_tokens', label: string, hint?: string) {
    const tokens = modelOverride?.limits?.[limit] ?? model.limits[limit];
    return (
      <FieldRow label={label} hint={hint}>
        {(attrs) => (
          <div className="relative">
            <Input
              {...attrs}
              density="comfortable"
              className={cn(elevatedField, 'pr-8')}
              type="number"
              min={1}
              step={1}
              value={(tokens ?? 0) / 1000 || ''}
              onChange={(event) => {
                const nextValue = event.target.value.trim();
                onModelOverrideChange(model.id, (draft) => {
                  draft.limits = { ...draft.limits, [limit]: nextValue ? Number(nextValue) * 1000 : undefined };
                });
              }}
            />
            <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-sm text-muted-foreground">K</span>
          </div>
        )}
      </FieldRow>
    );
  }

  return (
    <>
      <label className="flex flex-col gap-2">
        <span className="text-sm font-medium">{t('llm.modelFields.vendor')}</span>
        <SelectField
          ariaLabel={t('llm.modelFields.vendor')}
          className="w-full"
          triggerClassName={selectTriggerClassName}
          value={effectiveVendor}
          allowEmpty={false}
          options={VENDOR_OPTIONS.map((option) => ({
            label: t(option.labelKey),
            value: option.value,
          }))}
          onChange={(nextValue) =>
            onModelOverrideChange(model.id, (draft) => {
              const resolvedVendor = nextValue as ModelVendor;
              // Writing the same value as the underlying model.vendor still
              // marks an override; that's intentional so the API round-trip
              // preserves the user's explicit choice even if defaults change.
              draft.vendor = resolvedVendor;
            })
          }
        />
        <span className="block text-xs text-muted-foreground">
          {vendorIsOverridden
            ? t('llm.modelFields.vendorHint.overridden')
            : t('llm.modelFields.vendorHint.default')}
        </span>
      </label>

      <div className={cn('grid gap-3', !isSettingsSurface && 'md:grid-cols-2 xl:grid-cols-3')}>
        {([
          ['vision', t('llm.modelFields.vision')],
          ['tool_calling', t('llm.modelFields.toolCalling')],
          ['reasoning', t('llm.modelFields.reasoning')],
        ] as const).map(([field, label]) => {
          const checked = Boolean(modelOverride?.capabilities?.[field] ?? model.capabilities[field]);

          return (
            <div
              key={field}
              className="flex items-center justify-between rounded-xl bg-background/80 px-3 py-2.5"
            >
              <span className="text-sm text-foreground">{label}</span>
              <Switch
                aria-label={label}
                checked={checked}
                onCheckedChange={(nextValue) =>
                  onModelOverrideChange(model.id, (draft) => {
                    draft.capabilities = { ...(draft.capabilities || {}), [field]: nextValue };
                  })
                }
              />
            </div>
          );
        })}
      </div>

      <div className={cn('grid gap-4', !isSettingsSurface && 'lg:grid-cols-3')}>
        {tokenLimitField('context_window', t('llm.modelFields.contextWindow'))}
        {tokenLimitField('max_output_tokens', t('llm.modelFields.maxOutputTokens'), t('llm.modelFields.maxOutputTokensHelp'))}
      </div>
    </>
  );
}
