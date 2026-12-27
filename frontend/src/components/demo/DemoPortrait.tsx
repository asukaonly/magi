import { useTranslation } from 'react-i18next';
import { EvidenceTrigger } from '@/components/memory/evidence/EvidenceTrigger';
import { PortraitGroupCard, PortraitHeading, PortraitSection } from '@/components/memory/portrait/PortraitLayout';
import type { DemoMemory } from '@/runtime/demo/contracts';
import { CampingReview } from './CampingReview';
import { DemoDisclosure } from './DemoDisclosure';
import { memoryAnchor } from './memoryNavigation';
import { ReaderLink } from './ReaderControls';
import { GuideNote } from './GuideNote';
import type { ReaderProps } from './visit';

// These are editorial groupings of the bundled edition, not inferred profile categories.
const groups = [
  { id: 'preferences', label: 'app:memory.portrait.world.groups.preferences', items: ['cup', 'photos', 'chair', 'practice'] },
  { id: 'identity', label: 'app:memory.portrait.world.groups.identity', items: ['name', 'age', 'home', 'job'] },
  { id: 'projects', label: 'memory.projects', items: ['map', 'local', 'case'] },
  { id: 'people', label: 'memory.people', items: ['friend', 'colleague'] },
  { id: 'travel', label: 'memory.travel', items: ['uji', 'pace'] },
];

function Fact({ memory, visit }: { memory: DemoMemory; visit: ReaderProps }) {
  const { t } = useTranslation('demo');
  function evidence(label: string, refs: string[]) {
    return refs.length > 0 && (
      <EvidenceTrigger compact label={t('memory.evidence', { label })} onClick={() => visit.openEvidence(refs)} />
    );
  }
  return (
    <li>
      <div className="group">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <h4 tabIndex={-1} data-reader-anchor={memoryAnchor(memory.id)}
            className="text-sm font-medium text-[hsl(var(--memory-title))]">{memory.label}</h4>
          {(memory.state === 'dated' || memory.state === 'observed') && (
            <span className="text-xs text-muted-foreground">{t(`memory.${memory.state}`)}</span>
          )}
        </div>
        <p className="text-[0.95rem] leading-7 text-[hsl(var(--memory-title))]">
          {memory.text}{evidence(memory.label, memory.refs)}
        </p>
      </div>
      {!!memory.history?.length && (
        <DemoDisclosure name={memory.id} label={t('memory.changes')} position={visit.position}>
          <ol className="ml-1 mt-1 space-y-2 border-l border-border pl-3 text-sm leading-6 text-muted-foreground">
            {memory.history.map(entry => (
              <li key={entry.refs.join(',')} className="group">
                {entry.text}{evidence(entry.text, entry.refs)}
              </li>
            ))}
          </ol>
        </DemoDisclosure>
      )}
      {memory.id === 'camp' && <CampingReview visit={visit} />}
      {memory.id === 'pace-check' && <ReaderLink anchor="pace-check" label={t('memory.weekend')} onClick={visit.goFriday} />}
    </li>
  );
}

export function DemoPending({ items, visit }: { items: DemoMemory[]; visit: ReaderProps }) {
  const { t } = useTranslation('demo');
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">{t('app:memory.nav.pending')}</h1>
      {visit.state.decisions.camp && <CampingReview visit={visit} />}
      {items.length ? (
        <ul className="space-y-4 rounded-xl border border-border bg-[hsl(var(--memory-panel))] p-5">
          {items.map(item => <Fact key={item.id} memory={item} visit={visit} />)}
        </ul>
      ) : !visit.state.decisions.camp && <p className="text-sm text-muted-foreground">{t('memory.empty')}</p>}
      {visit.guide && !visit.state.decisions.camp && <GuideNote guide={visit.guide} text={t('guide.pending')}>
        <ReaderLink label={t('guide.skipReview')} onClick={visit.guide.showSources} />
      </GuideNote>}
    </div>
  );
}

export function DemoPortrait({ items, visit, review }: {
  items: DemoMemory[];
  visit: ReaderProps;
  review?: () => void;
}) {
  const { t } = useTranslation('demo');
  const known = items.filter(item => item.state !== 'pending');
  const questions = items.filter(item => item.state === 'pending');
  const remaining = new Map(known.map(item => [item.id, item]));
  const cards = groups.map(({ id, label, items }) => ({
    id, label, facts: items.flatMap(key => {
      const fact = remaining.get(key);
      remaining.delete(key);
      return fact ? [fact] : [];
    }),
  }));
  if (remaining.size) cards.push({ id: 'other', label: 'memory.other', facts: [...remaining.values()] });
  if (questions.length) cards.push({ id: 'questions', label: 'memory.question', facts: questions });
  return (
    <div className="space-y-8 px-1 pb-10 pt-3">
      <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2">
        <PortraitHeading name={t('cast.user')} meta={t('memory.meta', { count: visit.state.days.length })} />
        {!visit.guide && review && <ReaderLink label={t('memory.review')} onClick={review} />}
      </div>
      {visit.guide && <GuideNote guide={visit.guide} text={t('guide.portrait')}>
        {review ? <ReaderLink label={t('memory.review')} onClick={review} />
          : <ReaderLink label={t('guide.sources')} onClick={visit.guide.showSources} />}
      </GuideNote>}
      {visit.state.decisions.camp && <CampingReview visit={visit} />}
      <PortraitSection totalCount={known.length} empty={!known.length}>
        {cards.map(group => group.facts.length > 0 && (
          <PortraitGroupCard key={group.id} id={group.id} title={t(group.label)}>
            <ul className="space-y-3">
              {group.facts.map(item => <Fact key={item.id} memory={item} visit={visit} />)}
            </ul>
          </PortraitGroupCard>
        ))}
      </PortraitSection>
    </div>
  );
}
