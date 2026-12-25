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
    const answered = visit.state.transcript.some(turn => turn.id === 'reject' || turn.id === 'camp-again');
    return <section className="space-y-1 rounded-lg bg-muted/50 px-4 py-3">
      <h2 className="text-sm font-medium">{t('memory.camp')}</h2>
      <p role="status" className="text-sm leading-6">{t(`feedback.camp.${decisions.camp}`)}</p>
      <ReaderLink anchor="camp" label={t(answered ? 'memory.revisit' : 'memory.changed')} onClick={() => visit.goStory('gear')} />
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
