import { useEffect, useRef, useState } from 'react';
import { shouldSubmitOnEnter } from '@/utils/keyboard';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { manualEntriesApi } from '@/api/modules/manualEntries';
import { cn } from '@/lib/utils';
import { Input } from '@/components/ui/input';
import { MEMORY_FILTER_INPUT_CLASS } from '@/components/memory/memoryFieldStyles';
import { Button } from '@/components/ui/button';
import { PORTRAIT_STARTERS, type PortraitPrefillRequest } from './portraitStarterPrompts';

interface PortraitAddFactRowProps {
  onSubmitted?: () => void;
  showStarterPrompts?: boolean;
  prefillRequest?: PortraitPrefillRequest | null;
}

/** Submit user-authored evidence through the ordinary memory pipeline. */
export const PortraitAddFactRow = ({ onSubmitted, showStarterPrompts = false, prefillRequest }: PortraitAddFactRowProps) => {
  const { t } = useTranslation('app');
  const [value, setValue] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const appliedPrefillId = useRef<number | null>(null);
  const composing = useRef(false);
  const draftIdentity = useRef<{ body: string; id: string } | null>(null);

  const fillPrompt = (text?: string) => {
    if (text !== undefined) setValue(text);
    inputRef.current?.focus();
  };

  useEffect(() => {
    if (prefillRequest && prefillRequest.id !== appliedPrefillId.current && !submitting) {
      appliedPrefillId.current = prefillRequest.id;
      fillPrompt(prefillRequest.text);
    }
  }, [prefillRequest, submitting]);

  const submit = async () => {
    const body = value.trim();
    if (!body || submitting) return;
    setSubmitting(true);
    try {
      if (draftIdentity.current?.body !== body) {
        draftIdentity.current = { body, id: `me-${crypto.randomUUID()}` };
      }
      const entry = await manualEntriesApi.create({
        entry_id: draftIdentity.current.id,
        body,
      });
      draftIdentity.current = null;
      setValue('');
      toast.success(t(entry.memory_status === 'pending'
        ? 'memory.portrait.addFact.pending' : 'memory.portrait.addFact.success'));
      onSubmitted?.();
    } catch (error: unknown) {
      const message = error instanceof Error ? error.message : String(error);
      toast.error(t('memory.portrait.addFact.failed', { message }));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div data-testid="portrait-add-fact">
      <div className="flex items-center gap-2">
        <Input
          ref={inputRef}
          type="text"
          value={value}
          disabled={submitting}
          placeholder={t('memory.portrait.addFact.placeholder')}
          aria-label={t('memory.portrait.addFact.placeholder')}
          onChange={(event) => setValue(event.target.value)}
          onCompositionStart={() => { composing.current = true; }}
          onCompositionEnd={() => { composing.current = false; }}
          onKeyDown={(event) => {
            if (shouldSubmitOnEnter(event, composing.current)) {
              event.preventDefault();
              void submit();
            }
          }}
          className={cn(MEMORY_FILTER_INPUT_CLASS, 'flex-1 px-3.5')}
        />
        {value.trim() || submitting ? (
          <Button
            type="button"
            variant="default"
            size="sm"
            aria-label={t('memory.portrait.addFact.submit')}
            onClick={() => void submit()}
            disabled={!value.trim() || submitting}
            className="h-9 shrink-0 rounded-lg px-4 text-[13px] font-medium"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              t('memory.portrait.addFact.submit')
            )}
          </Button>
        ) : null}
      </div>
      {showStarterPrompts && !value.trim() ? (
        <div className="mt-3 flex flex-wrap items-center justify-center gap-2">
          {PORTRAIT_STARTERS.map(({ prompt }) => {
            const text = t(`memory.portrait.addFact.prompts.${prompt}`);
            return (
              <button
                key={prompt}
                type="button"
                className="rounded-full bg-[hsl(var(--memory-panel-subtle)/0.55)] px-3 py-1 text-xs text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                onClick={() => fillPrompt(text)}
              >
                {text}
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
};

export default PortraitAddFactRow;
