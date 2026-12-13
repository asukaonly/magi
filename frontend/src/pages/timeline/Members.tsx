import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowDown, ArrowUp, X } from 'lucide-react';
import { Link } from 'react-router';
import { experienceApi, type Chapter, type Evidence, type ExperienceAction, type ExperienceDetail } from '@/api/modules/timelineExperiences';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { EvidenceLine, PageFooter } from '@/components/timeline/experiences/Common';
import { usePages } from '@/components/timeline/experiences/usePages';
import { useStartDraft } from '@/components/timeline/experiences/useStartDraft';
import { useTimelineState } from '@/components/timeline/experiences/navigation';
import { HistoryReader } from '@/components/timeline/HistoryReader';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';

interface Props {
  item: ExperienceDetail;
  apply: (change: ExperienceAction) => void;
  disabled: boolean;
  conflict: boolean;
  chapterEdits?: Chapter[];
  onEditChapters: (rows?: Chapter[]) => void;
}

export function Members({item, apply, disabled, conflict, chapterEdits, onEditChapters: setChapters}: Props) {
  const {t} = useTranslation('app');
  const {calendar} = useTimelineState();
  const editing = chapterEdits !== undefined;
  const chapters = chapterEdits ?? item.chapters;
  const [chapter, setChapter] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [removing, setRemoving] = useState<Evidence>();
  const [finding, setFinding] = useState(false);
  const draft = useStartDraft();
  const page = usePages(item.version, cursor => experienceApi.evidence(item.experience_id, item.version, item.status === 'hidden', cursor));
  const current = chapters.find(entry => entry.chapter_id === chapter);
  const visible = page.items.filter(record => !current || current.event_ids.includes(record.event_id));
  const move = (index: number, delta: number) => {
    const next = chapters.slice();
    next.splice(index + delta, 0, ...next.splice(index, 1));
    setChapters(next);
  };
  const assign = (eventId: string, chapterId: string) => {
    setChapters(chapters.map(row => ({
      ...row, event_ids: row.chapter_id === chapterId
        ? [...row.event_ids, eventId] : row.event_ids.filter(key => key !== eventId),
    })));
  };
  return <fieldset disabled={disabled || draft.busy} className="space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-lg font-semibold">{t('timeline.curate.records', {count: item.source_event_count})}</h2>
      <div className="flex flex-wrap gap-2">
        {!editing && item.status === 'active' && <Button variant="outline" size="sm" onClick={() => {setChapters(item.chapters); setChapter(''); setSelected([]); setRemoving(undefined);}}>{t('timeline.curate.editChapters')}</Button>}
        {!editing && item.progress === 'ongoing' && item.status !== 'hidden' &&
          <Button size="sm" onClick={() => setFinding(true)}>{t('timeline.curate.append')}</Button>}
      </div>
    </div>
    {editing ? <div className="space-y-3 rounded-lg border p-4">
      <p className="text-sm text-muted-foreground">{t('timeline.curate.chapterHint')}</p>
      {chapters.map((row, index) => <div key={row.chapter_id} className="flex flex-wrap items-center gap-2">
        <Input maxLength={200} aria-label={t('timeline.curate.chapterName', {index: index + 1})} value={row.title} className="min-w-36 flex-1"
          onChange={e => setChapters(chapters.map(c => c === row ? {...c, title: e.target.value} : c))}/>
        <span className="text-xs text-muted-foreground">{t('timeline.review.records', {count: row.event_ids.length})}</span>
        <Button size="sm" variant="ghost" disabled={!index} aria-label={t('timeline.curate.up')} onClick={() => move(index, -1)}><ArrowUp size={14}/></Button>
        <Button size="sm" variant="ghost" disabled={index === chapters.length - 1} aria-label={t('timeline.curate.down')} onClick={() => move(index, 1)}><ArrowDown size={14}/></Button>
        <Button size="sm" variant="ghost" aria-label={t('timeline.curate.removeChapter')} onClick={() => setChapters(chapters.filter(c => c !== row))}><X size={14}/></Button>
      </div>)}
      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="outline" size="sm" className="mr-auto" onClick={() => setChapters([...chapters, {
          chapter_id: crypto.randomUUID(), title: '', event_ids: [],
        }])}>{t('timeline.curate.newChapter')}</Button>
        <Button size="sm" variant="ghost" onClick={() => setChapters()}>{t('common.cancel')}</Button>
        <Button size="sm" disabled={conflict || chapters.some(c => !c.title.trim() || !c.event_ids.length)}
          onClick={() => apply({action: 'chapters', chapters})}>{t('common.save')}</Button>
      </div>
    </div> : chapters.length > 0 && <div className="flex flex-wrap gap-2">
      <Button variant={!chapter ? 'secondary' : 'ghost'} size="sm" onClick={() => setChapter('')}>{t('timeline.curate.filters.all')}</Button>
      {chapters.map(row => <Button key={row.chapter_id} variant={chapter === row.chapter_id ? 'secondary' : 'ghost'}
        size="sm" onClick={() => setChapter(row.chapter_id)}>{row.title} · {row.event_ids.length}</Button>)}
    </div>}
    {selected.length > 0 && <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-muted/60 p-3">
      <p className="text-sm">{t('timeline.curate.copyHint')}</p>
      <Button size="sm" onClick={() => void draft.start({event_ids: selected}, calendar)}>{t('timeline.curate.copy', {count: selected.length})}</Button>
    </div>}
    <div className="divide-y border-t">
      {visible.map(record => {
        const assigned = chapters.find(entry => entry.event_ids.includes(record.event_id));
        const stamp = new Date(record.timestamp * 1000);
        stamp.setHours(0, 0, 0, 0);
        return <article key={record.event_id}>
          <EvidenceLine item={record} selected={selected.includes(record.event_id)} toggle={editing || item.status === 'hidden' ? undefined : () =>
            setSelected(selected.includes(record.event_id) ? selected.filter(key => key !== record.event_id) : [...selected, record.event_id])}>
            {editing ? <select value={assigned?.chapter_id ?? ''} aria-label={t('timeline.curate.assign', {title: record.content_preview})}
              onChange={e => assign(record.event_id, e.target.value)} className="max-w-52 rounded-md border bg-background p-2 text-sm">
              <option value="">{t('timeline.curate.unassigned')}</option>
              {chapters.map((entry, i) => <option value={entry.chapter_id} key={entry.chapter_id}>{entry.title || t('timeline.curate.chapterName', {index: i+1})}</option>)}
            </select> : <>
              <span className="text-xs text-muted-foreground">{assigned?.title}</span>
              <Link className="text-xs text-primary hover:underline" to="/timeline" state={{fromExperience:item.experience_id, hidden:item.status === 'hidden', calendar: {
                scale: 'day', start: stamp.getTime()/1000, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
                trail: [], scrollTop: 0, focusId: record.event_id,
              }}}>{t('timeline.curate.day')}</Link>
              <MemoryEvidenceButton target={{ title: record.content_preview, eventIds: [record.event_id] }}/>
              {item.status === 'active' && <Button size="sm" variant="ghost" onClick={() => setRemoving(record)}>{t('timeline.curate.remove')}</Button>}
            </>}
          </EvidenceLine>
          {removing?.event_id === record.event_id && <div className="flex flex-wrap items-center gap-2 rounded-md border p-3 text-sm">
            <p className="mr-auto">{item.source_event_count > 1 ? t('timeline.curate.removeHint', {count: item.source_event_count - 1}) : t('timeline.curate.last')}</p>
            {item.source_event_count > 1 && assigned?.event_ids.length === 1 &&
              <p>{t('timeline.curate.emptyChapterWarning', {title: assigned.title})}</p>}
            <Button size="sm" variant="ghost" onClick={() => setRemoving(undefined)}>{t('common.cancel')}</Button>
            {item.source_event_count > 1 && <Button size="sm" variant="outline" onClick={() => apply({action:'remove', event_ids:[record.event_id]})}>{t('timeline.curate.exclude')}</Button>}
          </div>}
        </article>;
      })}
      <PageFooter page={page}/>
    </div>
    {!editing && item.status === 'active' && item.excluded_evidence.length > 0 && <details>
      <summary className="cursor-pointer text-sm text-muted-foreground">{t('timeline.curate.excluded')} · {item.excluded_evidence.length}</summary>
      {item.excluded_evidence.map(record => <EvidenceLine key={record.event_id} item={record}>
        <Button variant="outline" size="sm" onClick={() => apply({action: 'restore', event_ids: [record.event_id]})}>{t('timeline.curate.restore')}</Button>
      </EvidenceLine>)}
    </details>}
    {finding && <HistoryReader onClose={() => setFinding(false)} busy={draft.busy} onChoose={ids =>
      void draft.start({event_ids: ids, target_experience_id:item.experience_id}, calendar)}/>}
  </fieldset>;
}
