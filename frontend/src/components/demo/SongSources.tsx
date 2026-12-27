import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet';
import type { DemoOriginal, DemoState } from '@/runtime/demo/contracts';
import { readerLinkClass } from './ReaderControls';
import { RecordSourceIcon } from './RecordRow';

type SourceCounts = DemoState['edition']['sources'];

const groups = [
  { title: 'connected', sources: ['browser', 'photo', 'music', 'calendar', 'git'] },
  { title: 'written', sources: ['note', 'chat'] },
] as const;

function EditionSources({ counts }: { counts: SourceCounts }) {
  const { t } = useTranslation('demo');
  const [expanded, setExpanded] = useState(false);
  return (
    <div>
      <Button className="-ml-2" size="sm" variant="ghost" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {t(expanded ? 'origin.collapse' : 'origin.all')}
        <ChevronDown aria-hidden className={expanded ? 'size-4 rotate-180' : 'size-4'} />
      </Button>
      {expanded && (
        <div className="mt-2 space-y-4 rounded-xl bg-muted/40 px-4 py-4">
          {groups.map(group => (
            <section key={group.title}>
              <h3 className="mb-1 text-xs text-muted-foreground">{t(`origin.${group.title}`)}</h3>
              <dl>
                {group.sources.map(source => (
                  <div key={source} className="flex items-center justify-between gap-3 py-1">
                    <dt>{t(`sources.${source}`)}</dt>
                    <dd className="tabular-nums">{t(source === 'chat' ? 'origin.messages' : 'origin.records', { count: counts[source] })}</dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
          <p className="text-xs leading-5 text-muted-foreground">{t('origin.context')}</p>
        </div>
      )}
    </div>
  );
}

/** Read only the verified song evidence and this edition's manifest, never installed apps. */
export function SongSources({ records, counts }: { records: DemoOriginal[]; counts: SourceCounts }) {
  const { t } = useTranslation('demo');
  const sources = new Set(records.map(row => row.source));
  const traces = ['browser', 'photo', 'music'] as const;
  if (sources.size !== traces.length || traces.some(source => !sources.has(source))) return null;
  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button variant="ghost" size="sm" className={readerLinkClass}>
          {t('origin.open')}<ChevronRight aria-hidden className="size-4 shrink-0" />
        </Button>
      </SheetTrigger>
      <SheetContent size="sm">
        <SheetHeader>
          <SheetTitle>{t('origin.open')}</SheetTitle>
          <SheetDescription>{t('origin.sample')}</SheetDescription>
        </SheetHeader>
        <SheetBody className="space-y-5 text-sm leading-6">
          <h2 className="font-editorial text-xl font-semibold">{t('origin.song')}</h2>
          <dl className="space-y-4">
            {traces.map(source => (
              <div key={source} className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                <dt className="flex min-w-24 items-center gap-2 font-medium">
                  <RecordSourceIcon source={source} />{t(`sources.${source}`)}
                </dt>
                <dd className="min-w-[min(13rem,100%)] flex-1 text-muted-foreground">{t(`origin.trace.${source}`)}</dd>
              </div>
            ))}
          </dl>
          <EditionSources counts={counts} />
          <section className="space-y-2 border-t border-border/70 pt-5">
            <h2 className="font-medium">{t('origin.control')}</h2>
            <p>{t('origin.permission')}</p>
            <p className="text-xs leading-5 text-muted-foreground">{t('origin.privacy')}</p>
          </section>
        </SheetBody>
      </SheetContent>
    </Sheet>
  );
}
