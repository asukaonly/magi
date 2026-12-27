import { Checkbox } from '@/components/ui/checkbox';
import { useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router';
import { ArrowLeft, ImagePlus } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { Evidence, Experience } from '@/api/modules/timelineExperiences';
import { Button } from '@/components/ui/button';
import { SourceIcon, observationLabel } from '../immersive/SourceIcon';
import { HistoryReader } from '../HistoryReader';
import { RecordCaption } from '../RecordCaption';
import { experiencePath, useTimelineState } from './navigation';

export function titleOf(item: Experience, fallback: string) {
  return item.user_label || item.display_title || item.title || fallback;
}

export function ReturnLink() {
  const {t} = useTranslation('app');
  const {calendar, hidden, fromExperience} = useTimelineState();
  const target = fromExperience ? experiencePath(fromExperience) : calendar ? '/timeline' : '/timeline/experiences';
  return <Link to={target} state={{calendar, hidden, eventId:fromExperience ? calendar?.eventId : undefined}}
    className="inline-flex gap-2 py-2 text-sm text-muted-foreground hover:text-foreground">
    <ArrowLeft size={18}/>{t(fromExperience ? 'timeline.readExperience.backExperience' : calendar ? 'timeline.curate.backDay' : 'timeline.curate.back')}
  </Link>;
}

export function PageFooter({page}: {page: {
  loading: boolean; failed: boolean; more?: () => void; reload: () => void;
}}) {
  const {t} = useTranslation('app');
  if (page.loading) return <p role="status" className="py-3 text-sm text-muted-foreground">{t('common.loading')}</p>;
  if (page.failed) return <p role="alert" className="py-3 text-sm">{t('timeline.find.failed')}
    <Button variant="ghost" size="sm" onClick={page.reload}>{t('timeline.review.retry')}</Button></p>;
  return page.more ? <Button variant="outline" size="sm" className="my-4" onClick={page.more}>{t('timeline.find.more')}</Button> : null;
}

export function CoverControls({hasCover, upload, clear, disabled}: {
  hasCover: boolean; upload: (file: File) => void; clear: () => void; disabled: boolean;
}) {
  const picker = useRef<HTMLInputElement>(null);
  const {t} = useTranslation('app');
  return <>
    <input hidden type="file" accept="image/*" ref={picker} onChange={event => {
      const file = event.target.files?.[0];
      event.target.value = '';
      if (file) upload(file);
    }}/>
    <Button variant="outline" size="sm" disabled={disabled} onClick={() => picker.current?.click()}>
      <ImagePlus size={16}/>{t('timeline.curate.cover')}
    </Button>
    {hasCover && <Button variant="ghost" size="sm" disabled={disabled} onClick={clear}>{t('timeline.curate.clearCover')}</Button>}
  </>;
}

export function OriginalDayLink({item, record}: {item: Experience; record: Pick<Evidence, 'event_id' | 'timestamp'>}) {
  const {t} = useTranslation('app');
  const stamp = new Date(record.timestamp * 1000);
  stamp.setHours(0, 0, 0, 0);
  return <Link className="text-xs text-primary hover:underline" to="/timeline"
    state={{fromExperience:item.experience_id, hidden:item.status === 'hidden', calendar: {
      scale:'day', start:stamp.getTime()/1000, timezone:Intl.DateTimeFormat().resolvedOptions().timeZone,
      trail:[], scrollTop:0, moment:record.timestamp, eventId:record.event_id,
    }}}>{t('timeline.curate.day')}</Link>;
}

export function EvidenceLine({item, selected, toggle, disableToggle, children}: {
  item: Evidence; selected?: boolean; toggle?: () => void; disableToggle?: boolean; children?: ReactNode;
}) {
  const {t, i18n} = useTranslation('app');
  const [reading, setReading] = useState(false);
  const date = new Date(item.timestamp * 1000).toLocaleString(i18n.language, {dateStyle: 'medium', timeStyle: 'short'});
  return <div className="flex flex-wrap items-start gap-3 py-3 text-sm">
    {toggle && <Checkbox className="mt-1" aria-label={item.content_preview || date} checked={selected} disabled={disableToggle} onChange={toggle}/>}
    <div className="min-w-36 flex-1 space-y-1.5">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <SourceIcon sourceType={item.source}/>{observationLabel(item.source, item.timestamp, t)}<time>{date}</time>
      </div>
      <p className="whitespace-pre-wrap wrap-anywhere">
        <RecordCaption title={item.content_preview} compact={item.compact_title}/>
      </p>
      {item.correction_status && item.correction_status !== 'uncorrected' && <p className="text-xs text-muted-foreground">{t(`timeline.find.${item.correction_status}`)}</p>}
      <button type="button" onClick={() => setReading(true)} className="text-xs text-primary hover:underline">{t('timeline.find.around')}</button>
    </div>
    <div className="flex flex-wrap items-center gap-2">{children}</div>
    {reading && <HistoryReader initialAnchor={item.event_id} onClose={() => setReading(false)}/>}
  </div>;
}
