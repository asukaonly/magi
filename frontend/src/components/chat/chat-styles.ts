import { cn } from '@/lib/utils';

export const assistantNameClass =
  'text-[12.5px] font-medium text-muted-foreground';

export const transcriptActionClass =
  'relative inline-flex items-center rounded-sm text-xs dark:text-[11px] font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-ring after:absolute after:-inset-x-0.5 after:-inset-y-1';

const composerCardClass =
  'rounded-xl border border-border/55 shadow-[0_1px_3px_hsl(var(--shadow-color)/0.03)]';

export const composerNoticeClass = `${composerCardClass} bg-[hsl(var(--composer-background))]`;
export const composerSuggestionClass = `${composerCardClass} bg-[hsl(var(--composer-background)/0.88)] px-4 py-3`;

export const userBubbleClass =
  'w-fit max-w-full rounded-2xl rounded-tr-md bg-[hsl(var(--chat-user-background)/0.82)] px-4 py-2.5 text-[hsl(var(--chat-user-foreground))] shadow-[inset_0_0_0_1px_hsl(var(--chat-user-border)/0.36)]';
export const assistantBodyClass =
  'w-full max-w-none bg-transparent py-0.5 text-foreground';
export const assistantTextClass =
  'max-w-none wrap-anywhere text-[15px] leading-7 text-current';
export const userTextClass =
  'm-0 whitespace-pre-wrap wrap-anywhere text-[14.5px] leading-6';
export const composerFrameClass = cn(
  'rounded-xl bg-[hsl(var(--composer-background))] transition-shadow duration-200',
  'shadow-[0_2px_12px_-2px_hsl(var(--shadow-color)/0.07),0_1px_2px_hsl(var(--shadow-color)/0.04),inset_0_0_0_1px_hsl(var(--composer-border)/0.72)]',
  'focus-within:shadow-[0_6px_20px_-4px_hsl(var(--shadow-color)/0.09),inset_0_0_0_1px_hsl(var(--ring))]',
  'dark:shadow-[0_8px_24px_-4px_hsl(var(--shadow-color)/0.38),inset_0_0_0_1px_hsl(var(--composer-border))]',
  'dark:focus-within:shadow-[0_10px_28px_-4px_hsl(var(--shadow-color)/0.48),inset_0_0_0_1px_hsl(var(--ring)/0.75)]',
);
