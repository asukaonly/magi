import { useTranslation } from 'react-i18next';
import { Input } from '@/components/ui/input';
import { ChoiceField } from '@/components/ui/select';

interface MemoryAssertionValueInputProps {
  id: string;
  value: string;
  valueOptions?: readonly string[] | null;
  disabled?: boolean;
  invalid?: boolean;
  errorMessageId?: string;
  maxLength?: number;
  onChange: (value: string) => void;
}

/** Keep the API's semantic values separate from the labels shown in the editor. */
export function MemoryAssertionValueInput({
  id,
  value,
  valueOptions,
  disabled,
  invalid,
  errorMessageId,
  maxLength = 2000,
  onChange,
}: MemoryAssertionValueInputProps) {
  const { t } = useTranslation('app');
  if (!valueOptions) {
    return (
      <Input
        id={id}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        maxLength={maxLength}
        aria-invalid={invalid}
        aria-errormessage={errorMessageId}
        className="h-11"
      />
    );
  }

  return (
    <ChoiceField
      id={id}
      value={value}
      disabled={disabled || valueOptions.length === 0}
      onChange={onChange}
      aria-invalid={invalid}
      aria-errormessage={errorMessageId}
      className="h-11"
      options={[
        ...(!valueOptions.includes(value)
          ? [{ value, label: t('memory.correction.values.unavailable'), disabled: true }]
          : []),
        ...valueOptions.map((option) => ({
          value: option,
          label: t(`memory.correction.values.${option}`, {
            defaultValue: t('memory.correction.values.unavailable'),
          }),
        })),
      ]}
    />
  );
}
