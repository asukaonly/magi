import { useTranslation } from 'react-i18next';
import { DateTimeField } from '@/components/ui/date-time-field';

interface Props {
  from: string;
  until: string;
  onFromChange: (value: string) => void;
  onUntilChange: (value: string) => void;
  disabled?: boolean;
}

/** Both ends are optional, inclusive local days. */
export function HistoryDateRange({ from, until, onFromChange, onUntilChange, disabled }: Props) {
  const { t } = useTranslation('app');
  return <>
    <div className="flex w-36 max-w-full flex-col gap-1 text-xs text-muted-foreground">
      <span>{t('timeline.find.from')}</span>
      <DateTimeField label={t('timeline.find.from')} value={from} max={until} disabled={disabled} onChange={onFromChange} />
    </div>
    <div className="flex w-36 max-w-full flex-col gap-1 text-xs text-muted-foreground">
      <span>{t('timeline.find.until')}</span>
      <DateTimeField label={t('timeline.find.until')} value={until} min={from} disabled={disabled} onChange={onUntilChange} />
    </div>
  </>;
}
