import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { historyApi, type Discovery, type DiscoveryQuery, type DiscoveryReasons, type HistoryEvent } from '@/api/modules/timelineHistory';

type DiscoveryState = {
  request: DiscoveryQuery;
  page: Discovery | 'loading' | 'failed';
};

function accessChanged(error: unknown, request: DiscoveryQuery) {
  if (!error || typeof error !== 'object' || !('status' in error)) return false;
  return error.status === 401 || error.status === 403 || error.status === 409 ||
    ('anchor_event_id' in request && (error.status === 404 || error.status === 410));
}

/** Keep slow ranking independent of paging and the exact history read. */
export function useHistoryDiscovery() {
  const [state, setState] = useState<DiscoveryState>();
  const ongoing = useRef<AbortController>();
  useEffect(() => () => ongoing.current?.abort(), []);
  const reset = useCallback(() => {
    ongoing.current?.abort();
    setState(undefined);
  }, []);
  const run = useCallback(async (request: DiscoveryQuery, invalidate: () => void) => {
    ongoing.current?.abort();
    const controller = new AbortController();
    ongoing.current = controller;
    setState({request, page: 'loading'});
    try {
      const page = await historyApi.discover(request, controller.signal);
      if (!controller.signal.aborted) setState({request, page});
    } catch (error) {
      if (controller.signal.aborted) return;
      if (accessChanged(error, request)) invalidate();
      else setState({request, page: 'failed'});
    }
  }, []);
  return {state, run, reset};
}

export function DiscoveryRecords({state, skip, retry, renderRecord}: {
  state: DiscoveryState;
  skip?: Set<string>;
  retry: () => void;
  renderRecord: (event: HistoryEvent, reasons: DiscoveryReasons) => ReactNode;
}) {
  const {t} = useTranslation('app');
  const {page} = state;
  if (page === 'loading') return <p className="p-3 text-sm text-muted-foreground" role="status">{t('timeline.find.discovering')}</p>;
  if (page === 'failed') return <p className="p-3 text-sm" role="alert">
    {t('timeline.find.discoveryFailed')}
    <button type="button" className="ms-2 text-primary hover:underline" onClick={retry}>{t('timeline.review.retry')}</button>
  </p>;
  const candidates = page.candidates.filter(item => !skip?.has(item.event.event_id));
  return <section aria-label={t('timeline.find.related')}>
    <div role="status" className="space-y-1 px-3 py-2 text-xs leading-5 text-muted-foreground">
      <p>{t(candidates.length ? 'timeline.find.suggested' : 'timeline.find.noRelated')}</p>
      {page.coverage === 'partial' && <p>{t('timeline.find.partial')}</p>}
      {page.vectors !== 'available' && <p>{t(page.vectors === 'partial' ? 'timeline.find.someVectors' : 'timeline.find.noVectors')}</p>}
    </div>
    {candidates.map(({event, reasons}) => renderRecord(event, reasons))}
  </section>;
}
