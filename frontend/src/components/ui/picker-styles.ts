// Radix Select, searchable popovers and calendar fields share one visual contract.
export const pickerTrigger = [
  'group flex h-10 w-full min-w-0 items-center justify-between gap-2 rounded-lg border border-input bg-muted/35 px-3 text-sm text-foreground',
  'outline-hidden transition-[background-color,box-shadow] hover:bg-muted/65 focus-visible:ring-2 focus-visible:ring-ring motion-reduce:transition-none',
  'data-[state=open]:bg-background data-[state=open]:ring-2 data-[state=open]:ring-ring',
  'dark:bg-card dark:hover:bg-muted',
  'disabled:cursor-not-allowed disabled:opacity-50 [&>span]:min-w-0 [&>span]:truncate',
].join(' ');

export const pickerMenu = 'rounded-xl border border-border/80 bg-card text-card-foreground shadow-lg dark:shadow-[0_14px_38px_hsl(var(--shadow-color)/0.48)]';
export const pickerOption = [
  'flex w-full items-center rounded-md px-3 py-2 text-left text-sm outline-hidden',
  'hover:bg-muted/60 focus:bg-muted/60 dark:hover:bg-muted dark:focus:bg-accent dark:focus:text-accent-foreground',
  // WebKit can omit :focus-visible when Radix moves focus with an arrow key.
  'focus:outline-solid focus:outline-2 focus:-outline-offset-2 focus:outline-ring',
].join(' ');
