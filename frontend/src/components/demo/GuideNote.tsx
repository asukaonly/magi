import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { IconActionButton } from '@/components/ui/icon-action-button';
import { cn } from '@/lib/utils';

export interface DemoGuide {
  hide: () => void;
  showPreference: () => void;
  showSources: () => void;
  finish: () => void;
}

/** An in-flow hint. Its child is the reader's action, never a simulated click. */
export function GuideNote({ guide, text, children, className }: {
  guide: DemoGuide; text: string; children?: ReactNode; className?: string;
}) {
  const { t } = useTranslation('demo');
  return <div role="note" aria-label={t('guide.title')} className={cn(
    'flex items-center gap-x-2 rounded-lg bg-accent/55 px-3 py-1.5 text-[13px] leading-5',
    className,
  )}>
    <div className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-4 gap-y-0.5">
      <span className="text-foreground/85">{text}</span>
      {children}
    </div>
    <IconActionButton size="icon-sm" variant="ghost" className="-mr-1.5" label={t('guide.hide')}
      icon={<X className="size-3.5" />} onClick={guide.hide} />
  </div>;
}
