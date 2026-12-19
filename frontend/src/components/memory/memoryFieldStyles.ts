/** Use the shared Input border and focus ring provided by the memory theme surface. */
export const MEMORY_FILTER_INPUT_CLASS = [
  'h-9 rounded-lg bg-[hsl(var(--memory-input-bg))] text-[hsl(var(--memory-title))]',
  'placeholder:text-[hsl(var(--memory-input-placeholder))] transition-colors',
  'hover:border-[hsl(var(--memory-muted))] focus-visible:ring-offset-0',
].join(' ');
