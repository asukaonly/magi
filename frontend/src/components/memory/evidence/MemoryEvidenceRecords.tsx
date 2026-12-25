import { useCallback, useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { memoryApi, type L1Event } from '@/api/modules/memory';
import { memoryArchivesApi, type ArchiveRecord } from '@/api/modules/memoryArchives';
import { manualEntriesApi, type ManualEntry } from '@/api/modules/manualEntries';
import { Button } from '@/components/ui/button';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';
import { traceSpeaker, traceTime } from '@/domain/memory/tracePresentation';
import { memoryEvidenceIds } from '@/domain/memory/evidence';

const PAGE_SIZE = 5;
type EvidenceRow = { id: string; state: 'ready'; record: L1Event }
  | { id: string; state: 'archived'; record: ArchiveRecord }
  | { id: string; state: 'missing' | 'failed' };

interface EvidenceRecordsProps {
  eventIds: string[];
  /** Already read through the current dialog's governed detail request. */
  original?: L1Event;
  onChanged?: () => void;
}

export function MemoryEvidenceRecords({ eventIds, original, onChanged }: EvidenceRecordsProps) {
  const { t, i18n } = useTranslation('app');
  const scope = JSON.stringify(memoryEvidenceIds(eventIds));
  const [page, setPage] = useState(0);
  const [rows, setRows] = useState<EvidenceRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [archivePartial, setArchivePartial] = useState(false);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [forgettingId, setForgettingId] = useState<string | null>(null);
  const [forgetFailed, setForgetFailed] = useState(false);
  const [preparingId, setPreparingId] = useState<string | null>(null);
  const [ownerEntry, setOwnerEntry] = useState<ManualEntry | null>(null);
  const [ownerUnavailableId, setOwnerUnavailableId] = useState<string | null>(null);
  const [prepareFailedId, setPrepareFailedId] = useState<string | null>(null);
  const ownRequest = useRequestOwner(`${scope}:${page}`);
  const ids = memoryEvidenceIds(JSON.parse(scope));
  const load = useCallback(async () => {
    const current = ownRequest('evidence');
    const keys = memoryEvidenceIds(JSON.parse(scope)).slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
    setArchivePartial(false);
    if (original && keys.length === 1 && keys[0] === original.event_id) {
      setRows([{ id: original.event_id, state: 'ready', record: original }]);
      setLoading(false);
      return;
    }
    setLoading(true);
    setRows([]);
    const results = await Promise.allSettled(keys.map((eventId) => memoryApi.getL1Events({ event_id: eventId, limit: 1 })));
    if (!current()) return;
    let nextRows = results.map((result, index): EvidenceRow => {
      const id = keys[index];
      if (result.status === 'rejected') return { id, state: 'failed' };
      const record = result.value.items.find((item) => item.event_id === id);
      return record ? { id, state: 'ready', record } : { id, state: 'missing' };
    });
    const missingIds = nextRows.filter((row) => row.state === 'missing').map((row) => row.id);
    if (missingIds.length > 0) {
      try {
        const archived = await memoryArchivesApi.getEvents(missingIds);
        if (!current()) return;
        setArchivePartial(archived.partial);
        nextRows = nextRows.map((row): EvidenceRow => {
          if (row.state !== 'missing') return row;
          const record = archived.items.find((item) => item.layer === 'l1' && item.record_id === row.id);
          return record ? { id: row.id, state: 'archived', record }
            : { id: row.id, state: archived.partial ? 'failed' : 'missing' };
        });
      } catch {
        if (!current()) return;
        nextRows = nextRows.map((row) => row.state === 'missing' ? { id: row.id, state: 'failed' } : row);
      }
    }
    if (!current()) return;
    setRows(nextRows);
    setLoading(false);
  }, [ownRequest, scope, page, original]);
  useEffect(() => {
    void load();
    return () => { ownRequest('evidence'); };
  }, [load, ownRequest]);
  useEffect(() => { setPage(0); setConfirmId(null); setForgetFailed(false); setForgettingId(null); setPreparingId(null); setOwnerEntry(null); setOwnerUnavailableId(null); setPrepareFailedId(null); }, [scope]);

  const prepareForget = async (record: L1Event) => {
    if (preparingId || forgettingId) return;
    setForgetFailed(false);
    setPrepareFailedId(null);
    setOwnerEntry(null);
    if (record.source !== 'manual_entry') { setConfirmId(record.event_id); return; }
    if (!record.source_item_id) { setOwnerUnavailableId(record.event_id); return; }
    const current = ownRequest('owner');
    setPreparingId(record.event_id);
    try {
      const entry = await manualEntriesApi.get(record.source_item_id);
      if (!current()) return;
      if (entry.l1_event_id !== record.event_id || entry.deleted_at !== null) {
        setOwnerUnavailableId(record.event_id);
        return;
      }
      setOwnerEntry(entry);
      setConfirmId(record.event_id);
    } catch { if (current()) setPrepareFailedId(record.event_id); }
    finally { if (current()) setPreparingId(null); }
  };

  const forget = async (record: L1Event) => {
    if (forgettingId) return;
    const id = record.event_id;
    const current = ownRequest('forget');
    setForgettingId(id);
    setForgetFailed(false);
    try {
      if (record.source === 'manual_entry') {
        if (!ownerEntry || ownerEntry.entry_id !== record.source_item_id || ownerEntry.l1_event_id !== id) {
          setOwnerUnavailableId(id);
          setConfirmId(null);
          return;
        }
        await manualEntriesApi.remove(ownerEntry.entry_id);
      } else {
        await memoryApi.deleteL1Event(id);
      }
      if (!current()) return;
      setConfirmId(null);
      setRows((previous) => previous.map((row) => row.id === id ? { id, state: 'missing' } : row));
      onChanged?.();
    } catch {
      if (current()) setForgetFailed(true);
    } finally {
      if (current()) setForgettingId(null);
    }
  };

  return <div className="space-y-3 text-sm">
    {loading ? (
      <p role="status" className="flex items-center gap-2 py-2 text-xs text-[hsl(var(--memory-muted))]">
        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        <span>{t('memory.identity.loading')}</span>
      </p>
    ) : null}
    {!loading && ids.length === 0 ? (
      <p className="rounded-xl border border-dashed border-[hsl(var(--memory-border)/0.7)] px-4 py-3 text-xs text-[hsl(var(--memory-muted))]">
        {t('memory.evidence.noReferences')}
      </p>
    ) : null}
    {rows.map((row, index) => (
      <section key={row.id} className="space-y-2.5 rounded-xl border border-[hsl(var(--memory-border)/0.6)] bg-[hsl(var(--memory-panel))] p-4">
        {row.state === 'ready' ? <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5 text-xs text-[hsl(var(--memory-muted))]">
              {ids.length > 1 ? (
                <span className="rounded bg-[hsl(var(--memory-panel-subtle)/0.8)] px-1.5 py-0.5 text-[11px] font-medium text-[hsl(var(--memory-body))]">
                  {t('memory.evidence.sourceNumber', { number: page * PAGE_SIZE + index + 1 })}
                </span>
              ) : null}
              <span className="font-medium text-[hsl(var(--memory-body))]">
                {getMemorySourceLabel(t, row.record.source || row.record.event_type)}
              </span>
              <span aria-hidden="true">·</span>
              {traceSpeaker(row.record, t)}
              <span className="tabular-nums">{traceTime(row.record, i18n.language, t)}</span>
            </div>
            {confirmId !== row.id && !(row.record.source === 'manual_entry' && (!row.record.source_item_id || ownerUnavailableId === row.id)) ? (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-7 rounded-md px-2 text-xs text-[hsl(var(--memory-muted))] hover:bg-destructive/10 hover:text-destructive"
                disabled={Boolean(preparingId || forgettingId)}
                onClick={() => { void prepareForget(row.record); }}
              >
                {t(row.record.source === 'chat' ? 'memory.governance.destructiveConfirm.confirmChatEvent' : 'memory.evidence.forgetSource')}
              </Button>
            ) : null}
          </div>
          <blockquote className="whitespace-pre-wrap wrap-break-word border-l-2 border-[hsl(var(--memory-accent)/0.45)] pl-3 text-sm leading-6 text-[hsl(var(--memory-title))]">
            {row.record.content}
          </blockquote>
          {confirmId === row.id ? (
            <div className="space-y-2.5 rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-xs leading-5">
              <p className="text-[hsl(var(--memory-title))]">
                {t(row.record.source === 'manual_entry' ? 'memory.governance.destructiveConfirm.manualEntryDescription' : row.record.source === 'chat' ? 'memory.governance.destructiveConfirm.chatEventDescription' : 'memory.evidence.forgetConfirm')}
              </p>
              {ownerEntry ? (
                <blockquote className="whitespace-pre-wrap wrap-break-word border-l-2 border-destructive/40 pl-3 text-sm text-[hsl(var(--memory-body))]">
                  {ownerEntry.body}
                </blockquote>
              ) : null}
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="destructive" className="h-8 rounded-lg px-3 text-xs" disabled={Boolean(forgettingId)} onClick={() => { void forget(row.record); }}>
                  {t(row.record.source === 'manual_entry' ? 'memory.governance.destructiveConfirm.confirmManualEntry' : row.record.source === 'chat' ? 'memory.governance.destructiveConfirm.confirmChatEvent' : 'memory.evidence.confirmForget')}
                </Button>
                <Button size="sm" variant="ghost" className="h-8 rounded-lg px-3 text-xs" disabled={Boolean(forgettingId)} onClick={() => setConfirmId(null)}>
                  {t('common.cancel')}
                </Button>
              </div>
              {forgetFailed ? <p role="alert" className="text-destructive">{t('memory.evidence.forgetFailed')}</p> : null}
            </div>
          ) : row.record.source === 'manual_entry' && (!row.record.source_item_id || ownerUnavailableId === row.id) ? (
            <p className="text-xs text-[hsl(var(--memory-muted))]">{t('memory.evidence.ownerUnavailable')}</p>
          ) : null}
          {prepareFailedId === row.id ? <p role="alert" className="text-xs text-destructive">{t('memory.evidence.loadFailed')}</p> : null}
        </> : row.state === 'archived' ? <>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[hsl(var(--memory-muted))]">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium text-[hsl(var(--memory-body))]">
                {getMemorySourceLabel(t, row.record.source || row.record.event_type)}
              </span>
              <span aria-hidden="true">·</span>
              <span className="tabular-nums">{new Date(row.record.occurred_at * 1000).toLocaleString(i18n.language)}</span>
            </div>
            <span className="rounded bg-[hsl(var(--memory-panel-subtle)/0.85)] px-1.5 py-0.5 text-[11px] font-medium text-[hsl(var(--memory-muted))]">
              {t('memory.recall.history.original')}
            </span>
          </div>
          <blockquote className="whitespace-pre-wrap wrap-break-word border-l-2 border-[hsl(var(--memory-divider))] pl-3 text-sm leading-6 text-[hsl(var(--memory-title))]">
            {row.record.content}
          </blockquote>
          <p className="text-[11px] text-[hsl(var(--memory-muted))]">{t('memory.recall.history.archivedAt', { time: new Date(row.record.archived_at * 1000).toLocaleString(i18n.language) })}</p>
        </> : <>
          <h3 className="text-xs font-medium text-[hsl(var(--memory-muted))]">{t('memory.evidence.sourceNumber', { number: page * PAGE_SIZE + index + 1 })}</h3>
          <p role={row.state === 'failed' ? 'alert' : undefined} className="text-xs text-[hsl(var(--memory-muted))]">{t(row.state === 'failed' ? 'memory.evidence.loadFailed' : 'memory.evidence.unavailable')}</p>
        </>}
      </section>
    ))}
    {archivePartial ? <p role="alert" className="text-xs text-destructive">{t('memory.recall.history.partial')}</p> : null}
    {archivePartial || rows.some((row) => row.state === 'failed') ? <Button variant="outline" size="sm" className="h-8 rounded-lg px-3 text-xs" onClick={() => { void load(); }}>{t('common.retry')}</Button> : null}
    {ids.length > PAGE_SIZE ? <div className="flex items-center justify-between gap-2 pt-1">
      <Button variant="outline" size="sm" className="h-8 rounded-lg px-3 text-xs" disabled={page === 0 || loading || Boolean(forgettingId || preparingId)} onClick={() => setPage((value) => value - 1)}>{t('memory.evidence.previous')}</Button>
      <span className="text-xs tabular-nums text-[hsl(var(--memory-muted))]">{t('memory.evidence.page', { page: page + 1, pages: Math.ceil(ids.length / PAGE_SIZE), count: ids.length })}</span>
      <Button variant="outline" size="sm" className="h-8 rounded-lg px-3 text-xs" disabled={(page + 1) * PAGE_SIZE >= ids.length || loading || Boolean(forgettingId || preparingId)} onClick={() => setPage((value) => value + 1)}>{t('memory.evidence.next')}</Button>
    </div> : null}
  </div>;
}
