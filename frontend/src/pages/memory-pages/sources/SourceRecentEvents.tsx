import { useTranslation } from 'react-i18next';
import { Trash2 } from 'lucide-react';
import type { L1Event } from '@/api/modules/memory';
import { SourceRecords, type SourceRecord } from '@/components/sources/records/SourceRecords';
import type { SourceFilters } from '@/components/sources/records/SourceRecordFilters';
import { formatOverviewTimestamp } from '../overview/overviewModel';

export type { SourceDetailTimeRange } from '@/components/sources/records/SourceRecordFilters';

interface SourceEventPresentation {
  title: string;
  domain: string | null;
  visitCount: number | null;
}

const recordValue = (value: unknown): Record<string, unknown> | null => (
  value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
);

const stringValue = (value: unknown): string | null => {
  const normalized = typeof value === 'string' ? value.trim() : '';
  return normalized || null;
};

export const sourceEventPresentation = (event: L1Event): SourceEventPresentation => {
  const metadata = recordValue(event.metadata_json);
  const facets = Array.isArray(metadata?.source_facets)
    ? metadata.source_facets.map(recordValue).filter((facet): facet is Record<string, unknown> => Boolean(facet))
    : [];
  const facetText = (suffix: string) => stringValue(
    facets.find((facet) => stringValue(facet.name)?.endsWith(suffix))?.text
  );
  const facetNumber = (suffix: string) => {
    const value = facets.find((facet) => stringValue(facet.name)?.endsWith(suffix))?.numeric;
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  };
  const activitySnapshot = recordValue(metadata?.activity_snapshot);
  const provenance = recordValue(activitySnapshot?.provenance);
  const snapshotTitle = stringValue(activitySnapshot?.title);
  const snapshotContentTitle = snapshotTitle?.includes(' · ')
    ? snapshotTitle.split(' · ').slice(1).join(' · ').trim()
    : null;
  const visitCountValue = provenance?.merged_visit_count ?? provenance?.visit_count;
  const visitCount = facetNumber('.visit_count')
    ?? (typeof visitCountValue === 'number' && Number.isFinite(visitCountValue) ? visitCountValue : null)
    ?? (typeof visitCountValue === 'string' && visitCountValue.trim() && Number.isFinite(Number(visitCountValue))
      ? Number(visitCountValue)
      : null);

  return {
    title: facetText('.title') || snapshotContentTitle || event.content,
    domain: facetText('.domain') || stringValue(provenance?.domain),
    visitCount,
  };
};

export function SourceRecentEvents({
  events, total, loading, loadingMore, hasMore, onLoadMore, onRequestForgetEvent, ...filters
}: SourceFilters & {
  events: L1Event[];
  total: number;
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  onLoadMore: () => void;
  onRequestForgetEvent?: (event: L1Event) => void;
}) {
  const { t, i18n } = useTranslation('app');
  const rows = events.map((event): SourceRecord => {
    const presentation = sourceEventPresentation(event);
    const stamp = formatOverviewTimestamp(event.timestamp, i18n.language) || t('memory.sourcesPage.unknownTime');
    return {
      id: event.event_id, stamp, day: '', time: '', kind: 'text',
      title: presentation.title,
      details: [
        presentation.domain,
        presentation.visitCount ? t('memory.sourcesPage.detail.visitCount', { count: presentation.visitCount }) : null,
      ],
      actions: onRequestForgetEvent && (
        <button
          type="button"
          onClick={() => onRequestForgetEvent(event)}
          aria-label={t('memory.sourcesPage.detail.forgetEventAria', { title: presentation.title })}
          className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md px-2 text-xs text-[hsl(var(--memory-muted))] opacity-0 transition-opacity hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 group-hover:opacity-100 pointer-coarse:opacity-100"
        >
          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{t('memory.sourcesPage.detail.forgetEvent')}</span>
        </button>
      ),
    };
  });
  return <SourceRecords {...{ rows, total, loading, loadingMore, hasMore, onLoadMore, filters }} />;
}
