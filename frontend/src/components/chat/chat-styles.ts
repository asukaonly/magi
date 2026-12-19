export const assistantNameClass =
  'text-[12.5px] font-medium text-muted-foreground';

export const transcriptActionClass =
  'relative inline-flex items-center rounded-sm text-xs dark:text-[11px] font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-ring after:absolute after:-inset-x-0.5 after:-inset-y-1';

const composerCardClass =
  'rounded-xl border border-border/55 shadow-[0_1px_3px_hsl(var(--shadow-color)/0.03)]';

export const composerNoticeClass = `${composerCardClass} bg-[hsl(var(--composer-background))]`;
export const composerSuggestionClass = `${composerCardClass} bg-[hsl(var(--composer-background)/0.88)] px-4 py-3`;
