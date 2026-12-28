import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { ModuleCount, ModuleTabs, moduleLinkClass } from '@/components/layout/TitleBarElements';
import { memoryTabs, type MemoryTabId } from '@/components/layout/memoryTabs';
import { MemoryPageSurface } from '@/components/memory/MemoryPageSurface';
import type { DemoRecap, DemoSource } from '@/runtime/demo/contracts';
import { DemoPortrait, DemoPending } from './DemoPortrait';
import { DemoSourceList } from './DemoSourceList';
import { DemoOverview } from './DemoOverview';
import { Originals, ReaderStatus } from './ReaderControls';
import { storyAnchor, type MemorySection } from './memoryNavigation';
import { useReadingPosition } from './useReadingPosition';
import { useGuideDestination } from './useGuideProgress';
import type { ReaderProps } from './visit';

export function DemoMemoryNavigation({ section, pendingCount, onSectionChange, onSearch }: {
  section: MemoryTabId;
  pendingCount: number;
  onSectionChange: (section: MemorySection) => void;
  onSearch: () => void;
}) {
  const { t } = useTranslation('app');
  return (
    <ModuleTabs label={t('shell.memory')}>
      {memoryTabs.map(({ id, label }) => (
        <button key={id} type="button" aria-label={t(label)}
          className={moduleLinkClass(section === id)} aria-current={section === id ? 'page' : undefined}
          onClick={() => id === 'recall' ? onSearch() : onSectionChange(id)}>
          {t(label)}
          {id === 'pending' && <ModuleCount count={pendingCount} />}
        </button>
      ))}
    </ModuleTabs>
  );
}

function DemoStories({ recaps, openEvidence }: { recaps: DemoRecap[]; openEvidence: ReaderProps['openEvidence'] }) {
  const { t } = useTranslation('app');
  return (
    <section>
      <h1 className="text-lg font-semibold">{t('memory.nav.memories')}</h1>
      <ul className="divide-y divide-border/60">
        {recaps.map(recap => (
          <li key={recap.id} className="space-y-2 py-4">
            <h2 data-reader-anchor={storyAnchor(recap.id)} tabIndex={-1} className="font-medium">{recap.title}</h2>
            <p className="text-xs text-muted-foreground">
              <time dateTime={recap.start}>{recap.start}</time>
              {recap.end !== recap.start && <> – <time dateTime={recap.end}>{recap.end}</time></>}
            </p>
            <p className="text-sm leading-6">{recap.text}</p>
            <Originals ids={recap.refs} open={openEvidence} />
          </li>
        ))}
      </ul>
    </section>
  );
}

export function DemoMemories({ section, onSectionChange, browse, ...visit }: ReaderProps & {
  section: MemorySection;
  onSectionChange: (section: MemorySection, id?: string) => void;
  browse: (source: DemoSource) => void;
}) {
  const { state, client } = visit;
  const result = useQuery({
    queryKey: ['demo', state.revision, 'memories'],
    queryFn: ({ signal }) => client.memories(signal),
    enabled: section !== 'sources',
  });
  useGuideDestination(visit.markRead, section === 'sources' && 'sources');
  const viewport = useReadingPosition(visit.position, section === 'sources' || !!result.data);
  function content() {
    if (section === 'sources') return <DemoSourceList counts={state.edition.sources} browse={browse} guide={visit.guide} />;
    if (!result.data) return <ReaderStatus query={result} />;
    const { items, recaps } = result.data;
    const pending = items.filter(item => item.state === 'pending' && state.actions[item.id]?.length);
    const review = pending.length ? () => onSectionChange('pending', pending[0].id) : undefined;
    switch (section) {
      case 'pending': return <DemoPending items={pending} visit={visit} />;
      case 'portrait': return <DemoPortrait items={items.filter(item => !pending.includes(item))} visit={visit} review={review} />;
      case 'stories': return <DemoStories recaps={recaps} openEvidence={visit.openEvidence} />;
      case 'overview': return <DemoOverview state={state} items={items} recaps={recaps} guide={visit.guide}
        review={review} onSectionChange={onSectionChange} />;
    }
  }
  return (
    <MemoryPageSurface viewportRef={viewport}>
      <div className="pb-5">{content()}</div>
    </MemoryPageSurface>
  );
}
