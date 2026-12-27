import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { composerFrameClass } from '@/components/chat/chat-styles';

/** Keep partial text out of the transcript and the screen reader's live region. */
function TypedQuestion({ text }: { text: string }) {
  const [length, setLength] = useState(1);
  const characters = Array.from(text);
  useEffect(() => {
    const start = performance.now();
    const timer = window.setInterval(() => {
      const progress = Math.min(1, (performance.now() - start) / 1250);
      setLength(Math.ceil(progress * characters.length));
      if (progress === 1) window.clearInterval(timer);
    }, 40);
    return () => window.clearInterval(timer);
  }, [characters.length]);

  return <p aria-hidden className="text-[15px] leading-7">
    {characters.slice(0, length).join('')}<span className="ml-0.5 border-r-2 border-primary" />
  </p>;
}

export function OpeningDraft({ text, skip }: { text?: string; skip: () => void }) {
  const { t } = useTranslation('demo');
  return <div className={composerFrameClass}>
    <div className="flex min-h-24 flex-col justify-between gap-2 px-4 py-3">
      {text && <TypedQuestion text={text} />}
      <div className="mt-auto flex items-center justify-between text-xs text-muted-foreground">
        {t('chat.example')}
        <Button size="xs" variant="ghost" onClick={skip}>{t('chat.skip')}</Button>
      </div>
    </div>
  </div>;
}
