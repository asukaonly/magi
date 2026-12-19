import { useLayoutEffect, useRef, useState } from 'react';
import { Activity } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { LLMProviderConfig, TestLLMProviderConnectionResponse } from '@/api/modules/config';
import { Button } from '@/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { asEventHandler } from '@/utils/as-event-handler';
import { getErrorMessage } from '@/utils/error-handler';
import { SelectField } from './fields';
import type { LLMProviderConfigurationSectionProps } from './llm-provider-editor-types';
import type { ProviderWorkbenchModelItem } from './llm-provider-workbench-models';
import { LLMProviderTestStatus } from './LLMProviderTestStatus';
import { selectTriggerClassName, selectMenuClassName } from './providerEditorStyles';

interface ProviderConnectionTestProps {
  providerId: string;
  provider: LLMProviderConfig;
  models: ProviderWorkbenchModelItem[];
  expanded: boolean;
  disabled: boolean;
  onTest: LLMProviderConfigurationSectionProps['onTestProviderConnection'];
}

interface TestStatus {
  loading?: boolean;
  error?: string;
  result?: TestLLMProviderConnectionResponse;
}

export function ProviderConnectionTest({ providerId, provider, models, expanded, disabled, onTest }: ProviderConnectionTestProps) {
  const { t } = useTranslation('onboarding');
  const [selection, setSelection] = useState('');
  const model = models.some((item) => item.id === selection) ? selection : models[0]?.id || '';
  const [status, setStatus] = useState<TestStatus | null>(null);
  const activeTest = useRef<symbol | null>(null);

  // The editor replaces its immutable draft on every edit. Never serialize credentials as cache keys.
  useLayoutEffect(() => {
    setStatus(null);
    return () => { activeTest.current = null; };
  }, [providerId, provider, model]);

  // Collapsing the service removes the popover but keeps the draft's check alive.
  if (!expanded) return null;

  const testConnection = asEventHandler(async () => {
    if (disabled || !model || activeTest.current) return;
    const token = Symbol();
    activeTest.current = token;
    setStatus({ loading: true });
    try {
      const result = await onTest(providerId, model, provider);
      if (activeTest.current === token) setStatus({ result });
    } catch (error) {
      if (activeTest.current === token) {
        setStatus({ error: getErrorMessage(error) || t('llm.providerConfiguration.testFailed') });
      }
    } finally {
      if (activeTest.current === token) activeTest.current = null;
    }
  });

  return (
    // Keep outside dismissal on the test layer, away from the editor's discard guard.
    <Popover modal>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={t('llm.actions.testConnection')}
          title={t('llm.actions.testConnection')}
          className="relative h-8 w-8 rounded-md bg-[hsl(var(--settings-shell-elevated)/0.58)] p-0 text-muted-foreground shadow-none transition-[background-color,color] duration-200 hover:bg-[hsl(var(--settings-shell-elevated)/0.92)] hover:text-foreground data-[state=open]:bg-[hsl(var(--settings-shell-elevated)/0.92)] data-[state=open]:text-foreground"
          disabled={disabled}
        >
          <Activity className="h-4 w-4" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        constrainHeight
        align="end"
        sideOffset={8}
        aria-label={t('llm.providerConfiguration.testTitle')}
        className="flex w-[min(320px,calc(100vw-3rem))] flex-col gap-3 rounded-lg border-0 bg-background p-3 shadow-[0_18px_42px_hsl(var(--shadow-color)/0.18),inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.18)]"
      >
        <div className="text-sm font-semibold leading-6 text-foreground">{t('llm.providerConfiguration.testTitle')}</div>
        <label className="flex flex-col gap-2">
          <span className="text-sm font-medium leading-6">{t('llm.providerConfiguration.testModelLabel')}</span>
          <SelectField
            value={model}
            ariaLabel={t('llm.providerConfiguration.testModelLabel')}
            allowEmpty={false}
            disabled={!models.length}
            placeholder={t('llm.providerConfiguration.testModelEmpty')}
            options={models.map((model) => ({ label: model.label, value: model.id }))}
            triggerClassName={selectTriggerClassName}
            menuClassName={selectMenuClassName}
            onChange={setSelection}
          />
        </label>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="w-full shrink-0 gap-2"
          busy={status?.loading}
          disabled={!model}
          onClick={testConnection}
        >
          {t('llm.actions.testConnection')}
        </Button>
        {status && !status.loading && (
          <div tabIndex={0} className="min-h-12 overflow-y-auto rounded-xl focus-visible:ring-2 focus-visible:ring-ring">
            <LLMProviderTestStatus error={status.error ?? null} result={status.result ?? null} />
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}
