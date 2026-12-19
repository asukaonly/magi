import { useTranslation } from 'react-i18next';
import type { LLMProviderASRConfig } from '@/api/modules/config';
import { ProviderInputField, ProviderKeyField } from './ProviderFields';
import { Switch } from '@/components/ui/switch';

export function ASRProviderFields({ value, onChange }: { value: LLMProviderASRConfig; onChange: (value: LLMProviderASRConfig) => void }) {
  const { t } = useTranslation('app');
  return <fieldset className="space-y-3 rounded-lg bg-muted/30 p-4">
    <legend className="text-sm font-semibold">{t('asr.providerTitle')}</legend>
    <label className="flex items-center justify-between gap-3 text-sm">{t('asr.providerEnabled')}
      <Switch checked={value.enabled} onCheckedChange={(enabled) => onChange({ ...value, enabled })} />
    </label>
    {value.enabled && <>
      <p className="text-xs text-muted-foreground">{t('asr.providerHint')}</p>
      <ProviderInputField
        label={t('asr.model')} value={value.model ?? ''}
        onChange={(event) => onChange({ ...value, model: event.target.value })}
      />
      <details className="space-y-3 text-sm">
        <summary className="cursor-pointer">{t('asr.connectionOverrides')}</summary>
        <div className="grid gap-3 pt-3 sm:grid-cols-2">
          <ProviderInputField
            label={t('asr.endpoint')} value={value.base_url ?? ''}
            onChange={(event) => onChange({ ...value, base_url: event.target.value })}
          />
          <ProviderKeyField
            label={t('asr.apiKey')}
            value={value.api_key ?? ''}
            onChange={(apiKey) => onChange({ ...value, api_key: apiKey })}
          />
          <ProviderInputField
            label={t('tts.timeout')} type="number" min={5} max={180} step={1}
            value={value.timeout}
            onChange={(event) => onChange({ ...value, timeout: Number(event.target.value) })}
          />
        </div>
      </details>
    </>}
  </fieldset>;
}
