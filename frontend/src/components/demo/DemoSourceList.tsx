import { useTranslation } from 'react-i18next';
import { ChevronRight } from 'lucide-react';
import type { DemoSource, DemoState } from '@/runtime/demo/contracts';
import { RecordSourceIcon } from './RecordRow';
import { sourceGroups } from './demoSources';
import { GuideNote } from './GuideNote';
import type { DemoGuide } from './useGuideProgress';
import { ReaderLink } from './ReaderControls';

export function DemoSourceList({ counts, browse, guide }: {
  guide?: DemoGuide;
  counts: DemoState['edition']['sources'];
  browse: (source: DemoSource) => void;
}) {
  const { t } = useTranslation('demo');
  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-lg font-semibold">{t('app:memory.nav.sources')}</h1>
        <p className="mt-1 text-sm leading-6 text-muted-foreground">{t('origin.sample')}</p>
      </header>
      {guide && <GuideNote guide={guide} text={t('guide.privacy')}>
        <div className="flex flex-wrap items-center gap-x-3">
          <ReaderLink label={t('guide.finish')} onClick={guide.finish} />
          <ReaderLink {...guide.setupAction} />
        </div>
      </GuideNote>}
      {sourceGroups.map(group => (
        <section key={group.title} className="rounded-xl border border-border/70 bg-[hsl(var(--memory-panel))] px-5 py-4">
          <h2 className="mb-1 text-xs font-medium text-muted-foreground">{t(`origin.${group.title}`)}</h2>
          <ul className="-mx-2 divide-y divide-border/50">
            {group.sources.map(source => {
              const label = t(`sources.${source}`);
              const count = t(source === 'chat' ? 'origin.messages' : 'origin.records', { count: counts[source] });
              return (
                <li key={source}>
                  <button type="button" aria-label={t('memory.browse', { source: label })}
                    aria-description={count} data-reader-anchor={`source-${source}`}
                    className="flex w-full items-center gap-3 rounded-lg px-2 py-3 text-sm transition-colors hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring"
                    onClick={() => browse(source)}>
                    <RecordSourceIcon source={source} className="size-4 shrink-0" />
                    <span className="flex-1 text-left font-medium">{label}</span>
                    <span className="tabular-nums text-muted-foreground">{count}</span>
                    <ChevronRight className="size-4 text-muted-foreground" aria-hidden />
                  </button>
                </li>
              );
            })}
          </ul>
          {group.title === 'written' && <p className="text-xs leading-5 text-muted-foreground">{t('origin.context')}</p>}
        </section>
      ))}
      <section className="space-y-1 text-sm leading-6 text-muted-foreground">
        <h2 className="font-medium text-foreground">{t('origin.control')}</h2>
        <p>{t('origin.permission')}</p>
        <p>{t('origin.privacy')}</p>
      </section>
    </div>
  );
}
