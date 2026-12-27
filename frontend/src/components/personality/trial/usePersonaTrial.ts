import { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { previewDraft, TrialContextChanged, TrialRelationshipUnavailable } from '@/api/modules/chatPreview';
import type { TrialCategory, TrialMode, TrialSource } from '@/api/modules/chatPreview';
import type { LanguageCode } from '@/api/modules/config';
import { getRuntimeGeneration, subscribeRuntimeReset } from '@/runtime/config';
import { APP_EVENTS } from '@/constants/events';
import { isFreeform } from '../authoring/freeform';
import type { SettingsPersonaDraft } from '../authoring/settingsPersonaDraft';
import type { DraftCheckpoint } from '../authoring/useDraftUndo';
import type { PersonaBaseline } from '../authoring/personaPresentation';
import { appendRound, currentReply, matches, trialHistory, updateRound, type TrialRound } from './trialModel';
import { suggestAdjustment, type TuningRequest, type TuningProposal } from './trialAdjustment';

export interface TrialOptions {
  locale: LanguageCode;
  creation?: SettingsPersonaDraft;
  draft: DraftCheckpoint;
  baseline: PersonaBaseline | null;
  restoreDraft: (draft: DraftCheckpoint) => void;
  blocked: boolean;
}

type Intent = 'send' | 'compare' | 'resample' | 'saved' | 'adjust';
type Notice = 'changed' | 'unchanged' | 'failed' | 'unavailable' | 'equivalent' | 'adjustFailed';

/** One disposable transcript per mounted editor. Only config changes leave this hook. */
export function usePersonaTrial({ draft, baseline, restoreDraft, blocked, locale, creation }: TrialOptions) {
  const [mode, setMode] = useState<TrialMode>('initial');
  const [category, setCategory] = useState<TrialCategory>('chat');
  const [rounds, setRounds] = useState<TrialRound[]>([]);
  const [input, setInput] = useState('');
  const [notice, setNotice] = useState<Notice>();
  const [pending, setPending] = useState<Intent>();
  const [tuning, setTuning] = useState(false);
  const [proposal, setProposal] = useState<TuningProposal>();
  const request = useRef<AbortController | null>(null);
  const last = rounds[rounds.length - 1];
  const active = last && currentReply(last);
  const edited = Boolean(active && !matches(active.draft.config, draft.config));
  const canTune = !edited && !isFreeform(draft.config);
  const canCompareSaved = Boolean(last && baseline && !edited &&
    !last.versions.some(v => matches(v.draft.config, baseline.config)));

  const cancel = useCallback(() => {
    request.current?.abort();
    request.current = null;
  }, []);
  const reset = useCallback(() => {
    cancel();
    setTuning(false);
    setProposal(undefined);
    setPending(undefined);
    setInput('');
    setNotice(undefined);
    setRounds([]);
  }, [cancel]);

  useLayoutEffect(() => subscribeRuntimeReset(() => {
    reset();
    setMode('initial');
  }), [reset]);

  useLayoutEffect(() => {
    if (mode !== 'current') return;
    // Center refresh also polls on a timer. Only explicit invalidations end a trial.
    const invalidate = () => {
      reset();
      setNotice('changed');
    };
    const onChange = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : undefined;
      if (detail && typeof detail === 'object' && 'resource' in detail &&
          typeof detail.resource === 'string' &&
          ['memory', 'profile', 'personas', 'personality', 'config'].includes(detail.resource)) invalidate();
    };
    window.addEventListener(APP_EVENTS.CENTER_MAINTENANCE, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, onChange);
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
    window.addEventListener(APP_EVENTS.MEMORY_CLEARED, invalidate);
    return () => {
      window.removeEventListener(APP_EVENTS.CENTER_MAINTENANCE, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, onChange);
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
      window.removeEventListener(APP_EVENTS.MEMORY_CLEARED, invalidate);
    };
  }, [mode, reset]);

  const signature = JSON.stringify(draft.config);
  useLayoutEffect(() => {
    setPending(undefined);
    setNotice(undefined);
    setTuning(false);
    setProposal(undefined);
    // A manual undo may return to an already answered version.
    setRounds(previous => {
      const turn = previous[previous.length - 1];
      if (!turn || JSON.stringify(currentReply(turn).draft.config) === signature) return previous;
      const selected = turn.versions.map(v => JSON.stringify(v.draft.config)).lastIndexOf(signature);
      return selected < 0 ? previous : [...previous.slice(0, -1), { ...turn, selected }];
    });
    return cancel;
  }, [cancel, signature, blocked, locale]);

  const choose = (index: number) => {
    if (!last || blocked || request.current) return;
    const version = last.versions[index];
    if (!version) return;
    setNotice(undefined);
    setRounds([...rounds.slice(0, -1), { ...last, selected: index }]);
    restoreDraft(version.draft);
  };

  const finishTuning = (apply: boolean) => {
    cancel();
    setTuning(false);
    setPending(undefined);
    setNotice(undefined);
    setProposal(undefined);
    if (!apply || !proposal || !active || blocked) return;
    const { draft: proposed, answer } = proposal;
    if (answer.receipt.unchanged) {
      const versions = last.versions.map(v => v === active ? { ...v, draft: proposed } : v);
      setRounds([...rounds.slice(0, -1), { ...last, versions }]);
    } else setRounds(updateRound(rounds, { draft: proposed, answer }, false));
    restoreDraft(proposed);
  };

  const run = async (intent: Intent, adjustment?: TuningRequest) => {
    const repeat = intent !== 'send';
    const question = repeat ? last?.question : input.trim();
    if (!question || blocked || request.current || (repeat && !active)) return;
    if (intent === 'adjust' && (!canTune || !adjustment)) return;
    const prefix = repeat ? rounds.slice(0, -1) : rounds;
    const history = trialHistory(prefix);
    let source: TrialSource;
    if (mode === 'current') {
      const priorTurn = prefix[prefix.length - 1];
      const key = priorTurn && currentReply(priorTurn).answer.receipt.history_key;
      if (!baseline || creation || (priorTurn && !key)) {
        reset();
        setNotice('changed');
        return;
      }
      source = {
        mode, persona_id: baseline.id, expected_updated_at: baseline.revision,
        presentation_locale: baseline.presentation.locale, history_key: key,
      };
    } else source = { mode };
    const controller = new AbortController();
    const generation = getRuntimeGeneration();
    request.current = controller;
    setNotice(undefined);
    setPending(intent);
    const ownsRequest = () => request.current === controller && generation === getRuntimeGeneration();
    try {
      const dossier = baseline?.referenceDossier;
      const suggestion = adjustment && await suggestAdjustment({
        publicReference: dossier && dossier !== 'invalid' ? dossier.canonical_identity ?? undefined : undefined,
        tuning: adjustment, history, question, answer: active.answer, locale, creation,
        current: draft.config, signal: controller.signal, includeSample: mode !== 'current',
      });
      if (!ownsRequest()) return;
      const trialDraft = suggestion?.draft ?? (intent === 'saved' && baseline ? { config: baseline.config } : draft);
      const prior = repeat && active?.answer.receipt;
      const answer = await previewDraft({
        persona_override: trialDraft.config,
        message: { role: 'user', content: question },
        history,
        trial: {
          ...source, category,
          compare_with: prior ? { context_key: prior.context_key, input_key: prior.input_key } : undefined,
          resample: intent === 'resample',
        },
      }, controller.signal);
      if (!ownsRequest()) return;
      if (suggestion) {
        setProposal({ ...suggestion, answer });
        return;
      }
      if (answer.receipt.unchanged && active) {
        setNotice(intent === 'saved' ? 'equivalent' : 'unchanged');
        if (intent !== 'saved' && last) {
          const versions = last.versions.map((v, index) => index === last.selected ? { ...v, draft: trialDraft } : v);
          setRounds([...rounds.slice(0, -1), { ...last, versions }]);
        }
        return;
      }
      const version = { draft: trialDraft, answer };
      setRounds(repeat ? updateRound(rounds, version, intent === 'saved') : appendRound(rounds, question, version));
      if (!repeat) setInput('');
    } catch (error) {
      if (!ownsRequest()) return;
      if (error instanceof TrialContextChanged || error instanceof TrialRelationshipUnavailable) {
        reset();
        setNotice(error instanceof TrialContextChanged ? 'changed' : 'unavailable');
      } else setNotice(intent === 'adjust' ? 'adjustFailed' : 'failed');
    } finally {
      if (request.current === controller) {
        request.current = null;
        setPending(undefined);
      }
    }
  };

  return {
    input, setInput, rounds, last, active, pending, notice, mode, category, edited,
    canCompareSaved, choose, run, reset, tuning, proposal, finishTuning,
    canTune,
    startTuning: () => { if (canTune) { setNotice(undefined); setTuning(true); } },
    changeMode: (value: TrialMode) => { reset(); setMode(value); },
    changeCategory: (value: TrialCategory) => { reset(); setCategory(value); },
  };
}
