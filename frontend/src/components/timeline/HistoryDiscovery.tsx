import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { historyApi, type Discovery, type DiscoveryQuery, type DiscoveryReasons, type HistoryEvent } from '@/api/modules/timelineHistory';
import { experienceApi } from '@/api/modules/timelineExperiences';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { captureSuggestionRefresh } from './experiences/suggestionRefresh';

type DiscoveryState = {
  request: DiscoveryQuery;
  page: Discovery | 'loading' | 'failed';
  slow?: boolean;
};

function accessChanged(error: unknown, request: DiscoveryQuery) {
  if (!error || typeof error !== 'object' || !('status' in error)) return false;
  return error.status === 401 || error.status === 403 || error.status === 409 ||
    ('anchor_event_id' in request && (error.status === 404 || error.status === 410));
}

/** Keep slow ranking independent of paging and the exact history read. */
export function useHistoryDiscovery() {
  const [state, setState] = useState<DiscoveryState>();
  const ongoing = useRef<{controller:AbortController; request:DiscoveryQuery}>();
  useEffect(() => () => ongoing.current?.controller.abort(), []);
  const reset = useCallback(() => {
    ongoing.current?.controller.abort();
    ongoing.current = undefined;
    setState(undefined);
  }, []);
  const run = useCallback(async (request: DiscoveryQuery, invalidate: () => void) => {
    ongoing.current?.controller.abort();
    const controller = new AbortController();
    ongoing.current = {controller,request};
    setState({request, page: 'loading'});
    const notice = window.setTimeout(() => {
      if (!controller.signal.aborted) setState({request, page: 'loading', slow: true});
    }, 5000);
    try {
      const page = await historyApi.discover(request, controller.signal);
      if (!controller.signal.aborted) setState({request, page});
    } catch (error) {
      if (controller.signal.aborted) return;
      if (accessChanged(error, request)) invalidate();
      else setState({request, page: 'failed'});
    } finally {
      window.clearTimeout(notice);
    }
  }, []);
  // A pair write may outlive its row. Only replay the same live search.
  const refresh = (invalidate: () => void) => {
    const active = ongoing.current;
    if (active && state?.request === active.request && !active.controller.signal.aborted) {
      void run(active.request, invalidate);
    }
  };
  return {state, run, reset, refresh};
}

export function DiscoveryCoverage({page}: {page: Discovery}) {
  const {t} = useTranslation('app');
  if (page.coverage === 'complete' && page.vectors === 'available') return null;
  return <div role="status" className="px-3 py-1 text-xs leading-5 text-muted-foreground">
    {page.coverage === 'partial' && <p>{t('timeline.find.partialDiscovery')}</p>}
    {page.vectors === 'archive_partial' && <p>{t('timeline.find.archiveVectors')}</p>}
    {page.vectors === 'partial' && <p>{t('timeline.find.someVectors')}</p>}
    {page.vectors === 'unavailable' && <p>{t('timeline.find.noVectors')}</p>}
  </div>;
}

/** Keep the undo notification within the reader's modal focus boundary. */
function InferredPair({anchor, original, invalidate, onFeedback, render}: {
  anchor: string;
  original: string;
  invalidate: () => void;
  onFeedback?: () => void;
  render: (action: ReactNode) => ReactNode;
}) {
  const {t} = useTranslation('app');
  const begin = useRequestOwner();
  const [rejected, setRejected] = useState(false);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const respond = async () => {
    if (pending) return;
    const current = begin('pair');
    const refresh = captureSuggestionRefresh();
    setPending(true);
    setFailed(false);
    try {
      await experienceApi.feedback({event_ids:[anchor, original], feedback_kind:'unrelated'}, rejected ? 'undo' : 'unrelated');
      refresh();
      onFeedback?.();
      if (current()) setRejected(!rejected);
    } catch (error) {
      if (accessChanged(error, {anchor_event_id:anchor})) {
        refresh();
        if (current()) invalidate();
      } else if (current()) setFailed(true);
    } finally {
      if (current()) setPending(false);
    }
  };
  const action = <button type="button" disabled={pending} onClick={() => void respond()}
    className="ms-4 rounded-sm text-xs text-muted-foreground hover:text-foreground hover:underline disabled:opacity-50">
    {t(rejected ? 'timeline.curate.undo' : 'timeline.find.unrelated')}
  </button>;
  return <>
    {rejected ? <div className="mx-3 my-2 flex items-center justify-between rounded-md bg-muted/60 px-3 py-2 text-xs">
      <span role="status">{t('timeline.curate.feedback.unrelated')}</span>
      {action}
    </div> : render(action)}
    {failed && <p role="alert" className="px-3 py-1 text-sm">{t('timeline.curate.failed')}</p>}
  </>;
}

export function DiscoveryRecords({state, skip, retry, renderRecord, invalidate, onFeedback}: {
  state: DiscoveryState;
  skip?: Set<string>;
  retry: () => void;
  invalidate?: () => void;
  onFeedback?: () => void;
  renderRecord: (event: HistoryEvent, reasons: DiscoveryReasons, action?: ReactNode) => ReactNode;
}) {
  const {t} = useTranslation('app');
  const {page} = state;
  if (page === 'loading') return <p className="p-3 text-sm text-muted-foreground" role="status">
    {state.slow ? t('query' in state.request ? 'timeline.find.discoveringHistory' : 'timeline.find.discoveringRelated') : t('timeline.find.discovering')}
  </p>;
  if (page === 'failed') return <p className="p-3 text-sm" role="alert">
    {t('timeline.find.discoveryFailed')}
    <button type="button" className="ms-2 text-primary hover:underline" onClick={retry}>{t('timeline.review.retry')}</button>
  </p>;
  const candidates = page.candidates.filter(item => !skip?.has(item.event.event_id));
  const related = candidates.filter(item => !item.possible);
  const possible = candidates.filter(item => item.possible);
  const anchor = 'anchor_event_id' in state.request ? state.request.anchor_event_id : undefined;
  const renderCandidate = ({event, reasons, can_reject}: Discovery['candidates'][number]) =>
    anchor && can_reject && invalidate ?
      <InferredPair key={JSON.stringify([anchor, event.event_id])} anchor={anchor} original={event.event_id}
        invalidate={invalidate} onFeedback={onFeedback} render={action => renderRecord(event, reasons, action)}/> :
      renderRecord(event, reasons);
  return <>
    <DiscoveryCoverage page={page}/>
    {(related.length > 0 || !candidates.length) && <section aria-label={t('timeline.find.related')}>
      <p role="status" className="px-3 py-1 text-xs leading-5 text-muted-foreground">
        {t(related.length ? 'timeline.find.suggested' : 'timeline.find.noRelated')}
      </p>
      {related.map(renderCandidate)}
    </section>}
    {possible.length > 0 && <section aria-label={t('timeline.find.possible')}>
      <h2 className="mx-3 border-b py-2 text-sm font-medium">{t('timeline.find.possible')}</h2>
      <p role="status" className="px-3 py-1 text-xs leading-5 text-muted-foreground">{t('timeline.find.possibleHint')}</p>
      {possible.map(renderCandidate)}
    </section>}
  </>;
}
