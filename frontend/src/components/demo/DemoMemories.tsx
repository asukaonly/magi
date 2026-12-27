import { useReadingPosition } from './useReadingPosition';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { CampingReview } from './CampingReview';
import { ModuleTabs, moduleLinkClass } from '@/components/layout/TitleBarElements';
import type { DemoMemory } from '@/runtime/demo/contracts';
import { Originals, ReaderLink, ReaderStatus } from './ReaderControls';
import type { ReaderProps } from './visit';

const memoryAnchor = (id: string) => `memory-${id}`;

function MemoryItem({ memory, visit }: { memory: DemoMemory; visit: ReaderProps }) {
  const { t } = useTranslation('demo');
  const { openEvidence } = visit;
  const question = memory.state === 'pending' && !visit.state.actions[memory.id]?.length;
  return <li className="space-y-1 py-5">
    <div className="flex items-center gap-3">
      <h2 tabIndex={-1} data-reader-anchor={memoryAnchor(memory.id)} className="font-medium">{memory.label}</h2>
      <span className="text-xs text-muted-foreground">{t(question ? 'memory.question' : `memory.${memory.state}`)}</span>
    </div>
    <p className="text-sm leading-6">{memory.text}</p>
    <Originals ids={memory.refs} open={openEvidence} />
    {memory.history && <ol className="ml-1 space-y-2 border-l border-border pl-4">
      {memory.history.map(entry => <li key={entry.refs.join(',')} className="flex flex-wrap items-center gap-x-4 text-sm leading-6 text-muted-foreground">
        {entry.text}<Originals ids={entry.refs} open={openEvidence} />
      </li>)}
    </ol>}
    {memory.id === 'camp' && <CampingReview visit={visit} />}
    {memory.id === 'pace-check' && <ReaderLink anchor="pace-check" label={t('memory.weekend')} onClick={visit.goFriday} />}
  </li>;
}

const sections = ['about', 'pending', 'recaps', 'threads'] as const;

export type MemorySection = typeof sections[number];

export function DemoMemoryNavigation({ section, onSectionChange, onSearch }: {
  section: MemorySection | 'search'; onSectionChange: (section: MemorySection) => void; onSearch: () => void;
}) {
  const { t } = useTranslation('demo');
  return <ModuleTabs label={t('nav.memory')}>
    {sections.map(id => <button key={id} type="button"
      className={moduleLinkClass(section === id)} aria-current={section === id ? 'page' : undefined}
      onClick={() => onSectionChange(id)}>{t(`memory.${id}`)}</button>)}
    <button type="button" className={moduleLinkClass(section === 'search')}
      aria-current={section === 'search' ? 'page' : undefined} onClick={onSearch}>{t('nav.search')}</button>
  </ModuleTabs>;
}

export function DemoMemories({ memoryId, section, onSectionChange, ...visit }: ReaderProps & {
  memoryId?: string; section: MemorySection; onSectionChange: (section: MemorySection, anchor?: string) => void;
}) {
  const { t } = useTranslation('demo');
  const { state, client, openThread, openEvidence } = visit;
  const result = useQuery({
    queryKey: ['demo', state.revision, 'memories'],
    queryFn: ({ signal }) => client.memories(signal),
  });
  const viewport = useReadingPosition(visit.position, !!result.data);
  if (!result.data) return <ReaderStatus query={result} />;
  const { items, recaps } = result.data;
  const priority = memoryId ?? 'cup';
  const pending = items.filter(item => item.state === 'pending' && state.actions[item.id]?.length);
  const about = items.filter(item => !pending.includes(item))
    .sort((a, b) => Number(b.id === priority) - Number(a.id === priority));
  return <div ref={viewport} className="min-h-0 flex-1 overflow-y-auto">
    <div className="mx-auto w-full max-w-3xl space-y-4 px-6 py-6">
      <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2">
        <h1 className="font-editorial text-2xl font-semibold">{t(`memory.${section}`)}</h1>
        {section === 'about' && pending.length > 0 && (
          <ReaderLink label={t('memory.review')} onClick={() => onSectionChange('pending', memoryAnchor(pending[0].id))} />
        )}
      </div>
      {(section === 'pending' || section === 'about') && state.decisions.camp && <CampingReview visit={visit} />}
      {section === 'threads' ? <ul className="divide-y divide-border/60">
        {Object.entries(state.edition.threads).map(([id, title]) =>
          <li key={id} className="py-2"><ReaderLink label={title} onClick={() => openThread(id)} /></li>)}
      </ul> : section === 'recaps' ? <ul className="divide-y divide-border/60">
        {recaps.map(recap => <li key={recap.id} className="space-y-2 py-4">
          <h2 className="font-medium">{recap.title}</h2>
          <p className="text-xs text-muted-foreground">
            <time dateTime={recap.start}>{recap.start}</time>
            {recap.end !== recap.start && <> – <time dateTime={recap.end}>{recap.end}</time></>}
          </p>
          <p className="text-sm leading-6">{recap.text}</p>
          <Originals ids={recap.refs} open={openEvidence} />
        </li>)}
      </ul> : <ul className="divide-y divide-border/60">
        {(section === 'pending' ? pending : about).map(item => <MemoryItem key={item.id} visit={visit} memory={item} />)}
      </ul>}
    </div>
  </div>;
}
