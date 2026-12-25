import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Originals, ReaderLink } from './ReaderControls';
import type { ReaderProps } from './visit';

type ReviewProps = Pick<ReaderProps, 'state' | 'decide' | 'goStory' | 'ask' | 'openEvidence' | 'busy'>;

export function CampingReview({ visit, inChat = false }: { visit: ReviewProps; inChat?: boolean }) {
  const { t } = useTranslation('demo');
  const { actions, decisions } = visit.state;
  if (decisions.camp) {
    // The pending item is retired. Its immutable originals still belong to the story.
    const story = visit.state.stories.find(item => item.branch === 'camp');
    if (!story) return null;
    const originals = <Originals ids={story.beats.flatMap(beat => beat.refs)} open={visit.openEvidence} />;
    if (inChat) return originals;
    const next = decisions.camp === 'clarified' ? 'camp-again' : 'reject';
    const answered = visit.state.transcript.some(turn => turn.id === next);
    const prompt = visit.state.prompts.find(item => item.id === next);
    return <section className="space-y-1 rounded-lg bg-muted/50 px-4 py-3">
      <h2 className="text-sm font-medium">{t('memory.camp')}</h2>
      <p role="status" className="text-sm leading-6">{t(`feedback.camp.${decisions.camp}`)}</p>
      <div className="flex flex-wrap items-center gap-x-5">
        {(answered || prompt) && <ReaderLink anchor="camp" disabled={visit.busy}
          label={answered ? t('memory.revisit') : t('memory.changed', { question: prompt?.user })}
          onClick={() => {
            if (answered) {
              visit.goStory(story.id, next);
            } else if (prompt) {
              visit.goStory(story.id);
              visit.ask(prompt.id);
            }
          }} />}
        {originals}
      </div>
    </section>;
  }
  if (!actions.camp?.length) return null;
  return <div className="space-y-2 pt-2">
    {inChat && <p className="text-sm text-muted-foreground">{t('memory.guess')}</p>}
    <div className="flex flex-wrap items-center gap-3">
      {actions.camp.map(({ to }) => <Button key={to} data-reader-anchor="camp" size="sm" variant="outline" disabled={visit.busy}
        onClick={() => visit.decide('camp', to)}>{t(`memory.correction.${to}`)}</Button>)}
      {!inChat && <ReaderLink anchor="camp" label={t('memory.ask')} onClick={() => visit.goStory('gear')} />}
    </div>
  </div>;
}
