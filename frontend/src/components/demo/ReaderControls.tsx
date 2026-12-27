import { useQuery, type UseQueryResult } from '@tanstack/react-query';
import { ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { PanelStatus } from '@/components/ui/panel-status';
import type { ReaderProps } from './visit';

export const TRAIN_DAY = '2025-11-24';
export const TRAIN_TRACK = '1124-1035';

export function useDemoExperiences({ state, client }: ReaderProps) {
  return useQuery({
    queryKey: ['demo', state.revision, 'experiences'],
    queryFn: ({ signal }) => client.experiences(signal),
    retry: false,
  });
}

export function ReaderStatus({ query }: { query: UseQueryResult }) {
  const { t } = useTranslation('demoReader');
  return query.isError
    ? <InlineLoadError message={t('error')} onRetry={() => { void query.refetch(); }} retrying={query.isFetching} />
    : <PanelStatus message={t('loading')} loading />;
}

export const readerLinkClass = '-ml-2 h-auto max-w-full gap-1 whitespace-normal px-2 py-1.5 text-left text-accent-foreground';

export function ReaderLink({ label, onClick, anchor, disabled }: { label: string; onClick: () => void; anchor?: string; disabled?: boolean }) {
  return (
    <Button data-reader-anchor={anchor} disabled={disabled} variant="ghost" size="sm" className={readerLinkClass} onClick={onClick}>
      {label}
      <ChevronRight className="h-4 w-4 shrink-0" aria-hidden />
    </Button>
  );
}

export function Originals({ ids, open, chapter }: { ids: string[]; open: ReaderProps['openEvidence']; chapter?: string }) {
  const { t } = useTranslation('demoReader');
  if (!ids.length) return null;
  return (
    <Button variant="ghost" size="xs" className="-ml-2 text-muted-foreground" onClick={() => {
      if (chapter) open(ids, t('chapterEvidence', { title: chapter }));
      else open(ids);
    }}>
      {t(chapter ? 'chapterSources' : 'originals', { count: ids.length })}
      <ChevronRight className="h-3 w-3" aria-hidden />
    </Button>
  );
}
