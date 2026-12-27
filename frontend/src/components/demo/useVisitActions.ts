import { evidenceKey } from './readerQueries';
import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { DemoError } from '@/runtime/demo/client';
import type { VisitSession } from '@/runtime/demo/visit';

type Command = { type: 'ask'; id: string } | { type: 'decide'; id: string; action: string } | { type: 'reset' };

/** The sample service alone decides which prompts and edits are available. */
export function useVisitActions({ state: initial, client }: VisitSession) {
  const cache = useQueryClient();
  const [state, setState] = useState(initial);
  const [pending, setPending] = useState<Command>();
  const [problem, setProblem] = useState<'updated' | 'unavailable'>();
  const [effect, setEffect] = useState<{ id: string; decision: string }>();
  const [generation, setGeneration] = useState(0);
  const active = useRef(true);
  const writing = useRef(false);
  const location = useRef(0);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  async function apply(command: Command) {
    if (writing.current || problem === 'unavailable') return;
    const origin = location.current;
    writing.current = true;
    setPending(command);
    setProblem(undefined);
    setEffect(undefined);
    try {
      if (command.type === 'reset') {
        const fresh = await client.reset(state.revision);
        if (!active.current) return;
        cache.clear();
        setState(fresh);
        setGeneration(n => n + 1);
        return;
      }
      const result = command.type === 'ask'
        ? await client.ask(command.id, state.revision)
        : await client.decide(command.id, command.action, state.revision);
      if (!active.current) return;
      const next = await client.state();
      if (!active.current) return;
      if (next.revision === result.revision) {
        if (result.evidence?.length) {
          const ids = result.evidence.map(record => record.id);
          cache.setQueryData(evidenceKey(ids), {
            revision: next.revision, records: result.evidence,
          });
        }
        if ('decision' in result && location.current === origin && next.decisions[result.id] === result.decision) {
          setEffect({ id: result.id, decision: result.decision });
        }
      }
      setState(next);
    } catch (error) {
      // A lost reply may already have committed. Reconcile once, never replay a write.
      if (!active.current) return;
      const fresh = error instanceof DemoError && error.status === 503
        ? null : await client.state().catch(() => null);
      if (!active.current) return;
      if (fresh) {
        setState(fresh);
        if (command.type === 'reset' && fresh.revision !== state.revision) {
          cache.clear();
          setGeneration(n => n + 1);
        }
      }
      setProblem(fresh ? 'updated' : 'unavailable');
    } finally {
      writing.current = false;
      if (active.current) setPending(undefined);
    }
  }

  return {
    state, busy: !!pending, problem, generation, effect,
    deciding: pending?.type === 'decide',
    pendingPromptId: pending?.type === 'ask' ? pending.id : undefined,
    dismissEffect: () => { location.current += 1; setEffect(undefined); },
    ask: (id: string) => { void apply({ type: 'ask', id }); },
    decide: (id: string, action: string) => { void apply({ type: 'decide', id, action }); },
    reset: () => { void apply({ type: 'reset' }); },
  };
}
