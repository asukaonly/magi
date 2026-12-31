import { useCallback, useEffect, useRef, useState } from 'react';
import {
  cancelReview, closedMonth, editionAction, readReview, type ReviewEdition, type ReviewGrant,
  type ReviewAction, type ReviewView, type ReviewWindow,
} from '@/api/modules/timelineReview';
import { getRuntimeGeneration } from '@/runtime/config';
import { asEventHandler } from '@/utils/as-event-handler';

/** Kept only in the mounted calendar. Never put this in router state or the shell store. */
export interface ReviewBookmark {
  period: ReviewWindow;
  grant: ReviewGrant;
  mode: 'read' | 'select' | 'open';
  token: string;
  focus?: string;
}
type Reading = {view: ReviewView; mode: ReviewBookmark['mode']; bookmark?: ReviewBookmark};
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
export function useReviewReading(period: ReviewWindow, restore?: ReviewBookmark) {
  const [scope, setScope] = useState<ReviewGrant>({read:['notes','music'],share:[]});
  const [reading, setReading] = useState<Reading>();
  const [pending, setPending] = useState<Operation | 'resume' | undefined>(restore ? 'resume' : undefined);
  const [error, setError] = useState<Operation | 'resume'>();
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
    if (!restore) return;
    const controller = new AbortController();
    const generation = getRuntimeGeneration();
    active.current = {controller,generation};
    const action: ReviewAction = {intent:restore.mode === 'open' ? 'open' : 'resume',token:restore.token};
    const finish = () => {
      if (controller.signal.aborted || generation !== getRuntimeGeneration()) return false;
      active.current = undefined;
      setPending(undefined);
      return true;
    };
    readReview(period, restore.grant, action, controller.signal).then(
      view => { if (finish()) setReading({view,mode:restore.mode,bookmark:restore}); },
      () => { if (finish()) setError('resume'); },
    );
    return () => controller.abort();
  }, [period,restore]);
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
          let action: ReviewAction;
          let grant: ReviewGrant;
          if (mode === 'read') {
            action = {intent:'read'};
            grant = {read:scope.read,share:[]};
          } else if (mode === 'open' && edition) {
            action = {intent:'open',token:edition.version};
            grant = {read:edition.read,share:edition.share};
          } else if (mode === 'select' && token) {
            action = {intent:'select',token};
            grant = scope;
          } else return;
          const view = await readReview(period,grant,action,signal);
          const ref = mode === 'open' ? edition?.version : view.receipt;
          if (current()) setReading({mode,view,bookmark:ref ? {period,grant,mode,token:ref} : undefined});
          break;
        }
        case 'save': {
          const receipt = reading?.view.receipt;
          if (!receipt || edition === undefined) return;
          const saved = await editionAction(period, {intent:'save',receipt,previous:edition?.version ?? null}, signal);
          if (current()) {
            setEdition(saved);
            const bookmark: ReviewBookmark | undefined = saved
              ? {period,mode:'open',token:saved.version,grant:{read:saved.read,share:saved.share}}
              : undefined;
            setReading({mode:'open',view:{...reading.view,receipt:null},bookmark});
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
