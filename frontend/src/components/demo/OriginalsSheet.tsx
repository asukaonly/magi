import { evidenceKey } from './readerQueries';
import { useLayoutEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowLeft } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetBody, SheetDescription } from '@/components/ui/sheet';
import { ReaderLink, ReaderStatus, Originals } from './ReaderControls';
import { RecordRow } from './RecordRow';
import type { ReaderProps } from './visit';

export type Selection = { type: 'evidence'; ids: string[]; title?: string } | { type: 'thread'; id: string; recordId?: string };

function SelectionBody({ visit, selection, show }: {
  visit: ReaderProps;
  selection: Selection;
  show: (next: Selection) => void;
}) {
  const { client, goDay } = visit;
  const { t } = useTranslation('demo');
  const focus = useRef<HTMLLIElement>(null);
  const result = useQuery({
    queryKey: selection.type === 'evidence' ? evidenceKey(selection.ids)
      : ['demo', 'thread', selection.id],
    queryFn: async ({ signal }) => selection.type === 'thread'
      ? client.thread(selection.id, signal) : client.evidence(selection.ids, signal),
  });
  useLayoutEffect(() => {
    focus.current?.scrollIntoView?.({ block: 'center' });
  }, [result.data, selection]);
  if (!result.data) return <ReaderStatus query={result} />;
  const records = 'records' in result.data ? result.data.records : result.data.messages;
  return <ul className="divide-y divide-border/60">
    {records.map(record => {
      const selected = selection.type === 'thread' && record.id === selection.recordId;
      return <li key={record.id} ref={selected ? focus : null} aria-current={selected || undefined}
        className="py-2 aria-[current=true]:rounded-lg aria-[current=true]:bg-accent/50">
        <RecordRow record={record} showDay />
        <div className="flex flex-wrap items-center gap-x-5 px-2">
          <ReaderLink label={t('record.day')} onClick={() => goDay(record.at.slice(0, 10), record.id)} />
          {record.source === 'chat' && selection.type === 'evidence' &&
            <ReaderLink label={t('record.thread')} onClick={() => show({ type: 'thread', id: record.thread, recordId: record.id })} />}
          {record.source === 'chat' && record.role === 'assistant' &&
            <Originals ids={record.refs} open={ids => show({ type: 'evidence', ids })} />}
        </div>
      </li>;
    })}
  </ul>;
}

function SelectionReader({ visit, initial }: { visit: ReaderProps; initial: Selection }) {
  const { t } = useTranslation('demo');
  const [path, setPath] = useState([initial]);
  const selection = path[path.length - 1];
  return <>
    <SheetHeader>
      <SheetTitle>{selection.type === 'thread' ? visit.state.edition.threads[selection.id] : selection.title ?? t('record.originals')}</SheetTitle>
      <SheetDescription>{t(selection.type === 'thread' ? 'record.context' : 'record.local')}</SheetDescription>
      {path.length > 1 && <Button size="xs" variant="ghost" className="w-fit" onClick={() => setPath(items => items.slice(0, -1))}>
        <ArrowLeft className="size-3.5" />{t('previous')}
      </Button>}
    </SheetHeader>
    <SheetBody key={path.length}>
      <SelectionBody visit={visit} selection={selection} show={next => setPath(items => [...items.slice(-12), next])} />
    </SheetBody>
  </>;
}

export function OriginalsSheet({ selection, open, onClose, ...visit }: ReaderProps & {
  selection: Selection; open: boolean; onClose: () => void;
}) {
  return <Sheet open={open} onOpenChange={value => { if (!value) onClose(); }}>
    <SheetContent size="md">
      <SelectionReader key={JSON.stringify(selection)} visit={visit} initial={selection} />
    </SheetContent>
  </Sheet>;
}
