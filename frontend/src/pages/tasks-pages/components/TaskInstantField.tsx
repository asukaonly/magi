import { format } from 'date-fns';
import { useTranslation } from 'react-i18next';
import { DateTimeField } from '@/components/ui/date-time-field';
import { ChoiceField } from '@/components/ui/select';
import { editTaskInstant, type TaskInstant } from '../utils/taskInstant';

interface Props {
  label: string;
  original: TaskInstant;
  value: TaskInstant;
  onChange: (value: TaskInstant) => void;
  required?: boolean;
  disabled?: boolean;
}

export function TaskInstantField({label, original, value, onChange, required, disabled}: Props) {
  const { t } = useTranslation('app');
  return <>
    <DateTimeField mode="datetime-local" label={label} value={value.local} required={required} disabled={disabled}
      onChange={local => onChange(editTaskInstant(original, local))} />
    {value.choices && <div className="mt-2 space-y-1">
      <p className="text-xs text-muted-foreground">{t('personalTasks.repeatedTime')}</p>
      <ChoiceField ariaLabel={t('personalTasks.repeatedTime')} disabled={disabled}
        value={String(value.seconds ?? '')}
        options={value.choices.map(seconds => ({value: String(seconds), label: format(seconds * 1000, "'UTC'xxx")}))}
        onChange={seconds => onChange({...value, seconds: Number(seconds)})} />
    </div>}
  </>;
}
