import { cn } from '@/lib/utils';

export type FieldDensity = 'compact' | 'default' | 'comfortable';

const padding = {
  compact: 'px-2.5 py-1.5 text-xs',
  default: 'px-3 py-2 text-sm',
  comfortable: 'px-4 py-2 text-sm leading-6',
};

const inputHeight = { compact: 'h-8', default: 'h-10', comfortable: 'h-11' };
const textareaHeight = { compact: 'min-h-16', default: 'min-h-20', comfortable: 'min-h-24' };

export function fieldStyles(density: FieldDensity, multiline = false) {
  return cn(
    'flex w-full min-w-0 rounded-md border border-input bg-background ring-offset-background placeholder:text-muted-foreground',
    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50',
    'aria-invalid:border-destructive aria-invalid:focus-visible:ring-destructive/50',
    padding[density],
    multiline ? textareaHeight[density] : inputHeight[density],
  );
}

/** Preserve the field boundary on raised surfaces without changing layout. */
export const darkInsetField = [
  'dark:bg-card dark:shadow-[inset_0_0_0_1px_hsl(var(--input))] dark:hover:bg-muted dark:hover:shadow-[inset_0_0_0_1px_hsl(var(--muted-foreground))]',
  'dark:focus-visible:ring-ring dark:aria-invalid:shadow-[inset_0_0_0_1px_hsl(var(--destructive))] dark:aria-invalid:focus-visible:ring-destructive',
  'dark:placeholder:text-muted-foreground',
].join(' ');

/** Elevated fields and matching picker triggers on the settings surface. */
export const elevatedField = [
  'rounded-lg border-0 bg-[hsl(var(--settings-shell-elevated)/0.78)] text-foreground',
  'shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.28)] transition-[background-color,box-shadow,color] duration-200 motion-reduce:transition-none',
  'hover:bg-[hsl(var(--settings-shell-elevated)/0.96)] hover:shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.44)]',
  'focus-visible:ring-2 focus-visible:ring-ring/25 focus-visible:ring-offset-0',
  darkInsetField,
].join(' ');
