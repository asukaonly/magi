import { useEffect, useRef, useState } from 'react';
import { Loader2, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { configApi, type LLMProviderConfig } from '@/api/modules/config';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

interface DiscoveryProps {
  providerId: string;
  provider: LLMProviderConfig;
  service: 'chat' | 'embedding';
  onAdd: (models: string[]) => void;
}

export function ProviderModelDiscovery({ providerId, provider, service, onAdd }: DiscoveryProps) {
  const { t } = useTranslation('onboarding');
  const draftSignal = useRef<AbortSignal | null>(null);
  const [status, setStatus] = useState<'idle' | 'loading' | 'error' | 'ready'>('idle');
  const [models, setModels] = useState<string[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [filter, setFilter] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    draftSignal.current = controller.signal;
    setStatus('idle');
    return () => controller.abort();
  }, [providerId, provider, service]);

  const discover = async () => {
    const signal = draftSignal.current;
    if (!signal || signal.aborted || status === 'loading') return;
    setStatus('loading');
    try {
      const response = await configApi.discoverLLMProviderModels({ provider_id: providerId, provider, service }, signal);
      if (signal.aborted) return;
      setFilter('');
      setModels(Array.from(new Set(response.models)));
      setSelected([]);
      setStatus('ready');
    } catch {
      if (!signal.aborted) setStatus('error');
    }
  };

  const matches = models.filter((model) => model.toLowerCase().includes(filter.trim().toLowerCase()));
  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="gap-2"
        disabled={!provider.services[service].enabled || status === 'loading'}
        onClick={() => void discover()}
      >
        {status === 'loading' ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
        {t('llm.actions.fetchModels')}
      </Button>
      {status === 'error' && (
        <p role="alert" className="basis-full text-sm text-destructive">{t('llm.providerConfiguration.fetchModelsFailed')}</p>
      )}
      {status === 'ready' && (
        <div className="min-w-0 space-y-2 rounded-lg border p-3 lg:basis-full">
          <p className="text-sm text-muted-foreground">
            {models.length ? t('llm.providerConfiguration.selectDiscovered', {
              service: t(`llm.providerConfiguration.serviceLabels.${service}`),
            }) : t('llm.providerConfiguration.noDiscovered')}
          </p>
          {models.length > 10 && (
            <Input
              aria-label={t('llm.modelSelection.searchPlaceholder')}
              placeholder={t('llm.modelSelection.searchPlaceholder')}
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
            />
          )}
          <div className="flex max-h-48 flex-wrap gap-2 overflow-auto">
            {matches.map((model) => (
              <Button key={model} type="button" size="sm" variant={selected.includes(model) ? 'default' : 'outline'}
                aria-pressed={selected.includes(model)}
                className="h-auto max-w-full whitespace-normal break-all text-left"
                onClick={() => setSelected((items) => items.includes(model)
                  ? items.filter((id) => id !== model) : [...items, model])}
              >
                {model}
              </Button>
            ))}
            {models.length > 0 && !matches.length && <p>{t('llm.modelSelection.noSearchResults')}</p>}
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" size="sm" variant="ghost" onClick={() => setStatus('idle')}>{t('common.cancel')}</Button>
            <Button type="button" size="sm" disabled={!selected.length}
              onClick={() => { onAdd(selected); setStatus('idle'); }}>
              {t('llm.providerConfiguration.addDiscovered', { count: selected.length })}
            </Button>
          </div>
        </div>
      )}
    </>
  );
}
