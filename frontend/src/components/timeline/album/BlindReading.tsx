import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import type { AlbumItem } from '@/api/modules/timelineAlbum';

export type Selector = 'rules' | 'modelPick';
export type TrialOrder = {first:Selector; repeated:boolean};
export type TrialLog = Map<string, Selector | 'seen'>;

/** Keep only order and prior exposure in this open calendar. No excerpts or answers leave it. */
export function startTrial(log: TrialLog, month: string): TrialOrder {
  const previous = log.get(month);
  const assigned = Array.from(log.values()).filter(value => value !== 'seen');
  const last = assigned[assigned.length-1];
  const first = previous && previous !== 'seen' ? previous :
    last ? (last === 'rules' ? 'modelPick' : 'rules') : Math.random() < 0.5 ? 'rules' : 'modelPick';
  log.set(month, first);
  return {first, repeated:!!previous};
}

export function BlindReading({order, rules, model, children}: {
  order:TrialOrder;
  rules: AlbumItem[];
  model: AlbumItem[];
  children:(items:AlbumItem[], reveal:boolean) => ReactNode;
}) {
  const {t} = useTranslation('app');
  const [other, setOther] = useState(false);
  const [compared, setCompared] = useState(false);
  const [feeling, setFeeling] = useState('');
  const [preference, setPreference] = useState('');
  const firstModel = order.first === 'modelPick';
  const identical = rules.length === model.length && rules.every((item,i) => item.event_id === model[i]?.event_id);
  const revealed = identical || !!preference;
  const currentModel = firstModel !== other;
  const rows = currentModel ? model : rules;
  const rate = (key:string, selected:string, save:(key:string) => void) => <button key={key} type="button"
    className={cn('rounded-full border border-border px-3 py-1 hover:bg-muted', selected === key && 'border-primary bg-primary/5 text-primary')}
    aria-pressed={selected===key} onClick={() => save(key)}>{t('timeline.album.'+key)}</button>;
  return <section aria-label={t('timeline.album.compare')}>
    <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground" role="status">
      {identical ? t('timeline.album.same') : t(other ? 'timeline.album.second' : 'timeline.album.first')}
      {order.repeated && <span>· {t('timeline.album.again')}</span>}
      {revealed && !identical && <span>· {t(currentModel ? 'timeline.album.modelPick' : 'timeline.album.rules')}</span>}
    </div>
    {rows.length ? children(rows, revealed && (currentModel || identical)) :
      <p className="py-6 text-sm text-muted-foreground">{t('timeline.album.noPick')}</p>}
    <div className="space-y-3 border-t border-border/60 pt-5 text-[13px]">
      {!other && !identical && !revealed && <>
        <p>{t('timeline.album.response')}</p>
        <div className="flex flex-wrap gap-2">{['recognized','remembered','neutral','uneasy'].map(key =>
          rate(key,feeling, value => setFeeling(value===feeling ? '' : value)))}</div>
      </>}
      {!identical && <Button size="sm" variant="outline" onClick={() => {setOther(!other);setCompared(true);}}>
        {t(other ? 'timeline.album.backFirst' : 'timeline.album.seeOther')}
      </Button>}
      {compared && !revealed && <div className="flex flex-wrap items-center gap-2">
        {t('timeline.album.prefer')}
        {['first','second','tie','skip'].map(key => rate(key,preference,setPreference))}
      </div>}
      {revealed && !identical && <p>
        {t('timeline.album.reveal',{first:t('timeline.album.'+order.first),
          second:t(firstModel ? 'timeline.album.rules' : 'timeline.album.modelPick')})}
        {preference && preference !== 'skip' && ' · '+t('timeline.album.'+preference)}
      </p>}
      <p className="text-xs text-muted-foreground">{t('timeline.album.privateAnswers')}</p>
    </div>
  </section>;
}
