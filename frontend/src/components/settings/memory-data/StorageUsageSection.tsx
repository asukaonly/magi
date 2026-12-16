import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { clearHistoryCache, getStorageReport, type HistoryCache, type StorageReport } from '@/api/modules/memory/storage';
import { useRequestOwner } from '@/hooks/useRequestOwner';

const categories = ['active', 'archives', 'resources', 'models', 'backups'] as const;
const indexes = ['vectors', 'full_text', 'other_indexes', 'reusable'] as const;

function formatSize(bytes: number) {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let size = bytes;
  let index = 0;
  while (size >= 1024 && index + 1 < units.length) {
    size /= 1024;
    index += 1;
  }
  return `${Number(size.toFixed(1))} ${units[index]}`;
}

function SemanticSize({ counts }: { counts: StorageReport['disk']['semantic'] }) {
  const { t, i18n } = useTranslation('app');
  const unknown = t('settings.memory.storageUsage.unknown');
  const number = (value?: number | null) => value?.toLocaleString(i18n.language) ?? unknown;
  return (
    <div className="space-y-1 text-xs leading-5 tabular-nums">
      <h4 className="text-sm font-medium">{t('settings.memory.storageUsage.semantic')}</h4>
      {counts ? <>
        <p>{t('settings.memory.storageUsage.activeCounts', {
          records: number(counts.active_events), split: number(counts.active_chunk_events), chunks: number(counts.active_chunks),
        })}</p>
        <p>{t('settings.memory.storageUsage.archivedCounts', {
          records: number(counts.archived_events), indexed: number(counts.archived_vector_events), chunks: number(counts.archived_chunks),
        })}</p>
        <p className="text-muted-foreground">{t('settings.memory.storageUsage.countsHint')}</p>
        <details>
          <summary className="cursor-pointer py-1 font-medium">
            {t('settings.memory.storageUsage.estimate', {
              size: counts.estimated_vector_bytes === null ? unknown : formatSize(counts.estimated_vector_bytes),
            })}
          </summary>
          <p className="text-muted-foreground">{t('settings.memory.storageUsage.estimateHint', {
            floor: number(counts.active_chunk_floor), chunks: number(counts.archived_chunks), dimension: number(counts.dimension),
          })}</p>
        </details>
      </> : <p className="text-muted-foreground">{unknown}</p>}
    </div>
  );
}

export function StorageUsageSection() {
  const { t } = useTranslation('app');
  const begin = useRequestOwner();
  const request = useRef<AbortController>();
  const [report, setReport] = useState<StorageReport>();
  const [cache, setCache] = useState<HistoryCache>();
  const [pending, setPending] = useState<'report' | 'inspect' | 'clear'>();
  const [notice, setNotice] = useState<'readFailed' | 'clearFailed' | 'cleared'>();
  useEffect(() => () => request.current?.abort(), []);

  const measure = async (inspect: boolean) => {
    if (pending) return;
    const current = begin('storage');
    const controller = new AbortController();
    request.current = controller;
    setNotice(undefined);
    setPending(inspect ? 'inspect' : 'report');
    try {
      const next = await getStorageReport(inspect, controller.signal);
      if (current()) {
        setReport(next);
        setCache(next.cache);
      }
    } catch {
      if (current()) {
        setReport(undefined);
        setCache(undefined);
        setNotice('readFailed');
      }
    } finally {
      if (current()) setPending(undefined);
    }
  };

  const clear = async () => {
    if (pending) return;
    const current = begin('storage');
    setPending('clear');
    setNotice(undefined);
    try {
      const cleared = await clearHistoryCache();
      if (current()) {
        setCache(cleared);
        setNotice('cleared');
      }
    } catch {
      if (current()) {
        setCache(undefined);
        setNotice('clearFailed');
      }
    } finally {
      if (current()) setPending(undefined);
    }
  };

  const bytes = (value?: number | null) => value == null ? t('settings.memory.storageUsage.unknown') : formatSize(value);
  return (
    <section className="space-y-3 py-3" aria-label={t('settings.memory.storageUsage.title')}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-medium">{t('settings.memory.storageUsage.title')}</h3>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" size="sm" disabled={!!pending} onClick={() => void measure(false)}>
            {t('settings.memory.storageUsage.measure')}
          </Button>
          {report && (
            <Button type="button" variant="outline" size="sm" disabled={!!pending} onClick={() => void measure(true)}>
              {t('settings.memory.storageUsage.inspect')}
            </Button>
          )}
        </div>
      </div>
      {pending && <p role="status" className="text-xs">{t(`settings.memory.storageUsage.${pending}Pending`)}</p>}
      {report && <>
        <dl className="grid grid-cols-2 gap-3 rounded-lg bg-muted/40 p-3 sm:grid-cols-3">
          {categories.map(key => (
            <div key={key}>
              <dt className="text-xs text-muted-foreground">{t(`settings.memory.storageUsage.${key}`)}</dt>
              <dd className="mt-1 text-sm font-medium tabular-nums">{bytes(report.disk[key])}</dd>
            </div>
          ))}
        </dl>
        <p className="text-xs leading-5 text-muted-foreground">{t('settings.memory.storageUsage.scope')}</p>
        {report.inspected && <>
          <table className="w-full text-xs tabular-nums">
            <thead><tr>
              <th scope="col" className="py-2 text-start font-medium">{t('settings.memory.storageUsage.included')}</th>
              <th scope="col" className="text-end font-medium">{t('settings.memory.storageUsage.active')}</th>
              <th scope="col" className="text-end font-medium">{t('settings.memory.storageUsage.archives')}</th>
            </tr></thead>
            <tbody>{indexes.map(key => (
              <tr key={key} className="border-t border-border/50">
                <th scope="row" className="py-2 text-start font-normal">{t(`settings.memory.storageUsage.${key}`)}</th>
                <td className="text-end">{bytes(report.disk.active_pages?.[key])}</td>
                <td className="text-end">{bytes(report.disk.archive_pages?.[key])}</td>
              </tr>
            ))}</tbody>
          </table>
          <p className="text-xs leading-5 text-muted-foreground">{t('settings.memory.storageUsage.pagesHint')}</p>
          <SemanticSize counts={report.disk.semantic} />
        </>}
      </>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm">
          {t('settings.memory.storageUsage.cache')}
          {cache && <span className="ms-2 tabular-nums">{bytes(cache.used_bytes)} / {bytes(cache.budget_bytes)}</span>}
        </p>
        <Button type="button" size="sm" variant="outline" disabled={!!pending} onClick={() => void clear()}>
          {t('settings.memory.storageUsage.clear')}
        </Button>
      </div>
      <p className="text-xs leading-5 text-muted-foreground">{t('settings.memory.storageUsage.cacheHint')}</p>
      {notice && <p className="text-xs" role={notice === 'cleared' ? 'status' : 'alert'}>
        {t(`settings.memory.storageUsage.${notice}`)}
      </p>}
    </section>
  );
}
