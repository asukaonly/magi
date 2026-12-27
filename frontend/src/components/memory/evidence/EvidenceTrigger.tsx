import type { MouseEventHandler } from 'react';
import { Info } from 'lucide-react';
import { Button } from '@/components/ui/button';

export function EvidenceTrigger({ label, compact = false, onClick }: {
  label: string;
  compact?: boolean;
  onClick: MouseEventHandler<HTMLButtonElement>;
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      aria-label={compact ? label : undefined}
      title={compact ? label : undefined}
      className={compact
        ? 'ml-1 inline-flex h-6 w-6 items-center justify-center rounded-md p-0 text-[hsl(var(--memory-muted)/0.75)] opacity-0 transition-opacity hover:text-[hsl(var(--memory-title))] focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100'
        : 'h-7 rounded-md px-2 text-xs text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))]'}
      onClick={onClick}
    >
      {compact ? <Info className="h-3.5 w-3.5" aria-hidden="true" /> : label}
    </Button>
  );
}
