import { useTranslation } from 'react-i18next';
import type { AlbumItem } from '@/api/modules/timelineAlbum';

interface Props {
  cue: NonNullable<AlbumItem['cue']>;
  timezone: string;
  onOriginal: (id: string) => void;
}

export function AlbumCue({cue, timezone, onOriginal}: Props) {
  const {t, i18n} = useTranslation('app');
  const {relation, first, last} = cue.link;
  const time = new Intl.DateTimeFormat(i18n.language, {
    timeZone:timezone, month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', hourCycle:'h23',
  });
  const values = {
    first:time.format(first.timestamp * 1000), last:time.format(last.timestamp * 1000),
    from:first.label, to:last.label, track:first.label,
  };
  const music = cue.kind === 'music' || cue.kind === 'genre';
  const pageLabel = (point:typeof first) => point.label ||
    (point.section ? t(`timeline.album.sections.${point.section}`) : '');
  const line = relation === 'return' ? t('timeline.album.cue.return', values)
    : relation === 'change' ? t('timeline.album.cue.change', values)
    : music ? t('timeline.album.cue.tracks', values)
    : cue.kind === 'reading' && cue.distinct === 1 ? t('timeline.album.samePage', values)
    : t('timeline.album.pages', {...values, from:pageLabel(first), to:pageLabel(last)});
  const stats = [
    t('timeline.album.cue.days', {count:cue.days}),
    t('timeline.album.cue.records', {count:cue.count}),
    ...(music ? [t('timeline.album.cue.tracks', {count:cue.distinct})] : []),
  ];
  return <div className="mt-1.5">
    <p className="whitespace-pre-line text-[15px] leading-7 wrap-anywhere">{line}</p>
    {cue.baseline && <p className="mt-1 text-[13px] leading-5 text-muted-foreground">
      {t(cue.baseline === 'higher' ? 'timeline.album.higher' : 'timeline.album.familiar')}
    </p>}
    <div className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-xs leading-5 text-muted-foreground">
      <span>{stats.join(' · ')}</span>
      <button type="button" className="hover:text-foreground hover:underline" onClick={() => onOriginal(first.event_id)}>
        {t('timeline.album.cue.first')}
      </button>
      <button type="button" className="hover:text-foreground hover:underline" onClick={() => onOriginal(last.event_id)}>
        {t('timeline.album.cue.last')}
      </button>
    </div>
  </div>;
}
