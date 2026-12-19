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
