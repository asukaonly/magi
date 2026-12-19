import { useTranslation } from 'react-i18next';
import type { LLMProviderTTSConfig } from '@/api/modules/config';
import { FieldRow } from '@/components/ui/field-row';
import { SelectField } from './fields';
import { selectTriggerClassName } from './providerEditorStyles';
import { ProviderInputField, ProviderKeyField } from './ProviderFields';
import { Switch } from '@/components/ui/switch';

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
        <FieldRow label={t('tts.protocol')}>
          {({ id }) => (
            <SelectField
              id={id}
              ariaLabel={t('tts.protocol')}
              triggerClassName={selectTriggerClassName}
              allowEmpty={false}
              value={value.protocol ?? 'openai'}
              options={['openai', 'openai_compatible', 'minimax', 'dashscope'].map(protocol => ({
                value: protocol, label: t(`tts.protocols.${protocol}`),
              }))}
              onChange={(protocol) => {
                if (protocol === 'openai' || protocol === 'openai_compatible' || protocol === 'minimax' || protocol === 'dashscope') {
                  onChange({ ...value, protocol, base_url: '' });
                }
              }}
            />
          )}
        </FieldRow>
        <ProviderInputField
          label={t('tts.endpoint')}
          value={value.base_url ?? ''}
          placeholder={value.protocol === 'openai_compatible' ? 'http://127.0.0.1:8880/v1' : value.protocol === 'minimax' ? 'https://api.minimax.io/v1' : value.protocol === 'dashscope' ? 'https://dashscope.aliyuncs.com/api/v1' : undefined}
          onChange={(e) => onChange({ ...value, base_url: e.target.value })}
        />
        <ProviderKeyField
          label={t('tts.apiKey')}
          value={value.api_key ?? ''}
          onChange={(apiKey) => onChange({ ...value, api_key: apiKey })}
        />
        <ProviderInputField
          label={t('tts.timeout')} type="number" min={1} max={180}
          value={value.timeout ?? 90}
          onChange={(e) => onChange({ ...value, timeout: Number(e.target.value) })}
        />
      </div>
      {value.protocol === 'openai_compatible' && <p className="text-xs leading-5 text-muted-foreground">{t('tts.selfHostedHint')}</p>}
    </>}
  </fieldset>;
}
