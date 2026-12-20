import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { SegmentedControl } from '@/components/ui/segmented-control';
import type { DemoMemory } from '@/runtime/demo/contracts';
import { Originals, ReaderLink, ReaderStatus } from './ReaderControls';
import type { ReaderProps } from './visit';

function MemoryItem({ memory, visit }: { memory: DemoMemory; visit: ReaderProps }) {
  const { t } = useTranslation('demo');
  const { state, busy, openEvidence, decide } = visit;
  return <li className="space-y-1 py-5">
    <div className="flex items-center gap-3">
      <h2 className="font-medium">{memory.label}</h2>
      <span className="text-xs text-muted-foreground">{t(`memory.${memory.state}`)}</span>
    </div>
    <p className="text-sm leading-6">{memory.text}</p>
    <Originals ids={memory.refs} open={openEvidence} />
    {memory.history && <ol className="ml-1 space-y-2 border-l border-border pl-4">
      {memory.history.map(entry => <li key={entry.refs.join(',')} className="flex flex-wrap items-center gap-x-4 text-sm leading-6 text-muted-foreground">
        {entry.text}<Originals ids={entry.refs} open={openEvidence} />
      </li>)}
    </ol>}
    {memory.id === 'camp' && <div className="flex flex-wrap items-center gap-3 pt-1">
      {state.actions.camp?.map(action => <Button key={action.to} size="sm" variant="outline" disabled={busy}
        onClick={() => decide('camp', action.to)}>{action.title}</Button>)}
      <ReaderLink label={t('memory.ask')} onClick={() => visit.goStory('gear')} />
    </div>}
  </li>;
}

const sections = ['about', 'pending', 'recaps', 'threads'] as const;

export function DemoMemories({ memoryId, ...visit }: ReaderProps & { memoryId?: string }) {
  const { t } = useTranslation('demo');
  const [section, setSection] = useState<typeof sections[number]>('about');
  const { state, client, openThread, openEvidence } = visit;
  const result = useQuery({
    queryKey: ['demo', state.revision, 'memories'],
    queryFn: ({ signal }) => client.memories(signal),
  });
  if (!result.data) return <ReaderStatus query={result} />;
  const { items, recaps } = result.data;
  const priority = memoryId ?? 'cup';
  const about = items.filter(item => item.state !== 'pending')
    .sort((a, b) => Number(b.id === priority) - Number(a.id === priority));
  const pending = items.filter(item => item.state === 'pending');
  return <div className="min-h-0 flex-1 overflow-y-auto">
    <div className="mx-auto w-full max-w-3xl space-y-4 px-6 py-6">
      <h1 className="font-editorial text-2xl font-semibold">{t('memory.title')}</h1>
      <SegmentedControl label={t('memory.title')} value={section} onChange={setSection}
        options={sections.map(value => ({ value, label: t(`memory.${value}`) }))} />
      {section === 'pending' && state.decisions.camp &&
        <ReaderLink label={t('memory.changed')} onClick={() => visit.goStory('gear')} />}
      {section === 'threads' ? <ul className="divide-y divide-border/60">
        {Object.entries(state.edition.threads).map(([id, title]) =>
          <li key={id} className="py-2"><ReaderLink label={title} onClick={() => openThread(id)} /></li>)}
      </ul> : section === 'recaps' ? <ul className="divide-y divide-border/60">
        {recaps.map(recap => <li key={recap.id} className="space-y-2 py-4">
          <h2 className="font-medium">{recap.title}</h2>
          <p className="text-xs text-muted-foreground">{recap.start} – {recap.end}</p>
          <p className="text-sm leading-6">{recap.text}</p>
          <Originals ids={recap.refs} open={openEvidence} />
        </li>)}
      </ul> : <ul className="divide-y divide-border/60">
        {(section === 'pending' ? pending : about).map(item => <MemoryItem key={item.id} visit={visit} memory={item} />)}
      </ul>}
    </div>
  </div>;
}
