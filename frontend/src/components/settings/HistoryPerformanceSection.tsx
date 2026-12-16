import { useTranslation } from 'react-i18next';

import type { MemoryConfig } from '@/api/modules/config';
import { Input } from '@/components/ui/input';
import { LabeledSelectField } from './form-fields';

type Performance = MemoryConfig['history_performance'];

export function HistoryPerformanceSection({
  value,
  onChange,
}: {
  value: Performance;
  onChange: (next: Performance) => void;
}) {
  const { t: translate } = useTranslation('app');
  const t = (key: string) => translate(`settings.memory.historyPerformance.${key}`);
  const customized = value.cache_mib !== null || value.prewarm !== null;
  return (
    <section className="space-y-3 py-4">
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_12rem] sm:items-center">
        <div className="space-y-1">
          <h3 className="text-sm font-medium">{t('title')}</h3>
          <p className="text-xs leading-6 text-muted-foreground">{t('description')}</p>
        </div>
        <LabeledSelectField
          label=""
          ariaLabel={t('title')}
          value={value.mode}
          options={(['economy', 'auto', 'speed'] as const).map((mode) => ({ value: mode, label: t(mode) }))}
          triggerClassName="h-10 rounded-full text-sm"
          onChange={(mode) => {
            if (mode === 'economy' || mode === 'auto' || mode === 'speed') onChange({ ...value, mode });
          }}
        />
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer text-muted-foreground">
          {t(customized ? 'customized' : 'customize')}
        </summary>
        <div className="mt-3 grid gap-4 sm:grid-cols-2">
          <label className="flex flex-col gap-2.5">
            <span className="text-sm font-semibold leading-6">{t('budget')}</span>
            <Input
              type="number" min={0} max={1024} step={1}
              className="h-11" placeholder={t('inherit')}
              value={value.cache_mib ?? ''}
              onChange={(event) => {
                const amount = event.currentTarget.valueAsNumber;
                const cache_mib = Number.isFinite(amount) ? Math.max(0, Math.min(1024, Math.trunc(amount))) : null;
                onChange({ ...value, cache_mib });
              }}
            />
          </label>
          <LabeledSelectField
            label={t('prewarm')}
            ariaLabel={t('prewarm')}
            disabled={value.cache_mib === 0}
            value={value.cache_mib === 0 ? 'off' : value.prewarm === null ? 'inherit' : value.prewarm ? 'on' : 'off'}
            options={['inherit', 'on', 'off'].map((key) => ({ value: key, label: t(key) }))}
            onChange={(key) => onChange({ ...value, prewarm: key === 'inherit' ? null : key === 'on' })}
          />
        </div>
        <p className="mt-2 text-xs leading-6 text-muted-foreground">{t('customHelp')}</p>
        {customized && (
          <button
            type="button" className="mt-2 text-xs font-medium text-primary hover:underline"
            onClick={() => onChange({ ...value, cache_mib: null, prewarm: null })}
          >
            {t('reset')}
          </button>
        )}
      </details>
    </section>
  );
}
