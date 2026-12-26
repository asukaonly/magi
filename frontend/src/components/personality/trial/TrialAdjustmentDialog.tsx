import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { AutoResizeTextarea } from '@/components/ui/auto-resize-textarea';
import { Dialog, DialogHeader, DialogContent, DialogTitle, DialogDescription, DialogFooter } from '@/components/ui/dialog';
import { cn } from '@/lib/utils';
import { asEventHandler } from '@/utils/as-event-handler';
import type { usePersonaTrial } from './usePersonaTrial';
import type { TuningScope } from './trialAdjustment';
import { answerContent } from './trialModel';

export function TrialAdjustmentDialog({ trial }: { trial: ReturnType<typeof usePersonaTrial> }) {
  const { t } = useTranslation('app');
  const [scope, setScope] = useState<TuningScope>('auto');
  const [instruction, setInstruction] = useState('');
  const { proposal, finishTuning, pending, last, active } = trial;
  const submit = asEventHandler(() => trial.run('adjust', { scope, instruction: instruction.trim() }));
  const register = active.answer.receipt.active_register;
  return <Dialog open onOpenChange={open => { if (!open) finishTuning(false); }}>
    <DialogContent className="max-h-[88vh] max-w-xl gap-0">
      <DialogHeader>
        <DialogTitle>{t('personality.tuning.title')}</DialogTitle>
        <DialogDescription>{t(trial.mode === 'current' ? 'personality.tuning.currentHint' : 'personality.tuning.hint')}</DialogDescription>
      </DialogHeader>
      <div className="min-h-0 space-y-3 overflow-y-auto px-6 py-3 text-sm [overflow-wrap:anywhere]">
        <p className="ml-auto w-fit max-w-[95%] whitespace-pre-wrap rounded-xl bg-primary/10 px-3 py-2">{last.question}</p>
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">{t('personality.tuning.original')}</span>
          <p className="whitespace-pre-wrap">{answerContent(active.answer) || t('personality.trial.silent')}</p>
        </div>
        {proposal ? <>
          <div className="space-y-1 border-l-2 border-primary pl-3">
            <span className="text-xs font-medium text-primary">{t('personality.tuning.suggested')}</span>
            <p className="whitespace-pre-wrap">{proposal.answer.receipt.unchanged
              ? t('personality.trial.unchanged') : answerContent(proposal.answer) || t('personality.trial.silent')}</p>
          </div>
          <div className="space-y-3 border-t border-border/60 pt-3">
            {proposal.changes.map(change => <div key={change.label} className="space-y-1">
              <p className="font-medium">
                {change.label === 'registerBehavior' && t('personality.registers.' + (register === 'casual' ? 'chat' : register)) + ' · '}
                {t('personality.fields.' + change.label)}
              </p>
              <p className="whitespace-pre-wrap text-xs leading-5 text-muted-foreground"><del>{change.before || t('personality.tuning.empty')}</del></p>
              <p className="whitespace-pre-wrap text-sm leading-6">{change.after || t('personality.tuning.empty')}</p>
            </div>)}
          </div>
        </> : <>
          <div role="group" aria-label={t('personality.tuning.scope')} className="flex flex-wrap gap-1 border-t border-border/60 pt-3">
            {(['auto', 'voice', 'expression'] as const).map(option =>
              <button key={option} type="button" onClick={() => setScope(option)} aria-pressed={scope === option}
                disabled={Boolean(pending)} className={cn('rounded-md px-2.5 py-1.5 text-xs',
                  scope === option ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted')}>
                {t('personality.tuning.' + option, { register: t('personality.registers.' + (register === 'casual' ? 'chat' : register)) })}
              </button>)}
          </div>
          <AutoResizeTextarea autoFocus rows={2} minHeight={76} maxLength={2000} className="max-h-48 resize-none"
            value={instruction} onChange={event => setInstruction(event.target.value)} disabled={Boolean(pending)}
            aria-label={t('personality.tuning.input')} placeholder={t('personality.tuning.example')} />
          {trial.notice === 'adjustFailed' && <p role="alert" className="text-sm text-destructive">{t('personality.tuning.failed')}</p>}
        </>}
      </div>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={() => finishTuning(false)}>{t('personality.tuning.cancel')}</Button>
        {proposal ? (
          <Button type="button" onClick={() => finishTuning(true)}>{t('personality.tuning.apply')}</Button>
        ) : (
          <Button type="button" onClick={submit} disabled={!instruction.trim() || Boolean(pending)}>
            {pending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {t('personality.tuning.preview')}
          </Button>
        )}
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
