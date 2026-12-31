import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import {
  requestAlbum, type AlbumAction, type AlbumScope, type AlbumView, type PhotoAccount,
} from '@/api/modules/timelineAlbum';
import { experienceApi } from '@/api/modules/timelineExperiences';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { monthKeyForDate } from '@/domain/timeline/calendarWindow';
import { asEventHandler } from '@/utils/as-event-handler';
import { useExperiencePhotos } from '../experiences/photos/useExperiencePhotos';
import { sourceKey } from '../experiences/photos/usePhotoAccounts';
import type { MonthWindow } from './MonthCalendar';
import { startTrial, type TrialLog, type TrialOrder } from './BlindReading';

export interface AlbumSession extends MonthWindow {
  recentThrough?: string;
  blind: boolean;
  trials: TrialLog;
  importJobId?: string;
}

type Reading = {view:AlbumView; kind:AlbumAction['intent']; order?:TrialOrder; key:string};
const noPhotos: PhotoAccount[] = [];

export function useMonthlyReading({start,end,timezone,blind,trials,importJobId,recentThrough}: AlbumSession) {
  const importsOnly = !!importJobId;
  const {t} = useTranslation('app');
  const photos = useExperiencePhotos(importsOnly ? undefined : 'settings');
  const month = monthKeyForDate(start);
  const [arranging,setArranging] = useState(blind);
  const [web,setWeb] = useState(false);
  const [history,setHistory] = useState(false);
  const [chat,setChat] = useState(importsOnly);
  const [reading,setReading] = useState<Reading>();
  const [accounts,setAccounts] = useState<PhotoAccount[]>([]);
  const [pending, setPending] = useState<'read' | 'model'>();
  const [omitting,setOmitting] = useState(false);
  const [problem,setProblem] = useState<'local'|'model'>();
  const request = useRef<AbortController>();
  const {sources, accounts:verified, suspended} = photos;
  const eligible = useMemo(() => {
    if (importsOnly || suspended || !sources.length) return noPhotos;
    const approved = sources.filter(row => verified.get(sourceKey(row.source,row.connection))?.binding === row.binding)
      .map(row => ({source:row.source,connection_id:row.connection}));
    return approved.length ? approved : noPhotos;
  }, [sources,verified,suspended,importsOnly]);
  const [epoch, setEpoch] = useState(0);
  const first = useRef(blind);
  const deviceScope = JSON.stringify([start,end,timezone,eligible,epoch,importJobId,recentThrough]);
  const begin = useRequestOwner(deviceScope);
  const base = useMemo<AlbumScope>(() => ({
    ...(recentThrough ? {recent_through:recentThrough} : {month}),
    timezone, include_chat:importsOnly, include_web:false, compare_history:false, import_job_id:importJobId, photos:eligible,
  }), [month,timezone,importsOnly,importJobId,eligible,recentThrough]);
  const initial = useMemo(() => ({...base, include_chat:chat, include_web:web, compare_history:history}), [base,chat,web,history]);

  const read = useCallback(async (scope: AlbumScope, action:AlbumAction) => {
    const current = begin('read');
    if (!current()) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setPending(action.intent === 'read' ? 'read' : 'model');
    setReading(undefined);
    setProblem(undefined);
    try {
      const view = await requestAlbum(scope,action,start,end,controller.signal);
      if (!current() || controller.signal.aborted) return;
      const trialKey = scope.month ?? scope.recent_through;
      const order = action.intent === 'compare' ? startTrial(trials,trialKey) : undefined;
      if (!trials.has(trialKey)) trials.set(trialKey,'seen');
      setAccounts(view.photo_accounts);
      setReading({view,kind:action.intent,order,key:deviceScope});
    } catch {
      if (current() && !controller.signal.aborted) setProblem(action.intent === 'read' ? 'local' : 'model');
    } finally {
      if (current()) setPending(undefined);
    }
  }, [begin, start, end, trials, deviceScope]);

  useTimelineInvalidation(() => {
    request.current?.abort();
    begin('read');
    begin('less');
    first.current = false;
    setReading(undefined);
    setArranging(false);
    setOmitting(false);
    setAccounts([]);
    setChat(importsOnly);
    setWeb(false);
    setHistory(false);
    setEpoch(value => value+1);
  }, {includePlugins:true});

  // Only local reads may be replayed by a mount, profile update or media reauthorization.
  const local = useCallback(() => {
    first.current = false;
    setArranging(false);
    void read(initial,{intent:'read'});
  }, [initial,read]);

  useEffect(() => {
    setChat(base.include_chat);
    setWeb(false);
    setHistory(false);
    setOmitting(false);
    if (!first.current) void read(base, {intent:'read'});
    return () => request.current?.abort();
  }, [read, base]);

  const confirm = (scope: AlbumScope, mode:'local'|'select'|'compare', token?:string) => {
    if (mode !== 'local' && !token) return;
    first.current = false;
    setArranging(false);
    setChat(scope.include_chat);
    setWeb(scope.include_web);
    setHistory(scope.compare_history);
    void read(scope, mode !== 'local' && token ? {intent:mode, token} : {intent:'read'});
  };
  const feedback = async (id:string, undo=false) => {
    const current = begin('less');
    if (!current()) return;
    setOmitting(true);
    try {
      await experienceApi.feedback({event_ids:[id], feedback_kind:'less'}, undo ? 'undo' : 'less');
      if (!current()) return;
      local();
      if (!undo) toast(t('timeline.curate.feedback.less'), {action:{
        label:t('timeline.curate.undo'), onClick:() => {if (current()) void feedback(id,true);},
      }});
    } catch {
      if (current()) toast.error(t('timeline.curate.failed'));
    } finally {
      if (current()) setOmitting(false);
    }
  };
  return {
    arranging, arrange: () => setArranging(true), pending, omitting, problem, photos, accounts,
    reading:reading?.key === deviceScope ? reading : undefined, initial, confirm, local,
    less:asEventHandler((id:string) => feedback(id)),
  };
}
