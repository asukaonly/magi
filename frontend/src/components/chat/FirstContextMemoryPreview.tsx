import { useEffect, useState } from 'react';
import { Check } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { Button } from '@/components/ui/button';
import { APP_EVENTS } from '@/constants/events';
import { portraitEvidenceIds } from '@/domain/memory/evidence';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { PreferredNamePrompt } from './PreferredNamePrompt';
import { readFirstContextReceipt, type AnswerRef, type Receipt } from './firstContextReceipt';

type Props = AnswerRef & { onAsk: (question: string) => void };
const MAX_CHECKS = 6;

export function FirstContextMemoryPreview(props: Props) {
  return <ReplyReceipt key={JSON.stringify([props.sessionId, props.messageId, props.questionId])} {...props} />;
}

function ReplyReceipt({ sessionId, messageId, questionId, onAsk }: Props) {
  const { t } = useTranslation('app');
  const navigate = useAppNavigate();
  const [attempt, setAttempt] = useState(0);
  const [savedId, setSavedId] = useState<string>();
  const [view, setView] = useState<Receipt | 'error' | null>(null);

  useEffect(() => {
    let active = true;
    let blocked = false;
    let revision = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async (checks = 1) => {
      if (!active || blocked) return;
      clearTimeout(timer);
      const owner = ++revision;
      try {
        const receipt = await readFirstContextReceipt({ sessionId, messageId, questionId }, savedId);
        if (!active || owner !== revision) return;
        if (receipt.items.length || receipt.suggestion) {
          setView(receipt);
        } else if (checks < MAX_CHECKS) {
          setView(null);
          timer = setTimeout(() => { void poll(checks + 1); }, 5000);
        } else {
          setView(savedId ? 'error' : receipt);
        }
      } catch {
        if (active && owner === revision) setView('error');
      }
    };
    const invalidate = () => {
      blocked = true;
      revision += 1;
      clearTimeout(timer);
      setView(null);
    };
    const maintenance = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'status' in detail && detail.status === 'idle') {
        blocked = false;
        void poll();
      } else invalidate();
    };
    const changed = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'resource' in detail && !['memory', 'profile'].includes(String(detail.resource))) return;
      void poll();
    };
    void poll();
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_MAINTENANCE, maintenance);
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, changed);
    return () => {
      active = false;
      clearTimeout(timer);
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_MAINTENANCE, maintenance);
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, changed);
    };
  }, [sessionId, messageId, questionId, attempt, savedId]);

  const refresh = () => { setView(null); setAttempt((value) => value + 1); };
  if (!view || (view !== 'error' && !view.items.length && !view.canSetName)) return null;
  return (
    <section className="mt-1 w-full space-y-1 text-xs text-muted-foreground empty:hidden" data-testid="first-context-memory-preview">
      {view === 'error' ? (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span role="status">{t('chat.firstContextMemory.error')}</span>
          <Button type="button" size="sm" variant="ghost" className="h-7 px-1 text-xs" onClick={refresh}>
            {t('chat.firstContextMemory.refresh')}
          </Button>
        </div>
      ) : <>
        {view.canSetName && <PreferredNamePrompt key={view.suggestion?.assertionId ?? 'manual'}
          suggestion={view.suggestion} onSaved={(id) => { setView(null); setSavedId(id); }} />}
        {view.items.map((item) => {
          const name = !item.recent && item.correction_trait_name === 'communication.address.preferred'
            && item.basis_refs.includes('profile:preferred_form_of_address') && item.correction_value;
          return (
            <article key={item.id} className="flex flex-wrap items-center gap-x-2 text-xs">
              <span role="status" className="flex min-w-0 items-center gap-1.5 wrap-anywhere">
                <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                {name ? t('chat.firstContextMemory.savedName', { name }) : item.text}
              </span>
              {item.recent && <span>{t('chat.firstContextMemory.recent')}</span>}
              {name ? (
                <button type="button" className="h-7 hover:underline" onClick={() => navigate('/memory/portrait#preferred_form_of_address')}>
                  {t('chat.firstContextMemory.edit')}
                </button>
              ) : <>
                <MemoryEvidenceButton target={{ title: item.text, recordRef: item.assertion_id ? { kind: 'assertion', id: item.assertion_id } : undefined,
                  eventIds: portraitEvidenceIds(item.basis_refs), source: item.source, occurredAt: item.updated_at }} onChanged={refresh} />
                <Button type="button" size="sm" variant="ghost" className="h-7 px-1 text-xs"
                  onClick={() => onAsk(t('chat.firstContextMemory.question', { value: item.text }))}>{t('chat.firstContextMemory.tryRecall')}</Button>
              </>}
            </article>
          );
        })}
      </>}
    </section>
  );
}
