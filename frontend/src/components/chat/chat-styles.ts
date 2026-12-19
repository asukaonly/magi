export const assistantNameClass =
  'text-[12.5px] font-medium text-[hsl(var(--foreground)/0.58)] dark:text-muted-foreground';

export const transcriptActionClass =
  'inline-flex items-center text-[11px] font-medium text-muted-foreground/55 transition-colors hover:text-muted-foreground dark:text-muted-foreground dark:hover:text-foreground dark:focus-visible:outline-ring';

const composerCardClass =
  'rounded-xl border border-border/55 shadow-[0_1px_3px_hsl(var(--shadow-color)/0.03)]';

export const composerNoticeClass = `${composerCardClass} bg-[hsl(var(--composer-background))]`;
export const composerSuggestionClass = `${composerCardClass} bg-[hsl(var(--composer-background)/0.88)] px-4 py-3`;
