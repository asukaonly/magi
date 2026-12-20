import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { ReaderLink } from './ReaderControls';
import type { ReaderProps } from './visit';

type ReviewProps = Pick<ReaderProps, 'state' | 'decide' | 'goStory' | 'busy'>;

export function CampingReview({ visit, inChat = false }: { visit: ReviewProps; inChat?: boolean }) {
  const { t } = useTranslation('demo');
  const { actions, decisions } = visit.state;
  if (decisions.camp) {
    if (inChat) return null;
    return <section className="space-y-2 py-4" role="status">
      <h2 className="font-medium">{t('memory.camp')}</h2>
      <p className="text-sm">{t(`feedback.camp.${decisions.camp}`)}</p>
      <ReaderLink anchor="camp" label={t('memory.changed')} onClick={() => visit.goStory('gear')} />
    </section>;
  }
  if (!actions.camp?.length) return null;
  return <div className="space-y-2 pt-2">
    {inChat && <p className="text-sm text-muted-foreground">{t('memory.guess')}</p>}
    <div className="flex flex-wrap items-center gap-3">
      {actions.camp.map(({ to }) => <Button key={to} size="sm" variant="outline" disabled={visit.busy}
        onClick={() => visit.decide('camp', to)}>{t(`memory.correction.${to}`)}</Button>)}
      {!inChat && <ReaderLink anchor="camp" label={t('memory.ask')} onClick={() => visit.goStory('gear')} />}
    </div>
  </div>;
}
