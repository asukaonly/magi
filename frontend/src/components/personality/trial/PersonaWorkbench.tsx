import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { ArrowUp, Loader2, LockKeyhole, MessageCircle, PencilLine, RotateCcw, Undo2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { AutoResizeTextarea } from '@/components/ui/auto-resize-textarea';
import { cn } from '@/lib/utils';
import { asEventHandler } from '@/utils/as-event-handler';
import { usePersonaTrial, type TrialOptions } from './usePersonaTrial';
import { editImpact } from '../authoring/personaPresentation';
import { TrialAdjustmentDialog } from './TrialAdjustmentDialog';
import { currentReply, matches, type TrialRound } from './trialModel';

interface WorkbenchProps extends TrialOptions {
  children: ReactNode;
  undo: () => void;
  canUndo: boolean;
  busy: boolean;
  missingFields: string[];
}

function TrialReply({ turn, index, selected, saved, onPick, disabled }: {
  turn: TrialRound;
  index: number;
  selected: boolean;
  saved: boolean;
  onPick: () => void;
  disabled: boolean;
}) {
  const { t } = useTranslation('app');
  const { answer } = turn.versions[index];
  const comparing = turn.versions.length > 1;
  return <div className={cn('w-fit max-w-[94%] space-y-1.5 text-sm', comparing && 'max-w-full')}>
    {comparing && (
      <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
        {saved ? t('personality.trial.saved') : t('personality.trial.variant', { n: index + 1 })}
        {selected ? <span className="text-primary">{t('personality.trial.chosen')}</span> : (
          <button type="button" onClick={onPick} className="text-primary hover:underline disabled:opacity-40" disabled={disabled}>
            {t('personality.trial.choose')}
          </button>
        )}
      </div>
    )}
    {answer.bubbles.map((text, i) =>
      <div key={i} className={cn('w-fit whitespace-pre-wrap break-words rounded-2xl rounded-tl-sm border bg-background px-3.5 py-2.5 leading-relaxed shadow-xs',
        selected && comparing ? 'border-primary/50' : 'border-border/50')}>{text}</div>)}
    {answer.reaction && <span className="text-xl" aria-label={t('personality.trial.reaction')}>{answer.reaction}</span>}
    {!answer.bubbles.length && !answer.reaction && <span className="text-xs text-muted-foreground">{t('personality.trial.silent')}</span>}
  </div>;
}

export function PersonaWorkbench({ children, canUndo, undo, busy, missingFields, ...options }: WorkbenchProps) {
  const { t } = useTranslation('app');
  const [show, setShow] = useState(false);
  const trial = usePersonaTrial(options);
  const { active, last, pending, notice, edited, input, rounds } = trial;
  const log = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLDivElement>(null);
  const disabled = options.blocked || Boolean(pending);
  const config = options.draft.config;
  const dirty = !options.baseline || !matches(config, options.baseline.config);
  const current = trial.mode === 'current';
  const stages = options.baseline && !options.creation
    ? ['initial', 'familiar', 'close', 'current'] as const : ['initial', 'familiar', 'close'] as const;
  const send = asEventHandler(() => trial.run('send'));
  useLayoutEffect(() => {
    if (show && log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [show, rounds, pending, notice]);
  useLayoutEffect(() => {
    if (show && !trial.tuning && !pending) composer.current?.scrollIntoView?.({ block: 'nearest' });
  }, [show, trial.tuning, trial.mode, rounds, pending, notice, dirty]);

  return <>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div role="group" aria-label={t('personality.trial.views')} className="inline-flex gap-1 rounded-lg bg-muted/60 p-1">
        {(['edit', 'try'] as const).map(view => {
          const trialView = view === 'try';
          const Icon = trialView ? MessageCircle : PencilLine;
          return <button key={view} type="button" aria-pressed={trialView === show} onClick={() => setShow(trialView)}
            className={cn('flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm',
              trialView === show ? 'bg-background font-medium text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground')}>
            <Icon size={14} />{t('personality.trial.' + view)}
          </button>;
        })}
      </div>
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {dirty && <span>{t('personality.trial.draft')}</span>}
        {canUndo && <Button size="sm" variant="ghost" type="button" disabled={busy || Boolean(pending)} onClick={undo}>
          <Undo2 className="mr-1 h-3.5 w-3.5" />{t('personality.trial.undo')}
        </Button>}
        {show && <Button type="button" variant="ghost" size="sm" className="text-xs" onClick={trial.reset}>
          <RotateCcw className="mr-1 h-3 w-3" />{t('personality.trial.reset')}
        </Button>}
      </div>
    </div>
    <div hidden={show} className="space-y-3">{children}</div>
    {show && <section aria-label={t('personality.trial.try')} className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label={t('personality.trial.stage')} className="flex flex-wrap gap-1">
          {stages.map(stage =>
            <button key={stage} type="button" aria-pressed={stage === trial.mode}
              onClick={() => { if (stage !== trial.mode) trial.changeMode(stage); }}
              className={cn('rounded-md px-2 py-1.5 text-xs', stage === trial.mode
                ? 'bg-primary/10 font-medium text-primary' : 'text-muted-foreground hover:bg-muted')}>
              {t('personality.trial.' + stage)}
            </button>)}
        </div>
        <div role="group" aria-label={t('personality.trial.situation')} className="flex gap-1 border-l border-border pl-2">
          {(['chat', 'analysis', 'task'] as const).map(category =>
            <button key={category} type="button" aria-pressed={category === trial.category}
              onClick={() => { if (category !== trial.category) trial.changeCategory(category); }}
              className={cn('rounded-md px-2 py-1.5 text-xs', category === trial.category
                ? 'bg-primary/10 font-medium text-primary' : 'text-muted-foreground hover:bg-muted')}>
              {t('personality.registers.' + category)}
            </button>)}
        </div>
      </div>
      {current && options.baseline ? (
        <div className="flex items-start gap-2 rounded-lg bg-primary/5 px-3 py-2 text-xs leading-5">
          <LockKeyhole size={13} className="mt-0.5 shrink-0 text-primary" aria-hidden />
          <div>
            <span className="mr-2 font-medium">{t('personality.trial.readOnly', { name: options.baseline.config.name })}</span>
            <span className="text-muted-foreground">{t('personality.trial.currentHint')}</span>
            {editImpact(options.baseline, config) === 'core' &&
              <p className="text-muted-foreground">{t('personality.trial.withoutPerspectives')}</p>}
          </div>
        </div>
      ) : <p className="text-xs leading-5 text-muted-foreground">{t('personality.trial.private')}</p>}
      {options.blocked && <p role="status" className="text-sm text-amber-700 dark:text-amber-400">{missingFields.length
        ? t('personality.trial.missing', { fields: missingFields.join('、') }) : t('personality.trial.blocked')}</p>}
      <div ref={log} role="log" aria-label={t('personality.trial.transcript')}
        className="max-h-[clamp(13rem,82vh-22rem,27rem)] min-h-52 space-y-5 overflow-y-auto rounded-xl bg-muted/40 p-4 [overflow-wrap:anywhere]">
        {!last && !pending && <div className="mx-auto flex min-h-44 flex-col items-center justify-center gap-3 px-3 text-center">
          <p className="text-sm">{t('personality.trial.start', { name: config.name })}</p>
          <button className="rounded-xl border border-border bg-background px-3.5 py-2 text-left text-sm text-muted-foreground hover:border-primary/50"
            type="button" disabled={disabled} onClick={() => trial.setInput(t('personality.trial.example.' + trial.category))}>
            {t('personality.trial.example.' + trial.category)}
          </button>
        </div>}
        {rounds.map((turn, idx) => <div key={idx} className="space-y-3">
          <div className="ml-auto w-fit max-w-[90%] whitespace-pre-wrap rounded-2xl rounded-tr-sm bg-primary/10 px-3.5 py-2.5 text-sm">{turn.question}</div>
          {turn.versions.map((version, index) => <TrialReply key={index} turn={turn} index={index}
            selected={currentReply(turn) === version && (turn !== last || !edited)}
            saved={Boolean(options.baseline && matches(options.baseline.config, version.draft.config))}
            disabled={disabled} onPick={() => trial.choose(index)} />)}
        </div>)}
        {pending && <div className="flex items-center gap-2 text-xs text-muted-foreground"><Loader2 size={14} className="animate-spin" />{t('personality.trial.pending')}</div>}
      </div>
      {notice && notice !== 'adjustFailed' && <p role="status" className="text-sm text-muted-foreground">{t('personality.trial.' + notice)}</p>}
      {active && <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        {current && <span className="text-muted-foreground">{t('personality.trial.actual.' + active.answer.receipt.stage)}</span>}
        <span className="text-muted-foreground">{t('personality.trial.used', {
          register: t('personality.registers.' + (active.answer.receipt.active_register === 'casual' ? 'chat' : active.answer.receipt.active_register)),
        })}</span>
        {trial.canTune && <button type="button" className="py-1 text-primary hover:underline disabled:opacity-40"
          disabled={disabled} onClick={trial.startTuning}>{t('personality.tuning.title')}</button>}
        <button type="button" className="py-1 text-primary hover:underline disabled:opacity-40" disabled={disabled}
          onClick={asEventHandler(() => trial.run(edited ? 'compare' : 'resample'))}>
          {t(edited ? 'personality.trial.compare' : 'personality.trial.resample')}
        </button>
        {trial.canCompareSaved && notice !== 'equivalent' && notice !== 'unchanged' &&
          <button type="button" className="py-1 text-primary hover:underline disabled:opacity-40" disabled={disabled}
            onClick={asEventHandler(() => trial.run('saved'))}>{t('personality.trial.compareSaved')}</button>}
      </div>}
      <div ref={composer} className="flex scroll-mb-3 items-end gap-2">
        <AutoResizeTextarea minHeight={40} rows={1} className="max-h-32 resize-none" value={input}
          aria-label={t('personality.trial.input')} placeholder={t('personality.trial.input')}
          onChange={event => trial.setInput(event.target.value)} disabled={disabled} onKeyDown={event => {
            if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return;
            event.preventDefault();
            send();
          }} />
        <Button type="button" size="icon" disabled={disabled || !input.trim()} onClick={send} aria-label={t('personality.trial.send')}>
          <ArrowUp size={17} />
        </Button>
      </div>
      {trial.tuning && <TrialAdjustmentDialog trial={trial} />}
    </section>}
  </>;
}
