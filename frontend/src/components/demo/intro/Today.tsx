import { useId, type Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUp } from 'lucide-react';
import { useReducedMotion } from 'framer-motion';
import { composerFrameClass } from '@/components/chat/chat-styles';
import { Button } from '@/components/ui/button';
import type { DemoPrompt } from '@/runtime/demo/contracts';
import { TypedQuestion } from '../DemoPlayback';
import { StoryPhoto } from '../DemoPhoto';
import { windowPhotoId } from './chapters';

export function Today({ hook }: { hook: string }) {
  const { t } = useTranslation('demo');
  return <div className="my-auto py-3 text-center motion-safe:animate-in motion-safe:fade-in motion-safe:duration-500">
    <figure className="mx-auto mb-7 max-w-[440px]">
      <StoryPhoto id={windowPhotoId} className="aspect-[2.35/1] max-h-[26vh] w-full" />
      <figcaption className="mt-2 text-xs text-muted-foreground">{t('intro.late')}</figcaption>
    </figure>
    <p className="text-[13px] text-muted-foreground">{t('intro.now')}</p>
    <h1 className="mt-2 font-editorial text-2xl font-semibold leading-relaxed">{hook}</h1>
  </div>;
}

export function FirstQuestion({ prompt, animate, button, send, busy }: {
  prompt: DemoPrompt; animate: boolean; button: Ref<HTMLButtonElement>; busy: boolean; send: (prompt: DemoPrompt) => void;
}) {
  const { t } = useTranslation('demo');
  const reduced = useReducedMotion();
  const description = useId();
  return <div className={composerFrameClass}>
    <div className="flex min-h-24 flex-col justify-between gap-3 px-4 py-3">
      <div id={description}>
        {animate && !reduced ? <>
          <span className="sr-only">{prompt.user}</span>
          <TypedQuestion text={prompt.user} />
        </> : <p className="text-[15px] leading-7">{prompt.user}</p>}
      </div>
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs leading-5 text-muted-foreground">{t('intro.prompt')}</p>
        <Button ref={button} size="sm" className="shrink-0 rounded-lg" disabled={busy} aria-describedby={description}
          onClick={() => send(prompt)}>
          {t('app:chat.send')}<ArrowUp aria-hidden className="size-4" />
        </Button>
      </div>
    </div>
  </div>;
}
