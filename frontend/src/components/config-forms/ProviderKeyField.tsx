import { useTranslation } from 'react-i18next';
import { FieldRow } from '@/components/ui/field-row';
import { elevatedField } from '@/components/ui/field-styles';
import { SecretField } from '@/components/ui/secret-field';

interface ProviderKeyFieldProps {
  label: string;
  ariaLabel?: string;
  value: string;
  placeholder?: string;
  onChange: (value: string) => void;
}

export function ProviderKeyField({ label, ariaLabel, value, placeholder, onChange }: ProviderKeyFieldProps) {
  const { t } = useTranslation('onboarding');
  return (
    <FieldRow label={label}>
      {(attrs) => (
        <SecretField
          {...attrs}
          aria-label={ariaLabel ?? label}
          density="comfortable"
          className={elevatedField}
          showLabel={t('llm.providerConfiguration.showKey')}
          hideLabel={t('llm.providerConfiguration.hideKey')}
          placeholder={placeholder}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </FieldRow>
  );
}
