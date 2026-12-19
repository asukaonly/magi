// Radix Select, searchable popovers and calendar fields share one visual contract.
export const pickerTrigger = [
  'group flex h-10 w-full min-w-0 items-center justify-between gap-2 rounded-lg border border-border/60 bg-muted/35 px-3 text-sm text-foreground',
  'outline-hidden transition-[background-color,box-shadow] hover:bg-muted/65 focus-visible:ring-2 focus-visible:ring-ring/60 motion-reduce:transition-none',
  'data-[state=open]:bg-background data-[state=open]:ring-2 data-[state=open]:ring-ring/35',
  'dark:border-input dark:bg-card dark:hover:bg-muted dark:focus-visible:ring-ring dark:data-[state=open]:ring-ring',
  'disabled:cursor-not-allowed disabled:opacity-50 [&>span]:min-w-0 [&>span]:truncate',
].join(' ');

export const pickerMenu = 'rounded-xl border border-border/80 bg-background text-foreground shadow-lg';
export const pickerOption = 'flex w-full items-center rounded-md px-3 py-2 text-left text-sm outline-hidden hover:bg-muted/60 focus:bg-muted/60 dark:hover:bg-muted dark:focus:bg-accent dark:focus:text-accent-foreground';
