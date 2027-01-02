import { selectTriggerClassName } from './providerEditorStyles';
import { Info } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { LLMScenario, LLMSelectionConfig } from '@/api/modules/config';
import { SelectField } from '@/components/config-forms/fields';
import { cn } from '@/lib/utils';

interface RemoteEmbeddingModelOption {
  providerId: string;
  providerName: string;
  modelId: string;
  modelLabel: string;
  dimensions: number[];
}

interface LLMRemoteEmbeddingModelSelectorProps {
  scenario: LLMScenario;
  selection: LLMSelectionConfig;
  embeddingModels: RemoteEmbeddingModelOption[];
  isSettingsSurface: boolean;
  onScenarioProviderChange: (scenario: LLMScenario, providerId: string, modelId: string) => void;
  onScenarioEmbeddingDimensionChange: (
    scenario: LLMScenario,
    dimension: number | null
  ) => void;
}

export function LLMRemoteEmbeddingModelSelector({
  scenario,
  selection,
  embeddingModels,
  isSettingsSurface,
  onScenarioProviderChange,
  onScenarioEmbeddingDimensionChange,
}: LLMRemoteEmbeddingModelSelectorProps) {
  const { t } = useTranslation('onboarding');
  const currentEmbeddingModel = embeddingModels.find(
    (model) => model.providerId === selection.provider_id && model.modelId === selection.model
  );
  const missing = Boolean(selection.model && !currentEmbeddingModel);
  const availableDimensions = currentEmbeddingModel?.dimensions.length
    ? currentEmbeddingModel.dimensions
    : selection.embedding_dimension ? [selection.embedding_dimension] : [];
  const selectedDimension =
    availableDimensions.includes(selection.embedding_dimension || -1)
      ? selection.embedding_dimension
      : (availableDimensions[0] ?? null);

  if (!missing && embeddingModels.length === 0) {
    return (
      <div
        className={cn(
          'flex items-start gap-2 rounded-lg border border-info/40 bg-info/5 px-3 py-2.5 text-sm text-info-foreground',
          isSettingsSurface && 'rounded-none border-x-0 border-b-0 border-t border-[hsl(var(--settings-subnav-border)/0.72)] bg-transparent px-0 pb-0 pt-4 text-muted-foreground'
        )}
      >
        <Info className="mt-0.5 h-4 w-4 shrink-0" />
        <span>{t('llm.modelSelection.noEmbeddingModels')}</span>
      </div>
    );
  }

  return (
    <>
      {missing && (
        <p role="status" className="mb-2 text-sm text-muted-foreground">
          {t('llm.modelSelection.savedEmbeddingMissing', { model: selection.model, provider: selection.provider_id })}
        </p>
      )}
      <label className="flex flex-col gap-2">
        <span className="text-sm font-medium">{t('llm.fields.model')}</span>
        <SelectField
          className="w-full"
          triggerClassName={selectTriggerClassName}
          value={selection.provider_id && selection.model ? `${selection.provider_id}::${selection.model}` : ''}
          allowEmpty={false}
          placeholder={t('llm.modelSelection.selectEmbeddingModel')}
          searchable
          searchThreshold={10}
          searchPlaceholder={t('llm.modelSelection.searchPlaceholder')}
          noResultsText={t('llm.modelSelection.noSearchResults')}
          options={embeddingModels.map((model) => ({
            label: `${model.modelLabel} (${model.providerName})`,
            value: `${model.providerId}::${model.modelId}`,
          }))}
          onChange={(nextValue) => {
            const matched = embeddingModels.find((item) => `${item.providerId}::${item.modelId}` === nextValue);
            if (matched) onScenarioProviderChange(scenario, matched.providerId, matched.modelId);
          }}
        />
      </label>

      <label className="flex flex-col gap-2 mt-3">
        <span className="text-sm font-medium">{t('llm.fields.embeddingDimension')}</span>
        <SelectField
          className="w-full"
          triggerClassName={selectTriggerClassName}
          value={selectedDimension ? String(selectedDimension) : ''}
          allowEmpty={false}
          placeholder={t('llm.modelSelection.selectEmbeddingDimension')}
          options={availableDimensions.map((dimension) => ({
            label: String(dimension),
            value: String(dimension),
          }))}
          onChange={(nextValue) =>
            onScenarioEmbeddingDimensionChange(
              scenario,
              nextValue ? Number(nextValue) : null
            )
          }
        />
      </label>
    </>
  );
}