import { forwardRef, type ComponentPropsWithoutRef } from 'react';
import { cn } from '@/lib/utils';
import { fieldStyles, type FieldDensity } from './field-styles';

export type InputProps = ComponentPropsWithoutRef<'input'> & { density?: FieldDensity };

export const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ className, density = 'default', ...props }, ref) => (
    <input
      ref={ref}
      className={cn(
        fieldStyles(density),
        'file:border-0 file:bg-transparent file:text-sm file:font-medium file:text-foreground',
        className,
      )}
      {...props}
    />
  ),
);
Input.displayName = 'Input';
