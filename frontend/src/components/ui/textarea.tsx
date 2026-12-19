import { forwardRef, type ComponentPropsWithoutRef } from 'react';
import { cn } from '@/lib/utils';
import { fieldStyles, type FieldDensity } from './field-styles';

type TextareaProps = ComponentPropsWithoutRef<'textarea'> & { density?: FieldDensity };

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(
  ({ className, density = 'default', ...props }, ref) => (
    <textarea
      ref={ref}
      className={cn(fieldStyles(density, true), className)}
      {...props}
    />
  ),
);
Textarea.displayName = 'Textarea';
