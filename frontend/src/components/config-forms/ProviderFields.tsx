import { useTranslation } from 'react-i18next';
import { FieldRow } from '@/components/ui/field-row';
import { elevatedField } from '@/components/ui/field-styles';
import { Input, type InputProps } from '@/components/ui/input';
import { SecretField } from '@/components/ui/secret-field';

type ProviderInputProps = Pick<InputProps, 'value' | 'onChange' | 'placeholder' | 'min' | 'max' | 'step'> & {
  label: string;
  ariaLabel?: string;
  type?: 'text' | 'number';
};

export function ProviderInputField({ label, ariaLabel, ...props }: ProviderInputProps) {
  return (
    <FieldRow label={label}>
      {(attrs) => (
        <Input {...attrs} {...props} aria-label={ariaLabel ?? label} density="comfortable" className={elevatedField} />
      )}
    </FieldRow>
  );
}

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
