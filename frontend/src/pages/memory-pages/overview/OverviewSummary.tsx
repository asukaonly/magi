import { useTranslation } from 'react-i18next';
import type { MemoryDashboard } from '@/api/modules/memory';
import { formatBytes, formatInteger, type OverviewTranslateFn } from './overviewModel';

interface SummaryMetric {
  key: string;
  label: string;
  value: string;
  detail?: string;
}

function formatTodayDelta(delta: number | null | undefined, t: OverviewTranslateFn): string | undefined {
  return delta != null && delta > 0 ? t('memory.overview.metricDelta.today', { value: formatInteger(delta) }) : undefined;
}

export function OverviewSummary({
  dashboard,
  sourceCount,
}: {
  dashboard: MemoryDashboard;
  sourceCount: number | null;
}) {
  const { t } = useTranslation('app');
  const todayDeltas = dashboard.deltas?.today;
  const metrics: SummaryMetric[] = [
    {
      key: 'records',
      label: t('memory.overview.metrics.sourceRecords'),
      value: formatInteger(dashboard.statistics.l1.event_count),
      detail: formatTodayDelta(todayDeltas?.l1_events, t),
    },
    {
      key: 'understanding',
      label: t('memory.overview.metrics.profileCandidates'),
      value: formatInteger(dashboard.statistics.l2.assertion_count ?? 0),
      detail: formatTodayDelta(todayDeltas?.l2_assertions, t),
    },
    {
      key: 'summaries',
      label: t('memory.overview.metrics.summaries'),
      value: formatInteger(dashboard.statistics.l3.summary_count ?? 0),
      detail: formatTodayDelta(todayDeltas?.l3_summaries, t),
    },
    {
      key: 'sources',
      label: t('memory.overview.metrics.sources'),
      value: sourceCount === null ? t('memory.sourcesPage.unknown') : formatInteger(sourceCount),
    },
    {
      key: 'storage',
      label: t('memory.overview.metrics.storage'),
      value: formatBytes(dashboard.statistics.disk_usage_bytes),
    },
  ];

  return (
    <section
      data-testid="memory-overview-summary"
      aria-label={t('memory.overview.summaryLabel')}
      className="min-w-0"
    >
      <dl className="flex flex-wrap items-baseline gap-x-5 gap-y-2 text-xs text-muted-foreground">
        {metrics.map((metric) => (
          <div key={metric.key} className="inline-flex items-baseline gap-1.5">
            <dt>{metric.label}</dt>
            <dd className="font-medium tabular-nums text-foreground">{metric.value}</dd>
            {metric.detail && <dd className="text-[11px] tabular-nums">{metric.detail}</dd>}
          </div>
        ))}
      </dl>
    </section>
  );
}
