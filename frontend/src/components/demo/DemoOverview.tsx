import { useTranslation } from 'react-i18next';
import type { DemoMemory, DemoRecap, DemoState } from '@/runtime/demo/contracts';
import type { MemorySection } from './memoryNavigation';
import { ReaderLink } from './ReaderControls';
import { RecordSourceIcon } from './RecordRow';
import { demoSources } from './demoSources';
import { GuideNote } from './GuideNote';
import type { DemoGuide } from './useGuideProgress';

export function DemoOverview({ state, items, recaps, review, onSectionChange, guide }: {
  guide?: DemoGuide;
  state: DemoState;
  items: DemoMemory[];
  recaps: DemoRecap[];
  review?: () => void;
  onSectionChange: (section: MemorySection, id?: string) => void;
}) {
  const { t } = useTranslation('demo');
  const taste = items.find(item => item.id === 'cup');
  const latest = recaps.at(-1);
  const card = 'flex flex-col items-start gap-2 rounded-xl border border-border/70 bg-[hsl(var(--memory-panel))] px-5 py-4';
  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-lg font-semibold">{t('memory.days', { count: state.days.length })}</h1>
        {review && <ReaderLink label={t('memory.review')} onClick={review} />}
      </header>
      {guide && <GuideNote guide={guide} text={t('guide.overview')} />}
      <div className="grid gap-4 md:grid-cols-2">
        {taste && (
          <section className={card}>
            <h2 className="text-xs text-muted-foreground">{t('app:memory.nav.portrait')}</h2>
            <h3 className="font-medium">{taste.label}</h3>
            <p className="flex-1 text-sm leading-6">{taste.text}</p>
            <ReaderLink label={t('chat.history')} onClick={() => onSectionChange('portrait', taste.id)} />
          </section>
        )}
        {latest && (
          <section className={card}>
            <h2 className="text-xs text-muted-foreground">{t('app:memory.nav.memories')}</h2>
            <h3 className="font-medium">{latest.title}</h3>
            <p className="flex-1 text-sm leading-6">{latest.text}</p>
            <ReaderLink label={t('memory.readStory')} onClick={() => onSectionChange('stories', latest.id)} />
          </section>
        )}
      </div>
      <section className={`@container ${card}`}>
        <div className="flex w-full items-center justify-between gap-2">
          <h2 className="font-medium">{t('memory.coverage')}</h2>
          <ReaderLink label={t('origin.all')} onClick={() => onSectionChange('sources')} />
        </div>
        <dl className="grid w-full grid-cols-2 gap-x-3 gap-y-3 text-sm @[36rem]:grid-cols-4 @[54rem]:flex @[54rem]:justify-between">
          {demoSources.map(source => (
            <div key={source} className="flex items-center gap-2">
              <dt className="inline-flex items-center gap-2 text-muted-foreground">
                <RecordSourceIcon source={source} className="size-4" />{t(`sources.${source}`)}
              </dt>
              <dd className="tabular-nums">{state.edition.sources[source]}</dd>
            </div>
          ))}
        </dl>
        <p className="pt-1 text-xs leading-5 text-muted-foreground">{t('origin.context')}</p>
      </section>
    </div>
  );
}
