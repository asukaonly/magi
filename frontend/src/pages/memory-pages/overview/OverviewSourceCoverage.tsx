import type { ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';
import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { SourceIcon } from '../sources/SourcePresentation';
import { MEMORY_SECTION_SURFACE_CLASS } from '../MemoryPageFrame';
import {
  formatInteger,
  formatOverviewTimestamp,
  sourceStatusDotClassName,
  sourceStatusLabel,
  type OverviewTranslateFn,
  type SourceCoverageRow,
} from './overviewModel';

const sourceActionClass = 'h-7 gap-1 rounded-md px-2.5 text-xs text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))]';

function sourceTimeLabel(row: SourceCoverageRow, locale: string, t: OverviewTranslateFn): string {
  if (row.builtinRealtime) {
    const time = formatOverviewTimestamp(row.lastEventAt, locale);
    return time ? t('memory.overview.sourceLastActive', { time }) : t('memory.overview.sourceStatus.noEvents');
  }
  return row.runtimeKnown
    ? formatOverviewTimestamp(row.lastSyncAt, locale) || t('memory.sourcesPage.neverSynced')
    : t('memory.sourcesPage.unknownTime');
}

export function OverviewSourceCoverage({
  rows,
  processingBacklog,
  complete,
  onOpenRecords,
  processingBanner,
}: {
  rows: SourceCoverageRow[];
  processingBacklog: number | null;
  complete: boolean;
  onOpenRecords?: () => void;
  processingBanner?: ReactNode;
}) {
  const { t, i18n } = useTranslation('app');

  return (
    <section className={`${MEMORY_SECTION_SURFACE_CLASS} dark:bg-card/50`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h2 className="text-lg font-semibold tracking-[-0.015em] text-[hsl(var(--memory-title))]">
            {t('memory.overview.sections.sources')}
          </h2>
          <div className="flex flex-wrap items-center gap-2 text-xs text-[hsl(var(--memory-muted))]">
            {complete && <span>{t('memory.overview.sourceCount', { count: rows.length })}</span>}
            {processingBacklog !== null && processingBacklog > 0 && (
              <>
                {complete && <span aria-hidden="true">·</span>}
                <span>{t('memory.overview.processingBacklog', { count: processingBacklog })}</span>
              </>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1">
          {onOpenRecords && (
            <Button type="button" variant="ghost" size="sm" className={sourceActionClass} onClick={onOpenRecords}>
              {t('memory.processing.records.title')}
            </Button>
          )}
          <Button asChild variant="ghost" size="sm" className={sourceActionClass}>
            <Link to="/memory/sources">
              {t('memory.overview.actions.manageSources')}<ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </Button>
        </div>
      </div>
      {processingBanner && <div className="mt-4 empty:hidden">{processingBanner}</div>}
      {rows.length > 0 ? (
        <div className="mt-3 space-y-1">
          {rows.map((row) => (
            <Link key={row.key} to={`/memory/sources/${encodeURIComponent(row.key)}`} data-testid={`overview-source-${row.key}`}
              className="group -mx-2 flex items-center justify-between gap-4 rounded-xl px-2.5 py-3 transition-colors hover:bg-[hsl(var(--memory-panel-subtle)/0.58)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.24)] dark:focus-visible:ring-ring">
              <div className="flex min-w-0 items-center gap-3">
                <SourceIcon row={row} className="h-9 w-9" iconClassName="h-4 w-4" />
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium text-[hsl(var(--memory-title))]">{row.label}</div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[hsl(var(--memory-muted))]">
                    <span className="inline-flex items-center gap-1.5">
                      <span className={`h-2 w-2 rounded-full ${sourceStatusDotClassName(row.status)}`} aria-hidden="true" />
                      {sourceStatusLabel(row.status, t)}
                    </span>
                    <span aria-hidden="true">·</span>
                    <span>{sourceTimeLabel(row, i18n.language, t)}</span>
                    {row.lastResultCount != null && row.lastResultCount > 0 && (
                      <>
                        <span aria-hidden="true">·</span>
                        <span>{t('memory.overview.sourceLastResult', { count: row.lastResultCount })}</span>
                      </>
                    )}
                  </div>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-3">
                <div className="text-right">
                  <div className="text-sm font-semibold tabular-nums text-[hsl(var(--memory-title))] dark:text-[hsl(var(--memory-body))]">
                    {row.eventCount === null ? t('memory.sourcesPage.unknown') : formatInteger(row.eventCount)}
                  </div>
                  <div className="text-[11px] text-[hsl(var(--memory-muted))]">{t('memory.overview.sourceColumns.events')}</div>
                </div>
                <ChevronRight className="h-4 w-4 text-[hsl(var(--memory-muted))] transition-transform duration-150 group-hover:translate-x-0.5 group-hover:text-[hsl(var(--memory-title))]" aria-hidden="true" />
              </div>
            </Link>
          ))}
        </div>
      ) : complete ? (
        <div className="mt-5 flex flex-col gap-4 rounded-xl bg-[hsl(var(--memory-panel-subtle)/0.46)] px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="text-sm font-semibold text-[hsl(var(--memory-title))]">
              {t('memory.overview.empty.sources')}
            </div>
            <p className="mt-1 text-sm leading-6 text-[hsl(var(--memory-body))]">
              {t('memory.overview.empty.sourcesBody')}
            </p>
          </div>
          <Button asChild size="sm" variant="ghost" className="w-fit shrink-0 rounded-lg px-4">
            <Link to="/memory/sources">{t('memory.overview.actions.connectSource')}</Link>
          </Button>
        </div>
      ) : null}
    </section>
  );
}
