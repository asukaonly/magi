import { forwardRef, type ComponentPropsWithoutRef } from 'react';
import { Check } from 'lucide-react';
import { cn } from '@/lib/utils';

type CheckboxProps = Omit<ComponentPropsWithoutRef<'input'>, 'type' | 'size'> & {
  tone?: 'default' | 'destructive';
};

/** Keep native form, keyboard and label semantics while sharing the visual mark. */
export const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(
  ({ className, tone = 'default', ...props }, ref) => (
    <span className={cn('inline-grid size-4 shrink-0 place-items-center align-middle', className)}>
      <input
        {...props}
        ref={ref}
        type="checkbox"
        className={cn(
          'peer col-start-1 row-start-1 size-full cursor-pointer appearance-none rounded border border-input dark:border-muted-foreground/70 bg-background',
          'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 forced-colors:appearance-auto',
          tone === 'destructive' ? 'checked:border-destructive checked:bg-destructive' : 'checked:border-primary checked:bg-primary',
        )}
      />
      <Check
        aria-hidden="true"
        strokeWidth={3}
        className={cn(
          'pointer-events-none invisible col-start-1 row-start-1 size-3 peer-checked:visible peer-disabled:opacity-70 forced-colors:hidden',
          tone === 'destructive' ? 'text-destructive-foreground' : 'text-primary-foreground',
        )}
      />
    </span>
  ),
);
Checkbox.displayName = 'Checkbox';
