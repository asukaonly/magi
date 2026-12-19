import { useTranslation } from 'react-i18next';
import type { LLMProviderTTSConfig } from '@/api/modules/config';
import { Input } from '@/components/ui/input';
import { elevatedField } from '@/components/ui/field-styles';
import { selectTriggerClassName } from './providerEditorStyles';
import { ProviderKeyField } from './ProviderKeyField';
import { Switch } from '@/components/ui/switch';
import { LabeledSelectField } from '@/components/settings/form-fields';

export function TTSProviderFields({ value, onChange }: { value: LLMProviderTTSConfig; onChange: (value: LLMProviderTTSConfig) => void }) {
  const { t } = useTranslation('app');
  return <fieldset className="space-y-3 rounded-lg bg-muted/30 p-4">
    <legend className="text-sm font-semibold">{t('tts.providerTitle')}</legend>
    <label className="flex items-center justify-between gap-3 text-sm">{t('tts.enabled')}
      <Switch checked={value.enabled} onCheckedChange={(enabled) => onChange({ ...value, enabled })} />
    </label>
    {value.enabled && <>
      <p className="text-xs text-muted-foreground">{t('tts.providerHint')}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <LabeledSelectField triggerClassName={selectTriggerClassName} label={t('tts.protocol')} value={value.protocol ?? 'openai'}
          options={['openai', 'openai_compatible', 'minimax', 'dashscope'].map((protocol) => ({ value: protocol, label: t(`tts.protocols.${protocol}`) }))}
          onChange={(protocol) => {
            if (protocol === 'openai' || protocol === 'openai_compatible' || protocol === 'minimax' || protocol === 'dashscope') onChange({ ...value, protocol, base_url: '' });
          }} />
        <label className="flex flex-col gap-2 text-sm">{t('tts.endpoint')}<Input density="comfortable" className={elevatedField} value={value.base_url ?? ''}
          placeholder={value.protocol === 'openai_compatible' ? 'http://127.0.0.1:8880/v1' : value.protocol === 'minimax' ? 'https://api.minimax.io/v1' : value.protocol === 'dashscope' ? 'https://dashscope.aliyuncs.com/api/v1' : undefined}
          onChange={(e) => onChange({ ...value, base_url: e.target.value })} /></label>
        <ProviderKeyField
          label={t('tts.apiKey')}
          value={value.api_key ?? ''}
          onChange={(apiKey) => onChange({ ...value, api_key: apiKey })}
        />
        <label className="flex flex-col gap-2 text-sm">{t('tts.timeout')}<Input density="comfortable" className={elevatedField} type="number" min="1" max="180" value={value.timeout ?? 90} onChange={(e) => onChange({ ...value, timeout: Number(e.target.value) })} /></label>
      </div>
      {value.protocol === 'openai_compatible' && <p className="text-xs leading-5 text-muted-foreground">{t('tts.selfHostedHint')}</p>}
    </>}
  </fieldset>;
}
