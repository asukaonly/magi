import React from 'react';
import { Button, type ButtonProps } from '@/components/ui/button';
import { cn } from '@/lib/utils';

export interface IconActionButtonProps extends Omit<ButtonProps, 'children' | 'size'> {
  label: string;
  icon: React.ReactNode;
  size?: 'icon' | 'icon-sm';
}

export const IconActionButton = React.forwardRef<HTMLButtonElement, IconActionButtonProps>(({
  label,
  icon,
  className,
  size = 'icon',
  type = 'button',
  ...props
}, ref) => (
  <Button
    {...props}
    ref={ref}
    type={type}
    size={size}
    aria-label={label}
    title={label}
    className={cn('shrink-0', size === 'icon' && 'h-8 w-8', className)}
  >
    {!props.busy && icon}
  </Button>
));
IconActionButton.displayName = 'IconActionButton';
