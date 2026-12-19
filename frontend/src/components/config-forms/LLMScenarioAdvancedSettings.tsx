import { FieldRow } from '@/components/ui/field-row';
import { elevatedField } from '@/components/ui/field-styles';
import { Input } from '@/components/ui/input';
import { useTranslation } from 'react-i18next';

import type { LLMScenario } from '@/api/modules/config';
import { cn } from '@/lib/utils';

interface ScenarioConcurrencyState {
  effectiveMaxConcurrency: number | null;
  sharedScenarios: LLMScenario[];
}

interface LLMScenarioAdvancedSettingsProps {
  scenario: LLMScenario;
  concurrencyState: ScenarioConcurrencyState;
  expanded: boolean;
  isSettingsSurface: boolean;
  disabled?: boolean;
  onToggle: () => void;
  onMaxConcurrencyChange: (scenario: LLMScenario, value: number | null) => void;
}

export function LLMScenarioAdvancedSettings({
  scenario,
  concurrencyState,
  expanded,
  isSettingsSurface,
  disabled = false,
  onToggle,
  onMaxConcurrencyChange,
}: LLMScenarioAdvancedSettingsProps) {
  const { t } = useTranslation('onboarding');
  const sharedScenarioTitles = concurrencyState.sharedScenarios.map((sharedScenario) =>
    t(`llm.scenarios.${sharedScenario}.title`)
  );

  return (
    <div
      className={cn(
        'mt-3 space-y-3',
        isSettingsSurface ? 'pt-1' : 'border-t border-border/60 pt-3'
      )}
    >
      <button
        type="button"
        className={cn(
          'text-sm font-medium text-primary underline-offset-4 hover:underline',
          disabled && 'cursor-not-allowed opacity-50 hover:no-underline'
        )}
        disabled={disabled}
        onClick={onToggle}
      >
        {expanded ? t('llm.hideAdvanced') : t('llm.showAdvanced')}
      </button>

      {expanded ? (
        <div className="space-y-2">
          <FieldRow label={t('llm.fields.maxConcurrency')} hint={t('llm.modelSelection.maxConcurrencyHelp')}>
            {(attrs) => (
              <Input
                density="comfortable"
                {...attrs}
                className={elevatedField}
                type="number"
                min={1}
                step={1}
                disabled={disabled}
                value={
                  concurrencyState.effectiveMaxConcurrency !== null
                    ? String(concurrencyState.effectiveMaxConcurrency)
                    : ''
                }
                placeholder={t('llm.modelSelection.maxConcurrencyPlaceholder')}
                onChange={(event) => {
                  const nextValue = event.target.value.trim();
                  onMaxConcurrencyChange(
                    scenario,
                    nextValue ? Number(nextValue) : null
                  );
                }}
              />
            )}
          </FieldRow>
          {sharedScenarioTitles.length > 0 ? (
            <p className="text-xs leading-5 text-muted-foreground">
              {t('llm.modelSelection.sharedConcurrencyHint', {
                scenarios: sharedScenarioTitles.join(', '),
              })}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}