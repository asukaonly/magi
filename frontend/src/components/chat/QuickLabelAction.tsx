import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { asEventHandler } from '@/utils/as-event-handler';
import { shouldSubmitOnEnter } from '@/utils/keyboard';
import { transcriptActionClass } from './chat-styles';

const LABEL_EMOJI_OPTIONS = ['😀', '🙂', '😍', '😮', '😂', '😎', '🥹', '🙏', '🔥', '👍'];
const truncateLabel = (value: string) => Array.from(value).slice(0, 4).join('');

type QuickLabelActionProps = {
  onApply: (label: { kind: 'emoji' | 'text'; text: string }) => Promise<boolean>;
};

export function QuickLabelAction({ onApply }: QuickLabelActionProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  const composing = useRef(false);
  const input = useRef<HTMLInputElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const dismissedByScroll = useRef(false);

  useEffect(() => {
    if (!open) return;
    const dismiss = (event: Event) => {
      if (event.target instanceof Node && panel.current?.contains(event.target)) return;
      dismissedByScroll.current = true;
      setOpen(false);
    };
    window.addEventListener('scroll', dismiss, true);
    return () => window.removeEventListener('scroll', dismiss, true);
  }, [open]);

  const apply = asEventHandler(async (kind: 'emoji' | 'text', text: string) => {
    if (pending || composing.current || !text.trim()) return;
    // Disabling a focused button can send focus to the page. Keep it on the
    // read-only editor now so a late failure never refocuses a dismissed panel.
    input.current?.focus({ preventScroll: true });
    setPending(true);
    try {
      if (await onApply({ kind, text: text.trim() })) setOpen(false);
    } finally {
      setPending(false);
    }
  });

  return (
    <Popover open={open} onOpenChange={(next) => {
      if (next) {
        if (pending) return;
        dismissedByScroll.current = false;
        composing.current = false;
        setDraft('');
      }
      setOpen(next);
    }}>
      <PopoverTrigger asChild>
        <button type="button" className={transcriptActionClass} aria-label={t('chat.label.action')} title={t('chat.label.action')}>
          {t('chat.label.action')}
        </button>
      </PopoverTrigger>
      <PopoverContent
        ref={panel}
        data-testid="chat-label-popover"
        aria-label={t('chat.label.action')}
        align="start"
        sideOffset={8}
        collisionPadding={16}
        constrainHeight
        className="w-84 max-w-[calc(100vw-2rem)] rounded-2xl"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          input.current?.focus({ preventScroll: true });
        }}
        onCloseAutoFocus={(event) => {
          // Returning to an offscreen trigger would undo the user's scroll.
          if (dismissedByScroll.current) event.preventDefault();
        }}
        onEscapeKeyDown={(event) => {
          if (event.isComposing || composing.current) event.preventDefault();
        }}
      >
        <div className="grid grid-cols-5 gap-2">
          {LABEL_EMOJI_OPTIONS.map((emoji) => (
            <button
              key={emoji}
              type="button"
              className="flex h-11 items-center justify-center rounded-xl border border-border/50 bg-muted/35 text-2xl transition-colors hover:border-primary/30 hover:bg-muted/60 focus-visible:outline-ring"
              disabled={pending}
              onClick={() => apply('emoji', emoji)}
            >
              {emoji}
            </button>
          ))}
        </div>
        <div className="mt-3 border-t border-border/60 pt-3">
          <p className="mb-2 text-xs text-muted-foreground">{t('chat.label.customHint')}</p>
          <div className="flex items-center gap-2">
            <Input
              ref={input}
              aria-label={t('chat.label.customPlaceholder')}
              value={draft}
              readOnly={pending}
              placeholder={t('chat.label.customPlaceholder')}
              onChange={(event) => setDraft(composing.current ? event.target.value : truncateLabel(event.target.value))}
              onCompositionStart={() => { composing.current = true; }}
              onCompositionEnd={(event) => {
                composing.current = false;
                setDraft(truncateLabel(event.currentTarget.value));
              }}
              onKeyDown={(event) => {
                if (shouldSubmitOnEnter(event, composing.current)) apply('text', draft);
              }}
              className="flex-1 rounded-xl"
            />
            <Button type="button" size="sm" disabled={pending || !draft.trim()} onClick={() => apply('text', draft)}>
              {t('chat.label.send')}
            </Button>
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}
