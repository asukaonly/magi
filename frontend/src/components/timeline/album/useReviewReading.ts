import { useCallback, useEffect, useRef, useState } from 'react';
import {
  cancelReview, closedMonth, editionAction, readReview, type ReviewEdition, type ReviewGrant,
  type ReviewView, type ReviewWindow,
} from '@/api/modules/timelineReview';
import { getRuntimeGeneration } from '@/runtime/config';
import { asEventHandler } from '@/utils/as-event-handler';

type Reading = {view: ReviewView; mode: 'read' | 'select' | 'open'};
type Operation = Reading['mode'] | 'save' | 'remove';
interface Pending {
  controller: AbortController;
  token?: string;
  generation: number;
}

function stop(pending?: Pending) {
  if (!pending) return;
  pending.controller.abort();
  if (pending.token && pending.generation === getRuntimeGeneration()) {
    // Forget the response locally even when cancellation cannot reach a disconnected service.
    void cancelReview(pending.token).catch(() => undefined);
  }
}

/** The parent remounts this session on range, device or history changes. */
export function useReviewReading(period: ReviewWindow) {
  const [scope, setScope] = useState<ReviewGrant>({read:['notes','music'],share:[]});
  const [reading, setReading] = useState<Reading>();
  const [pending, setPending] = useState<Operation>();
  const [error, setError] = useState<Operation>();
  const [edition, setEdition] = useState<ReviewEdition | null>();
  const [statusFailed, setStatusFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const active = useRef<Pending>();

  const clear = useCallback(() => {
    stop(active.current);
    active.current = undefined;
  }, []);
  useEffect(() => clear, [clear]);
  useEffect(() => {
    if (!closedMonth(period)) return;
    const controller = new AbortController();
    setEdition(undefined);
    setStatusFailed(false);
    editionAction(period, {intent:'status'}, controller.signal).then(
      saved => { if (!controller.signal.aborted) setEdition(saved); },
      () => { if (!controller.signal.aborted) setStatusFailed(true); },
    );
    return () => controller.abort();
  }, [period, refresh]);

  const choose = () => {
    clear();
    setReading(undefined);
    setPending(undefined);
    setError(undefined);
  };

  const run = asEventHandler(async (mode: Operation, token?: string) => {
    if (active.current) return;
    const controller = new AbortController();
    const {signal} = controller;
    const generation = getRuntimeGeneration();
    active.current = {controller, generation, token: mode === 'select' ? token : undefined};
    const current = () => !signal.aborted && generation === getRuntimeGeneration();
    setPending(mode);
    setError(undefined);
    try {
      switch (mode) {
        case 'read':
        case 'select':
        case 'open': {
          const view = mode === 'read'
            ? await readReview(period, {read:scope.read, share:[]}, {intent:'read'}, signal)
            : mode === 'select' && token
              ? await readReview(period, scope, {intent:'select', token}, signal)
              : mode === 'open' && edition
                ? await readReview(period, {read:edition.read, share:edition.share}, {intent:'open', token:edition.version}, signal)
                : undefined;
          if (current() && view) setReading({mode,view});
          break;
        }
        case 'save': {
          const receipt = reading?.view.receipt;
          if (!receipt || edition === undefined) return;
          const saved = await editionAction(period, {intent:'save',receipt,previous:edition?.version ?? null}, signal);
          if (current()) {
            setEdition(saved);
            setReading({mode:'open',view:{...reading.view,receipt:null}});
          }
          break;
        }
        case 'remove':
          if (!edition) return;
          await editionAction(period,{intent:'remove',previous:edition.version},signal);
          if (current()) {
            setEdition(null);
            setReading(undefined);
          }
          break;
      }
    } catch {
      if (current()) {
        setError(mode);
        setReading(undefined);
        if (mode === 'select') stop(active.current);
        if (closedMonth(period)) {
          setEdition(undefined);
          setRefresh(value => value + 1);
        }
      }
    } finally {
      if (active.current?.controller === controller) {
        active.current = undefined;
        setPending(undefined);
      }
    }
  });
  return {reading,pending,error,scope,setScope,run,choose,edition,statusFailed,retry:() => setRefresh(value=>value+1)};
}
