import { useId, type ReactNode } from 'react';
import { cn } from '@/lib/utils';

interface SegmentedControlProps<T extends string> {
  label: string;
  value: T;
  options: readonly { value: T; label: ReactNode; disabled?: boolean }[];
  onChange: (value: T) => void;
  disabled?: boolean;
  className?: string;
  size?: 'sm' | 'md';
}

/** A single choice, with native radio-group keyboard navigation and a unique name per instance. */
export function SegmentedControl<T extends string>({
  label, value, options, onChange, disabled, className, size = 'md',
}: SegmentedControlProps<T>) {
  const name = useId();
  return (
    <div role="radiogroup" aria-label={label} className={cn(
      'inline-flex flex-wrap items-stretch gap-0.5 rounded-lg bg-muted/60 p-1',
      size === 'sm' ? 'p-0.5 text-xs' : 'text-sm',
      className,
    )}>
      {options.map(option => (
        <label key={option.value} className="relative flex flex-auto">
          <input type="radio" className="peer sr-only" name={name} value={option.value}
            checked={value === option.value} disabled={disabled || option.disabled}
            onChange={() => onChange(option.value)} />
          <span className={cn(
            'flex flex-1 cursor-pointer items-center justify-center gap-1 rounded-md px-2.5 text-muted-foreground',
            'hover:text-foreground peer-checked:bg-choice peer-checked:text-choice-foreground peer-checked:shadow-xs',
            'peer-focus-visible:outline-2 peer-focus-visible:outline-ring peer-disabled:cursor-not-allowed peer-disabled:opacity-50',
            size === 'sm' ? 'min-h-7' : 'min-h-8',
          )}>
            {option.label}
          </span>
        </label>
      ))}
    </div>
  );
}
